// Measures how the gas cost of one training round grows with the number of
// clients, plus the one-time deployment cost and the cost of on-chain Groth16
// verification.
//
//   npx hardhat run scripts/gas-scaling.js
//
// Writes docs/results/gas_scaling.{json,md}. Rounds use MockVerifier so that
// any number of clients can be simulated; the extra cost of the real verifier
// is measured separately with the committed real-proof fixtures and added to
// each submission in the per-round totals.
const fs = require("fs");
const path = require("path");
const { ethers } = require("hardhat");
const { time } = require("@nomicfoundation/hardhat-network-helpers");
const { CONFIG, MIN_STAKE, AGG_BOND, CHALLENGE_BOND, VOTING, QUORUM, GENESIS_HASH, DUMMY_PROOF, STEP } =
  require("../test/helpers");

const CLIENT_COUNTS = [4, 8, 16, 32, 64, 128, 255];
const OUT = path.join(__dirname, "..", "docs", "results");

const gasOf = async (txPromise) => (await (await txPromise).wait()).gasUsed;
// Explicit limit just under the per-transaction cap (EIP-7825: 2^24 gas), so
// that every call is measured even where estimation would start above the cap.
const TX = { gasLimit: 16_000_000 };
const median = (xs) => {
  const s = [...xs].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  return s[Math.floor(s.length / 2)];
};

async function deploy(verifierName) {
  const [admin, treasury] = await ethers.getSigners();
  const deployGas = {};
  const track = async (name, args) => {
    const c = await ethers.deployContract(name, args);
    deployGas[name] = (await c.deploymentTransaction().wait()).gasUsed;
    return c;
  };
  const token = await track("FedRewardToken", [admin.address]);
  const registry = await track("Registry", [MIN_STAKE, treasury.address, admin.address]);
  const verifier = await track(verifierName, []);
  const rm = await track("RoundManager", [registry, verifier, token, CONFIG, GENESIS_HASH, "ipfs://genesis", admin.address]);
  const dr = await track("DisputeResolver", [registry, rm, CHALLENGE_BOND, VOTING, QUORUM, admin.address]);
  await registry.grantRole(await registry.PROTOCOL_ROLE(), rm);
  await registry.grantRole(await registry.PROTOCOL_ROLE(), dr);
  await token.grantRole(await token.MINTER_ROLE(), rm);
  await rm.grantRole(await rm.DISPUTE_RESOLVER_ROLE(), dr);
  return { admin, registry, verifier, rm, dr, token, deployGas };
}

/** Creates `n` funded, admitted and staked members (fresh random wallets). */
async function addMembers(ctx, n) {
  const members = [];
  for (let i = 0; i < n; i++) {
    const w = ethers.Wallet.createRandom().connect(ethers.provider);
    await ethers.provider.send("hardhat_setBalance", [w.address, "0x56BC75E2D63100000"]); // 100 ETH
    await ctx.registry.addMember(w.address);
    await ctx.registry.connect(w).depositStake({ ...TX, value: MIN_STAKE });
    members.push(w);
  }
  return members;
}

/** One full round with `n` clients, then a disputed round, measuring every call. */
async function measureRound(n) {
  const ctx = await deploy("MockVerifier");
  const members = await addMembers(ctx, n + 1);
  const g = { clients: n };

  g.startRound = await gasOf(ctx.rm.startRound(TX));
  let roundId = await ctx.rm.currentRoundId();
  let round = await ctx.rm.getRound(roundId);
  let aggregator = members.find((m) => m.address === round.aggregator);
  let clients = members.filter((m) => m !== aggregator);

  const submit = [];
  for (const [i, c] of clients.entries()) submit.push(await gasOf(ctx.rm.connect(c).submitUpdate(roundId, 1000 + i, DUMMY_PROOF, TX)));
  g.submitUpdate = median(submit);
  await time.increase(STEP + 1);
  g.advanceToReveal = await gasOf(ctx.rm.advancePhase(roundId, TX));
  const reveal = [];
  for (const [i, c] of clients.entries()) {
    reveal.push(await gasOf(ctx.rm.connect(c).revealUpdate(roundId, `bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzd${i}`, 42 + i, TX)));
  }
  g.revealUpdate = median(reveal);
  await time.increase(STEP + 1);
  g.advanceToAggregate = await gasOf(ctx.rm.advancePhase(roundId, TX));

  // Multi-Krum with f = 2 drops two updates; every other client is accepted.
  const accepted = ((1n << BigInt(n)) - 1n) & ~3n;
  g.postAggregate = await gasOf(
    ctx.rm.connect(aggregator).postAggregate(roundId, ethers.id("m1"), "bafybeimodel1", accepted, { ...TX, value: AGG_BOND }),
  );
  await time.increase(STEP + 1);
  g.finalizeRound = await gasOf(ctx.rm.finalizeRound(roundId, TX));

  // Second round: the aggregate is challenged and overturned.
  await gasOf(ctx.rm.startRound(TX));
  roundId = await ctx.rm.currentRoundId();
  round = await ctx.rm.getRound(roundId);
  aggregator = members.find((m) => m.address === round.aggregator);
  clients = members.filter((m) => m !== aggregator);
  for (const [i, c] of clients.entries()) await ctx.rm.connect(c).submitUpdate(roundId, 2000 + i, DUMMY_PROOF, TX);
  await time.increase(STEP + 1);
  await ctx.rm.advancePhase(roundId, TX);
  for (const [i, c] of clients.entries()) await ctx.rm.connect(c).revealUpdate(roundId, `bafyupdate${i}`, 7 + i, TX);
  await time.increase(STEP + 1);
  await ctx.rm.advancePhase(roundId, TX);
  await ctx.rm.connect(aggregator).postAggregate(roundId, ethers.id("bad"), "bafybad", accepted, { ...TX, value: AGG_BOND });
  const [challenger, v1, v2] = clients;
  g.openChallenge = await gasOf(
    ctx.dr.connect(challenger).openChallenge(roundId, ethers.id("good"), "bafyevidence", { ...TX, value: CHALLENGE_BOND }),
  );
  const disputeId = await ctx.dr.disputeOfRound(roundId);
  g.castVote = await gasOf(ctx.dr.connect(v1).castVote(disputeId, true, TX));
  await ctx.dr.connect(v2).castVote(disputeId, true, TX);
  await time.increase(VOTING + 1);
  g.resolveOverturn = await gasOf(ctx.dr.resolve(disputeId, TX));
  return { g, deployGas: ctx.deployGas };
}

/** submitUpdate with a real proof vs. the mock verifier, same accounts and round. */
async function measureVerification() {
  const fixtures = require("../test/fixtures/proofs.json");
  const signers = await ethers.getSigners();
  const members = signers.slice(2, 7);
  const out = {};
  for (const verifierName of ["MockVerifier", "FixtureGroth16Verifier"]) {
    const ctx = await deploy(verifierName);
    for (const m of members) {
      await ctx.registry.addMember(m.address);
      await ctx.registry.connect(m).depositStake({ value: MIN_STAKE });
    }
    await ctx.rm.startRound(TX);
    const round = await ctx.rm.getRound(1);
    const client = members.find((m) => m.address !== round.aggregator);
    const p = fixtures.proofs[client.address];
    const proof = { a: p.a, b: p.b, c: p.c };
    out[verifierName] = await gasOf(ctx.rm.connect(client).submitUpdate(1, BigInt(p.publicSignals[0]), proof));
    if (verifierName === "FixtureGroth16Verifier") {
      out.verifyProofCall = await ctx.verifier.verifyProof.estimateGas(p.a, p.b, p.c, p.publicSignals);
      out.deployVerifier = ctx.deployGas.FixtureGroth16Verifier;
    }
  }
  return out;
}

async function main() {
  const verification = await measureVerification();
  const realExtra = verification.FixtureGroth16Verifier - verification.MockVerifier;
  console.log(`submitUpdate: mock ${verification.MockVerifier}, real ${verification.FixtureGroth16Verifier} (+${realExtra})`);

  const rows = [];
  let deployGas;
  for (const n of CLIENT_COUNTS) {
    const { g, deployGas: d } = await measureRound(n);
    deployGas = d;
    const perClientMock = g.submitUpdate + g.revealUpdate;
    g.roundTotal =
      g.startRound + BigInt(n) * (perClientMock + realExtra) + g.advanceToReveal + g.advanceToAggregate +
      g.postAggregate + g.finalizeRound;
    rows.push(g);
    console.log(`n=${n}: finalize ${g.finalizeRound}, openChallenge ${g.openChallenge}, round total ${g.roundTotal}`);
  }

  const toNum = (o) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, typeof v === "bigint" ? Number(v) : v]));
  const result = {
    note: "Gas per call; rounds use MockVerifier and add the measured cost of real Groth16 verification to each submission.",
    verification: toNum(verification),
    realVerificationExtraPerSubmission: Number(realExtra),
    deployGas: { ...toNum(deployGas), Groth16Verifier: Number(verification.deployVerifier) },
    rounds: rows.map(toNum),
  };
  fs.mkdirSync(OUT, { recursive: true });
  fs.writeFileSync(path.join(OUT, "gas_scaling.json"), JSON.stringify(result, null, 2));

  const f = (x) => Number(x).toLocaleString("en-US");
  const lines = [
    "Gas per round as the number of clients grows (Hardhat, solc 0.8.24, optimizer on).",
    `Real Groth16 verification adds ${f(realExtra)} gas to each submitUpdate (measured with real proofs).`,
    "",
    "| Clients | submitUpdate (real proof) | revealUpdate | advancePhase (reveal end) | postAggregate | finalizeRound | openChallenge | resolve (overturn) | Whole round |",
    "|---|---|---|---|---|---|---|---|---|",
    ...rows.map(
      (g) =>
        `| ${g.clients} | ${f(g.submitUpdate + realExtra)} | ${f(g.revealUpdate)} | ${f(g.advanceToAggregate)} | ${f(g.postAggregate)} | ${f(g.finalizeRound)} | ${f(g.openChallenge)} | ${f(g.resolveOverturn)} | ${f(g.roundTotal)} |`,
    ),
    "",
    "| Contract | Deployment gas |",
    "|---|---|",
    ...Object.entries(result.deployGas).filter(([k]) => k !== "MockVerifier").map(([k, v]) => `| ${k} | ${f(v)} |`),
  ];
  fs.writeFileSync(path.join(OUT, "gas_scaling.md"), lines.join("\n") + "\n");
  console.log(lines.join("\n"));
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});

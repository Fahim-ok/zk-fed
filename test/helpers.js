// Shared fixture and helpers for the ZK-FedChain test suite.
//
// The default fixture uses MockVerifier so the round logic can be tested
// quickly and deterministically; test/RealVerifier.test.js covers the real
// snarkjs-generated Groth16 verifier with real proofs.
const { ethers } = require("hardhat");
const { time } = require("@nomicfoundation/hardhat-network-helpers");

const MIN_STAKE = ethers.parseEther("1");
const AGG_BOND = ethers.parseEther("0.5");
const CHALLENGE_BOND = ethers.parseEther("0.2");
const STEP = 600; // seconds per phase
const VOTING = 600;
const QUORUM = 2;
const GENESIS_HASH = ethers.id("genesis-adapter");
const DUMMY_PROOF = { a: [0, 0], b: [[0, 0], [0, 0]], c: [0, 0] };

const Phase = { None: 0, Commit: 1, Reveal: 2, Aggregate: 3, Challenge: 4, Disputed: 5, Finalized: 6 };

const CONFIG = {
  commitDuration: STEP,
  revealDuration: STEP,
  aggregateDuration: STEP,
  challengeDuration: STEP,
  normBoundSq: 1n << 40n,
  rewardPerUpdate: ethers.parseEther("10"),
  aggregatorReward: ethers.parseEther("5"),
  aggregatorBond: AGG_BOND,
  invalidProofPenalty: ethers.parseEther("0.3"),
  noRevealPenalty: ethers.parseEther("0.1"),
  aggregatorTimeoutPenalty: ethers.parseEther("0.4"),
  badAggregatePenalty: ethers.parseEther("0.6"),
};

/**
 * Deploys the full system with `numMembers` staked members and wires the
 * roles exactly as scripts/deploy.js does.
 */
async function deploySystem({ numMembers = 5, verifierName = "MockVerifier" } = {}) {
  const [admin, treasury, ...rest] = await ethers.getSigners();
  const members = rest.slice(0, numMembers);
  const outsider = rest[numMembers];

  const token = await ethers.deployContract("FedRewardToken", [admin.address]);
  const registry = await ethers.deployContract("Registry", [MIN_STAKE, treasury.address, admin.address]);
  const verifier = await ethers.deployContract(verifierName);
  const rm = await ethers.deployContract("RoundManager", [
    registry, verifier, token, CONFIG, GENESIS_HASH, "ipfs://genesis", admin.address,
  ]);
  const dr = await ethers.deployContract("DisputeResolver", [
    registry, rm, CHALLENGE_BOND, VOTING, QUORUM, admin.address,
  ]);

  await registry.grantRole(await registry.PROTOCOL_ROLE(), rm);
  await registry.grantRole(await registry.PROTOCOL_ROLE(), dr);
  await token.grantRole(await token.MINTER_ROLE(), rm);
  await rm.grantRole(await rm.DISPUTE_RESOLVER_ROLE(), dr);

  for (const m of members) {
    await registry.addMember(m.address);
    await registry.connect(m).depositStake({ value: MIN_STAKE });
  }
  return { admin, treasury, members, outsider, token, registry, verifier, rm, dr };
}

const deployFixture = () => deploySystem();

/** Starts a round; returns the round id, the aggregator signer and the other members. */
async function startRound(ctx) {
  await ctx.rm.startRound();
  const roundId = await ctx.rm.currentRoundId();
  const round = await ctx.rm.getRound(roundId);
  const aggregator = ctx.members.find((m) => m.address === round.aggregator);
  const clients = ctx.members.filter((m) => m.address !== round.aggregator);
  return { roundId, round, aggregator, clients };
}

/** Commit + reveal for the given clients, then moves the round to Aggregate. */
async function commitAndReveal(ctx, roundId, clients) {
  for (const [i, c] of clients.entries()) {
    await ctx.rm.connect(c).submitUpdate(roundId, 1000 + i, DUMMY_PROOF);
  }
  await time.increase(STEP + 1);
  await ctx.rm.advancePhase(roundId);
  for (const [i, c] of clients.entries()) {
    await ctx.rm.connect(c).revealUpdate(roundId, `ipfs://update-${i}`, 42 + i);
  }
  await time.increase(STEP + 1);
  await ctx.rm.advancePhase(roundId);
}

/** Runs a round up to the Challenge phase with every client accepted. */
async function roundToChallenge(ctx, { bitmap } = {}) {
  const r = await startRound(ctx);
  await commitAndReveal(ctx, r.roundId, r.clients);
  const accepted = bitmap ?? (1n << BigInt(r.clients.length)) - 1n;
  await ctx.rm.connect(r.aggregator).postAggregate(r.roundId, ethers.id("model-r1"), "ipfs://model-r1", accepted, {
    value: AGG_BOND,
  });
  return r;
}

const signerOf = (ctx, address) => ctx.members.find((m) => m.address === address);

module.exports = {
  MIN_STAKE, AGG_BOND, CHALLENGE_BOND, STEP, VOTING, QUORUM, GENESIS_HASH, DUMMY_PROOF, Phase, CONFIG,
  deploySystem, deployFixture, startRound, commitAndReveal, roundToChallenge, signerOf,
};

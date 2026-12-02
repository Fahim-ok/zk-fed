// Real zero-knowledge proofs against the snarkjs-generated Groth16 verifier.
//
// Fixtures (test/fixtures/proofs.json and contracts/test/FixtureGroth16Verifier.sol)
// come from scripts/make-proof-fixtures.js and the real 1,024-value circuit.
// They show that the contract's choice of public signals makes proofs
// non-transferable between members and between rounds.
const { expect } = require("chai");
const { ethers } = require("hardhat");
const { loadFixture, time } = require("@nomicfoundation/hardhat-network-helpers");
const { MIN_STAKE, STEP, CONFIG, deploySystem, startRound } = require("./helpers");
const fixtures = require("./fixtures/proofs.json");

const realFixture = () => deploySystem({ verifierName: "FixtureGroth16Verifier" });
const proofFor = (address) => {
  const p = fixtures.proofs[address];
  return { commitment: BigInt(p.publicSignals[0]), proof: { a: p.a, b: p.b, c: p.c }, publicSignals: p.publicSignals };
};

describe("Real Groth16 verifier (snarkjs fixtures)", function () {
  it("fixtures match the test configuration", function () {
    expect(BigInt(fixtures.normBoundSq)).to.equal(CONFIG.normBoundSq);
    expect(fixtures.roundId).to.equal(1);
  });

  it("verifies a real proof directly and rejects a modified public signal", async function () {
    const ctx = await loadFixture(realFixture);
    const { proof, publicSignals } = proofFor(ctx.members[0].address);
    expect(await ctx.verifier.verifyProof(proof.a, proof.b, proof.c, publicSignals)).to.equal(true);
    const changed = [...publicSignals];
    changed[1] = (BigInt(changed[1]) + 1n).toString(); // different norm bound
    expect(await ctx.verifier.verifyProof(proof.a, proof.b, proof.c, changed)).to.equal(false);
  });

  it("accepts a client's real proof on-chain and stores its commitment", async function () {
    const ctx = await loadFixture(realFixture);
    const { roundId, clients } = await startRound(ctx);
    const c = clients[0];
    const { commitment, proof } = proofFor(c.address);
    const tx = ctx.rm.connect(c).submitUpdate(roundId, commitment, proof);
    await expect(tx).to.emit(ctx.rm, "UpdateSubmitted").withArgs(roundId, c.address, commitment, 0);
    expect((await ctx.rm.getSubmission(roundId, c.address)).commitment).to.equal(commitment);
  });

  it("rejects and slashes a proof replayed by a different member", async function () {
    const ctx = await loadFixture(realFixture);
    const { roundId, clients } = await startRound(ctx);
    const [owner, thief] = clients;
    const { commitment, proof } = proofFor(owner.address);
    await expect(ctx.rm.connect(thief).submitUpdate(roundId, commitment, proof))
      .to.emit(ctx.rm, "ProofRejected")
      .withArgs(roundId, thief.address);
    expect(await ctx.registry.stakeOf(thief.address)).to.equal(MIN_STAKE - CONFIG.invalidProofPenalty);
  });

  it("rejects a proof whose commitment was changed", async function () {
    const ctx = await loadFixture(realFixture);
    const { roundId, clients } = await startRound(ctx);
    const { commitment, proof } = proofFor(clients[0].address);
    await expect(ctx.rm.connect(clients[0]).submitUpdate(roundId, commitment + 1n, proof)).to.emit(
      ctx.rm,
      "ProofRejected",
    );
  });

  it("rejects a malformed proof (points off the curve) at a bounded gas cost", async function () {
    const ctx = await loadFixture(realFixture);
    const { roundId, clients } = await startRound(ctx);
    const malformed = { a: [1, 2], b: [[1, 2], [3, 4]], c: [5, 6] };
    const tx = await ctx.rm.connect(clients[0]).submitUpdate(roundId, 1, malformed, { gasLimit: 2_000_000 });
    await expect(tx).to.emit(ctx.rm, "ProofRejected").withArgs(roundId, clients[0].address);
    const receipt = await tx.wait();
    expect(receipt.gasUsed).to.be.lessThan(800_000n); // VERIFY_GAS_LIMIT plus the slash
  });

  it("rejects a round-1 proof reused in round 2", async function () {
    const ctx = await loadFixture(realFixture);
    const { roundId } = await startRound(ctx);
    await time.increase(STEP + 1);
    await ctx.rm.advancePhase(roundId); // empty round closes
    const r2 = await startRound(ctx);
    expect(r2.roundId).to.equal(2n);
    const c = r2.clients[0];
    const { commitment, proof } = proofFor(c.address);
    await expect(ctx.rm.connect(c).submitUpdate(r2.roundId, commitment, proof))
      .to.emit(ctx.rm, "ProofRejected")
      .withArgs(r2.roundId, c.address);
  });
});

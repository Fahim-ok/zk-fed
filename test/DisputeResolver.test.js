// DisputeResolver: challenges, voting rules, quorum, ties, bonds, stake
// locks, and the backup aggregation after an overturned aggregate.
const { expect } = require("chai");
const { ethers } = require("hardhat");
const { loadFixture, time } = require("@nomicfoundation/hardhat-network-helpers");
const {
  MIN_STAKE, AGG_BOND, CHALLENGE_BOND, STEP, VOTING, GENESIS_HASH, Phase, CONFIG,
  deployFixture, roundToChallenge, signerOf,
} = require("./helpers");

async function openChallenge(ctx) {
  const r = await roundToChallenge(ctx);
  const [challenger, v1, v2, v3] = r.clients;
  await ctx.dr.connect(challenger).openChallenge(r.roundId, ethers.id("correct"), "ipfs://evidence", {
    value: CHALLENGE_BOND,
  });
  const disputeId = await ctx.dr.disputeOfRound(r.roundId);
  return { ...r, challenger, voters: [v1, v2, v3], disputeId };
}

describe("DisputeResolver", function () {
  it("freezes the round and locks the stakes of everyone involved", async function () {
    const ctx = await loadFixture(deployFixture);
    const { roundId, aggregator, challenger, disputeId, clients } = await openChallenge(ctx);
    expect((await ctx.rm.getRound(roundId)).phase).to.equal(Phase.Disputed);

    const d = await ctx.dr.getDispute(disputeId);
    expect(d.challenger).to.equal(challenger.address);
    expect(d.aggregator).to.equal(aggregator.address);
    for (const who of [aggregator, ...clients]) {
      expect(await ctx.registry.lockedUntil(who.address)).to.be.gte(d.voteDeadline);
    }
    await expect(ctx.registry.connect(aggregator).withdrawStake(1n)).to.be.revertedWithCustomError(
      ctx.registry,
      "StakeIsLocked",
    );
  });

  it("validates who can challenge and how", async function () {
    const ctx = await loadFixture(deployFixture);
    const { roundId, aggregator, clients } = await roundToChallenge(ctx);
    const c = clients[0];
    const open = (who, hash, cid = "ipfs://e", value = CHALLENGE_BOND) =>
      ctx.dr.connect(who).openChallenge(roundId, hash, cid, { value });

    await expect(open(ctx.outsider, ethers.id("x"))).to.be.revertedWithCustomError(ctx.dr, "NotEligible");
    await expect(open(c, ethers.id("x"), "ipfs://e", 1n)).to.be.revertedWithCustomError(ctx.dr, "WrongBond");
    await expect(open(c, ethers.ZeroHash)).to.be.revertedWithCustomError(ctx.dr, "EmptyField");
    await expect(open(c, ethers.id("x"), "")).to.be.revertedWithCustomError(ctx.dr, "EmptyField");
    await expect(open(aggregator, ethers.id("x"))).to.be.revertedWithCustomError(ctx.dr, "AggregatorCannotChallenge");
    await expect(open(c, ethers.id("model-r1"))).to.be.revertedWithCustomError(ctx.dr, "SameModelHash");

    await time.increase(STEP + 1); // challenge window over
    await expect(open(c, ethers.id("x"))).to.be.revertedWithCustomError(ctx.rm, "DeadlinePassed");
  });

  it("enforces one vote per eligible non-party member, within the deadline", async function () {
    const ctx = await loadFixture(deployFixture);
    const { aggregator, challenger, voters, disputeId } = await openChallenge(ctx);

    await expect(ctx.dr.connect(challenger).castVote(disputeId, true)).to.be.revertedWithCustomError(
      ctx.dr,
      "PartyCannotVote",
    );
    await expect(ctx.dr.connect(aggregator).castVote(disputeId, false)).to.be.revertedWithCustomError(
      ctx.dr,
      "PartyCannotVote",
    );
    await expect(ctx.dr.connect(ctx.outsider).castVote(disputeId, true)).to.be.revertedWithCustomError(
      ctx.dr,
      "NotEligible",
    );
    await expect(ctx.dr.connect(voters[0]).castVote(disputeId, true))
      .to.emit(ctx.dr, "VoteCast")
      .withArgs(disputeId, voters[0].address, true);
    expect(await ctx.dr.hasVoted(disputeId, voters[0].address)).to.equal(true);
    await expect(ctx.dr.connect(voters[0]).castVote(disputeId, true)).to.be.revertedWithCustomError(
      ctx.dr,
      "AlreadyVoted",
    );
    await expect(ctx.dr.castVote(999, true)).to.be.revertedWithCustomError(ctx.dr, "UnknownDispute");

    await expect(ctx.dr.resolve(disputeId)).to.be.revertedWithCustomError(ctx.dr, "VotingOpen");
    await time.increase(VOTING + 1);
    await expect(ctx.dr.connect(voters[1]).castVote(disputeId, true)).to.be.revertedWithCustomError(
      ctx.dr,
      "VotingClosed",
    );
  });

  it("overturns a bad aggregate, pays the challenger, and assigns a backup aggregator", async function () {
    const ctx = await loadFixture(deployFixture);
    const { roundId, aggregator, challenger, voters, disputeId } = await openChallenge(ctx);
    await ctx.dr.connect(voters[0]).castVote(disputeId, true);
    await ctx.dr.connect(voters[1]).castVote(disputeId, true);
    await time.increase(VOTING + 1);

    // Challenger gets its own bond back plus the aggregator's bond and slashed stake.
    await expect(ctx.dr.resolve(disputeId)).to.changeEtherBalance(
      challenger,
      CHALLENGE_BOND + AGG_BOND + CONFIG.badAggregatePenalty,
    );
    expect(await ctx.registry.stakeOf(aggregator.address)).to.equal(MIN_STAKE - CONFIG.badAggregatePenalty);
    expect(await ctx.registry.reputationOf(aggregator.address)).to.equal(-10);
    await expect(ctx.dr.resolve(disputeId)).to.be.revertedWithCustomError(ctx.dr, "AlreadyResolved");

    // The round goes back to Aggregate with a backup, so honest clients are still rewarded.
    const r = await ctx.rm.getRound(roundId);
    expect(r.phase).to.equal(Phase.Aggregate);
    expect(r.aggregator).to.not.equal(aggregator.address);
    const backup = signerOf(ctx, r.aggregator);
    const good = ethers.id("correct");
    await ctx.rm.connect(backup).postAggregate(roundId, good, "ipfs://good", 0b1111, { value: AGG_BOND });
    await time.increase(STEP + 1);
    await ctx.rm.finalizeRound(roundId);
    const [hash] = await ctx.rm.latestModel();
    expect(hash).to.equal(good);
  });

  it("closes the round unchanged if the backup's aggregate is also overturned", async function () {
    const ctx = await loadFixture(deployFixture);
    const first = await openChallenge(ctx);
    await ctx.dr.connect(first.voters[0]).castVote(first.disputeId, true);
    await ctx.dr.connect(first.voters[1]).castVote(first.disputeId, true);
    await time.increase(VOTING + 1);
    await ctx.dr.resolve(first.disputeId);

    const r = await ctx.rm.getRound(first.roundId);
    const backup = signerOf(ctx, r.aggregator);
    await ctx.rm.connect(backup).postAggregate(first.roundId, ethers.id("bad2"), "ipfs://bad2", 0b1111, {
      value: AGG_BOND,
    });
    // The first aggregator was slashed below the minimum stake, so it can no
    // longer challenge or vote; pick the second challenger and voters from the rest.
    const others = [];
    for (const m of ctx.members) {
      if (m !== backup && m.address !== first.aggregator.address && (await ctx.registry.isEligible(m.address))) {
        others.push(m);
      }
    }
    const [challenger2, voterA, voterB] = others;
    await ctx.dr.connect(challenger2).openChallenge(first.roundId, ethers.id("correct"), "ipfs://e2", {
      value: CHALLENGE_BOND,
    });
    const d2 = await ctx.dr.disputeOfRound(first.roundId);
    await ctx.dr.connect(voterA).castVote(d2, true);
    await ctx.dr.connect(voterB).castVote(d2, true);
    await time.increase(VOTING + 1);
    await ctx.dr.resolve(d2);

    expect((await ctx.rm.getRound(first.roundId)).phase).to.equal(Phase.Finalized);
    const [hash] = await ctx.rm.latestModel();
    expect(hash).to.equal(GENESIS_HASH);
  });

  it("upholds the aggregate on a tie and pays the challenger's bond to the aggregator", async function () {
    const ctx = await loadFixture(deployFixture);
    const { roundId, aggregator, voters, disputeId } = await openChallenge(ctx);
    await ctx.dr.connect(voters[0]).castVote(disputeId, true);
    await ctx.dr.connect(voters[1]).castVote(disputeId, false);
    await time.increase(VOTING + 1);

    // Aggregator receives the challenger's bond, its own bond back, and nothing is slashed.
    await expect(ctx.dr.resolve(disputeId)).to.changeEtherBalance(aggregator, CHALLENGE_BOND + AGG_BOND);
    expect((await ctx.rm.getRound(roundId)).phase).to.equal(Phase.Finalized);
    const [hash] = await ctx.rm.latestModel();
    expect(hash).to.equal(ethers.id("model-r1"));
    expect(await ctx.registry.stakeOf(aggregator.address)).to.equal(MIN_STAKE);
  });

  it("upholds the aggregate when the quorum is not reached", async function () {
    const ctx = await loadFixture(deployFixture);
    const { roundId, voters, disputeId } = await openChallenge(ctx);
    await ctx.dr.connect(voters[0]).castVote(disputeId, true); // 1 vote < quorum of 2
    await time.increase(VOTING + 1);
    await expect(ctx.dr.resolve(disputeId))
      .to.emit(ctx.dr, "DisputeResolved")
      .withArgs(disputeId, roundId, false);
  });

  it("validates parameters and restricts who can change them", async function () {
    const ctx = await loadFixture(deployFixture);
    await expect(ctx.dr.setParams(0, VOTING, 2)).to.be.revertedWithCustomError(ctx.dr, "InvalidParams");
    await expect(ctx.dr.setParams(CHALLENGE_BOND, 0, 2)).to.be.revertedWithCustomError(ctx.dr, "InvalidParams");
    await expect(ctx.dr.setParams(CHALLENGE_BOND, VOTING, 0)).to.be.revertedWithCustomError(ctx.dr, "InvalidParams");
    await expect(ctx.dr.connect(ctx.outsider).setParams(1, 1, 1)).to.be.revertedWithCustomError(
      ctx.dr,
      "AccessControlUnauthorizedAccount",
    );
    await expect(ctx.dr.setParams(1n, 60, 3)).to.emit(ctx.dr, "ParamsUpdated").withArgs(1n, 60, 3);

    const DR = await ethers.getContractFactory("DisputeResolver");
    const [admin] = await ethers.getSigners();
    await expect(DR.deploy(ethers.ZeroAddress, ctx.rm, 1, 1, 1, admin.address)).to.be.revertedWithCustomError(
      DR,
      "ZeroAddress",
    );
  });
});

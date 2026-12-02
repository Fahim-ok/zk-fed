// RoundManager: the full training round, rewards, penalties, backup
// aggregators, configuration, pausing and every validation path.
const { expect } = require("chai");
const { ethers } = require("hardhat");
const { loadFixture, time } = require("@nomicfoundation/hardhat-network-helpers");
const { anyValue } = require("@nomicfoundation/hardhat-chai-matchers/withArgs");
const {
  MIN_STAKE, AGG_BOND, STEP, GENESIS_HASH, DUMMY_PROOF, Phase, CONFIG,
  deployFixture, deploySystem, startRound, commitAndReveal, roundToChallenge, signerOf,
} = require("./helpers");

describe("RoundManager", function () {
  describe("happy path", function () {
    it("runs a full round and pays accepted clients", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId, aggregator, clients } = await startRound(ctx);
      await commitAndReveal(ctx, roundId, clients);

      // Accept the first three updates, filter the fourth.
      const newHash = ethers.id("global-adapter-r1");
      await expect(
        ctx.rm.connect(aggregator).postAggregate(roundId, newHash, "ipfs://model-1", 0b0111, { value: AGG_BOND }),
      )
        .to.emit(ctx.rm, "AggregatePosted")
        .withArgs(roundId, aggregator.address, newHash, "ipfs://model-1", 0b0111);
      expect((await ctx.rm.getRound(roundId)).phase).to.equal(Phase.Challenge);

      await time.increase(STEP + 1);
      await expect(ctx.rm.finalizeRound(roundId)).to.emit(ctx.rm, "RoundFinalized").withArgs(roundId, newHash, 3);

      for (const c of clients.slice(0, 3)) {
        expect(await ctx.token.balanceOf(c.address)).to.equal(CONFIG.rewardPerUpdate);
        expect(await ctx.registry.reputationOf(c.address)).to.equal(1);
      }
      // Filtered by robust aggregation: reputation only, no slashing.
      expect(await ctx.token.balanceOf(clients[3].address)).to.equal(0);
      expect(await ctx.registry.reputationOf(clients[3].address)).to.equal(-1);
      expect(await ctx.registry.stakeOf(clients[3].address)).to.equal(MIN_STAKE);
      // Aggregator: reward minted, bond refunded.
      expect(await ctx.token.balanceOf(aggregator.address)).to.equal(CONFIG.aggregatorReward);
      expect(await ethers.provider.getBalance(ctx.rm)).to.equal(0);

      const [hash, cid, fromRound] = await ctx.rm.latestModel();
      expect([hash, cid, fromRound]).to.deep.equal([newHash, "ipfs://model-1", roundId]);
    });

    it("chains rounds: round 2 starts from round 1's model", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId } = await roundToChallenge(ctx);
      await time.increase(STEP + 1);
      await ctx.rm.finalizeRound(roundId);
      await ctx.rm.startRound();
      expect((await ctx.rm.getRound(2)).prevModelHash).to.equal(ethers.id("model-r1"));
    });

    it("closes an empty round without changing the model", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId } = await startRound(ctx);
      await time.increase(STEP + 1);
      await ctx.rm.advancePhase(roundId);
      expect((await ctx.rm.getRound(roundId)).phase).to.equal(Phase.Finalized);
      const [hash] = await ctx.rm.latestModel();
      expect(hash).to.equal(GENESIS_HASH);
    });
  });

  describe("commit phase", function () {
    it("slashes a client whose proof fails verification (and does not record it)", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId, clients } = await startRound(ctx);
      await ctx.verifier.setResult(false);

      await expect(ctx.rm.connect(clients[0]).submitUpdate(roundId, 7, DUMMY_PROOF))
        .to.emit(ctx.rm, "ProofRejected")
        .withArgs(roundId, clients[0].address);
      expect(await ctx.registry.stakeOf(clients[0].address)).to.equal(MIN_STAKE - CONFIG.invalidProofPenalty);
      expect((await ctx.rm.getSubmission(roundId, clients[0].address)).exists).to.equal(false);
    });

    it("treats a reverting verifier as an invalid proof", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId, clients } = await startRound(ctx);
      await ctx.verifier.setRevert(true);
      await expect(ctx.rm.connect(clients[0]).submitUpdate(roundId, 7, DUMMY_PROOF))
        .to.emit(ctx.rm, "ProofRejected")
        .withArgs(roundId, clients[0].address);
      expect(await ctx.registry.stakeOf(clients[0].address)).to.equal(MIN_STAKE - CONFIG.invalidProofPenalty);
    });

    it("reverts instead of slashing when the transaction has too little gas to verify", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId, clients } = await startRound(ctx);
      await expect(
        ctx.rm.connect(clients[0]).submitUpdate(roundId, 7, DUMMY_PROOF, { gasLimit: 300_000 }),
      ).to.be.revertedWithCustomError(ctx.rm, "InsufficientGas");
      expect(await ctx.registry.stakeOf(clients[0].address)).to.equal(MIN_STAKE);
    });

    it("locks the stake of a submitting client", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId, clients } = await startRound(ctx);
      await ctx.rm.connect(clients[0]).submitUpdate(roundId, 1, DUMMY_PROOF);
      await expect(ctx.registry.connect(clients[0]).withdrawStake(1n)).to.be.revertedWithCustomError(
        ctx.registry,
        "StakeIsLocked",
      );
    });

    it("rejects duplicate, late, non-member, under-staked and aggregator submissions", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId, aggregator, clients } = await startRound(ctx);

      await ctx.rm.connect(clients[0]).submitUpdate(roundId, 1, DUMMY_PROOF);
      await expect(ctx.rm.connect(clients[0]).submitUpdate(roundId, 1, DUMMY_PROOF)).to.be.revertedWithCustomError(
        ctx.rm,
        "AlreadySubmitted",
      );
      await expect(ctx.rm.connect(aggregator).submitUpdate(roundId, 1, DUMMY_PROOF)).to.be.revertedWithCustomError(
        ctx.rm,
        "AggregatorCannotSubmit",
      );
      await expect(ctx.rm.connect(ctx.outsider).submitUpdate(roundId, 1, DUMMY_PROOF))
        .to.be.revertedWithCustomError(ctx.rm, "NotEligible")
        .withArgs(ctx.outsider.address);

      await ctx.registry.connect(clients[1]).withdrawStake(1n); // below the minimum stake
      await expect(ctx.rm.connect(clients[1]).submitUpdate(roundId, 1, DUMMY_PROOF)).to.be.revertedWithCustomError(
        ctx.rm,
        "NotEligible",
      );

      await time.increase(STEP + 1);
      await expect(ctx.rm.connect(clients[2]).submitUpdate(roundId, 1, DUMMY_PROOF)).to.be.revertedWithCustomError(
        ctx.rm,
        "DeadlinePassed",
      );
    });

    it("rejects actions in the wrong phase", async function () {
      const ctx = await loadFixture(deployFixture);
      await expect(ctx.rm.submitUpdate(99, 1, DUMMY_PROOF)).to.be.revertedWithCustomError(ctx.rm, "WrongPhase");
      const { roundId, clients } = await startRound(ctx);
      await expect(ctx.rm.connect(clients[0]).revealUpdate(roundId, "ipfs://x", 1)).to.be.revertedWithCustomError(
        ctx.rm,
        "WrongPhase",
      );
      await expect(ctx.rm.finalizeRound(roundId)).to.be.revertedWithCustomError(ctx.rm, "WrongPhase");
      await expect(ctx.rm.advancePhase(roundId)).to.be.revertedWithCustomError(ctx.rm, "PhaseNotOver");
      await expect(ctx.rm.startRound()).to.be.revertedWithCustomError(ctx.rm, "PreviousRoundOpen");
    });
  });

  describe("reveal phase", function () {
    it("validates reveals and slashes clients that never reveal", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId, aggregator, clients } = await startRound(ctx);
      await ctx.rm.connect(clients[0]).submitUpdate(roundId, 1, DUMMY_PROOF);
      await ctx.rm.connect(clients[1]).submitUpdate(roundId, 2, DUMMY_PROOF);
      await time.increase(STEP + 1);
      await expect(ctx.rm.advancePhase(roundId)).to.emit(ctx.rm, "PhaseAdvanced").withArgs(roundId, Phase.Reveal);

      await expect(ctx.rm.connect(clients[1]).revealUpdate(roundId, "", 5)).to.be.revertedWithCustomError(
        ctx.rm,
        "EmptyField",
      );
      await expect(ctx.rm.connect(aggregator).revealUpdate(roundId, "ipfs://u", 5)).to.be.revertedWithCustomError(
        ctx.rm,
        "NoSubmission",
      );
      await expect(ctx.rm.connect(clients[1]).revealUpdate(roundId, "ipfs://u", 5))
        .to.emit(ctx.rm, "UpdateRevealed")
        .withArgs(roundId, clients[1].address, "ipfs://u", 5);
      await expect(ctx.rm.connect(clients[1]).revealUpdate(roundId, "ipfs://u", 5)).to.be.revertedWithCustomError(
        ctx.rm,
        "AlreadyRevealed",
      );

      await time.increase(STEP + 1);
      await ctx.rm.advancePhase(roundId);
      expect(await ctx.registry.stakeOf(clients[0].address)).to.equal(MIN_STAKE - CONFIG.noRevealPenalty);
      expect(await ctx.registry.stakeOf(clients[1].address)).to.equal(MIN_STAKE);
    });
  });

  describe("aggregate phase", function () {
    it("only accepts the selected aggregator, the exact bond and a valid accepted set", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId, aggregator, clients } = await startRound(ctx);
      // Clients 0-2 reveal, client 3 commits but does not reveal.
      for (const [i, c] of clients.entries()) await ctx.rm.connect(c).submitUpdate(roundId, i + 1, DUMMY_PROOF);
      await time.increase(STEP + 1);
      await ctx.rm.advancePhase(roundId);
      for (const c of clients.slice(0, 3)) await ctx.rm.connect(c).revealUpdate(roundId, "ipfs://u", 1);
      await time.increase(STEP + 1);
      await ctx.rm.advancePhase(roundId);

      const h = ethers.id("m");
      const post = (who, bitmap, opts = { value: AGG_BOND }, hash = h, cid = "ipfs://m") =>
        ctx.rm.connect(who).postAggregate(roundId, hash, cid, bitmap, opts);

      await expect(post(clients[0], 1)).to.be.revertedWithCustomError(ctx.rm, "NotAggregator");
      await expect(post(aggregator, 1, { value: 1n })).to.be.revertedWithCustomError(ctx.rm, "WrongBond");
      await expect(post(aggregator, 1, { value: AGG_BOND }, ethers.ZeroHash)).to.be.revertedWithCustomError(
        ctx.rm,
        "EmptyField",
      );
      await expect(post(aggregator, 0b1000)).to.be.revertedWithCustomError(ctx.rm, "InvalidAcceptedSet"); // not revealed
      await expect(post(aggregator, 0b10000)).to.be.revertedWithCustomError(ctx.rm, "InvalidAcceptedSet"); // no such index
      await expect(post(aggregator, 0b0111)).to.emit(ctx.rm, "AggregatePosted");
    });

    it("rejects a late aggregate", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId, aggregator, clients } = await startRound(ctx);
      await commitAndReveal(ctx, roundId, clients);
      await time.increase(STEP + 1);
      await expect(
        ctx.rm.connect(aggregator).postAggregate(roundId, ethers.id("m"), "ipfs://m", 1, { value: AGG_BOND }),
      ).to.be.revertedWithCustomError(ctx.rm, "DeadlinePassed");
    });

    it("slashes a timed-out aggregator and hands the round to a backup", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId, aggregator, clients } = await startRound(ctx);
      await commitAndReveal(ctx, roundId, clients);
      await time.increase(STEP + 1);

      await expect(ctx.rm.advancePhase(roundId))
        .to.emit(ctx.rm, "AggregatorReassigned")
        .withArgs(roundId, aggregator.address, anyValue, anyValue);
      expect(await ctx.registry.stakeOf(aggregator.address)).to.equal(MIN_STAKE - CONFIG.aggregatorTimeoutPenalty);

      const r = await ctx.rm.getRound(roundId);
      expect(r.phase).to.equal(Phase.Aggregate);
      expect(r.aggregatorAttempts).to.equal(2);
      expect(r.aggregator).to.not.equal(aggregator.address);

      // The backup posts and the round completes normally.
      const backup = signerOf(ctx, r.aggregator);
      await ctx.rm.connect(backup).postAggregate(roundId, ethers.id("m2"), "ipfs://m2", 0b1111, { value: AGG_BOND });
      await time.increase(STEP + 1);
      await expect(ctx.rm.finalizeRound(roundId)).to.emit(ctx.rm, "RoundFinalized");
    });

    it("closes the round if the backup aggregator also times out", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId, clients } = await startRound(ctx);
      await commitAndReveal(ctx, roundId, clients);
      await time.increase(STEP + 1);
      await ctx.rm.advancePhase(roundId); // primary times out -> backup
      await time.increase(STEP + 1);
      await ctx.rm.advancePhase(roundId); // backup times out -> closed
      expect((await ctx.rm.getRound(roundId)).phase).to.equal(Phase.Finalized);
      const [hash] = await ctx.rm.latestModel();
      expect(hash).to.equal(GENESIS_HASH);
    });
  });

  describe("challenge phase", function () {
    it("cannot be finalized before the challenge window ends", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId } = await roundToChallenge(ctx);
      await expect(ctx.rm.finalizeRound(roundId)).to.be.revertedWithCustomError(ctx.rm, "PhaseNotOver");
      // advancePhase only handles Commit, Reveal and Aggregate; the challenge window ends with finalizeRound.
      await expect(ctx.rm.advancePhase(roundId)).to.be.revertedWithCustomError(ctx.rm, "WrongPhase");
    });

    it("dispute hooks are restricted to the DisputeResolver", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId } = await roundToChallenge(ctx);
      await expect(ctx.rm.markDisputed(roundId)).to.be.revertedWithCustomError(
        ctx.rm,
        "AccessControlUnauthorizedAccount",
      );
      await expect(ctx.rm.resolveDispute(roundId, true, ctx.members[0].address)).to.be.revertedWithCustomError(
        ctx.rm,
        "AccessControlUnauthorizedAccount",
      );
    });
  });

  describe("governance", function () {
    it("validates and applies config changes only between rounds", async function () {
      const ctx = await loadFixture(deployFixture);
      const bad = { ...CONFIG, commitDuration: 0 };
      await expect(ctx.rm.setConfig(bad)).to.be.revertedWithCustomError(ctx.rm, "InvalidConfig");
      await expect(ctx.rm.setConfig({ ...CONFIG, normBoundSq: 0 })).to.be.revertedWithCustomError(
        ctx.rm,
        "InvalidConfig",
      );
      await expect(ctx.rm.setConfig({ ...CONFIG, normBoundSq: 1n << 64n })).to.be.revertedWithCustomError(
        ctx.rm,
        "InvalidConfig",
      );
      await expect(ctx.rm.setConfig({ ...CONFIG, aggregatorBond: 0 })).to.be.revertedWithCustomError(
        ctx.rm,
        "InvalidConfig",
      );
      await expect(ctx.rm.connect(ctx.outsider).setConfig(CONFIG)).to.be.revertedWithCustomError(
        ctx.rm,
        "AccessControlUnauthorizedAccount",
      );

      const updated = { ...CONFIG, rewardPerUpdate: 1n };
      await expect(ctx.rm.setConfig(updated)).to.emit(ctx.rm, "ConfigUpdated");
      expect((await ctx.rm.getConfig()).rewardPerUpdate).to.equal(1n);

      await ctx.rm.startRound();
      await expect(ctx.rm.setConfig(CONFIG)).to.be.revertedWithCustomError(ctx.rm, "PreviousRoundOpen");
    });

    it("pause blocks new rounds and submissions but not settlement", async function () {
      const ctx = await loadFixture(deployFixture);
      const { roundId, clients } = await startRound(ctx);
      await ctx.rm.connect(clients[0]).submitUpdate(roundId, 1, DUMMY_PROOF);

      await expect(ctx.rm.connect(ctx.outsider).pause()).to.be.revertedWithCustomError(
        ctx.rm,
        "AccessControlUnauthorizedAccount",
      );
      await ctx.rm.pause();
      await expect(ctx.rm.connect(clients[1]).submitUpdate(roundId, 2, DUMMY_PROOF)).to.be.revertedWithCustomError(
        ctx.rm,
        "EnforcedPause",
      );
      // The open round can still move forward and be revealed.
      await time.increase(STEP + 1);
      await ctx.rm.advancePhase(roundId);
      await ctx.rm.connect(clients[0]).revealUpdate(roundId, "ipfs://u", 1);

      await ctx.rm.unpause();
      await time.increase(STEP + 1);
      await ctx.rm.advancePhase(roundId);
    });

    it("rejects zero addresses, empty genesis and invalid config at deployment", async function () {
      const ctx = await loadFixture(deployFixture);
      const RM = await ethers.getContractFactory("RoundManager");
      const [admin] = await ethers.getSigners();
      const args = [ctx.registry, ctx.verifier, ctx.token, CONFIG, GENESIS_HASH, "ipfs://g", admin.address];
      const withArg = (i, v) => args.map((a, j) => (j === i ? v : a));

      await expect(RM.deploy(...withArg(0, ethers.ZeroAddress))).to.be.revertedWithCustomError(RM, "ZeroAddress");
      await expect(RM.deploy(...withArg(6, ethers.ZeroAddress))).to.be.revertedWithCustomError(RM, "ZeroAddress");
      await expect(RM.deploy(...withArg(4, ethers.ZeroHash))).to.be.revertedWithCustomError(RM, "EmptyField");
      await expect(RM.deploy(...withArg(3, { ...CONFIG, revealDuration: 0 }))).to.be.revertedWithCustomError(
        RM,
        "InvalidConfig",
      );
    });

    it("cannot start a round without any staked member", async function () {
      const ctx = await deploySystem({ numMembers: 0 });
      await expect(ctx.rm.startRound()).to.be.revertedWithCustomError(ctx.rm, "NoEligibleAggregator");
    });
  });

  describe("FedRewardToken", function () {
    it("only the RoundManager can mint", async function () {
      const ctx = await loadFixture(deployFixture);
      await expect(ctx.token.connect(ctx.outsider).mint(ctx.outsider.address, 1n)).to.be.revertedWithCustomError(
        ctx.token,
        "AccessControlUnauthorizedAccount",
      );
      const Token = await ethers.getContractFactory("FedRewardToken");
      await expect(Token.deploy(ethers.ZeroAddress)).to.be.revertedWithCustomError(Token, "ZeroAddress");
    });
  });
});

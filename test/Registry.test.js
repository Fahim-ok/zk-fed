// Registry: membership, stake, slashing, reputation and access control.
const { expect } = require("chai");
const { ethers } = require("hardhat");
const { loadFixture, time } = require("@nomicfoundation/hardhat-network-helpers");
const { MIN_STAKE, deployFixture } = require("./helpers");

describe("Registry", function () {
  describe("membership (admin only)", function () {
    it("adds members and keeps the member list dense after removal", async function () {
      const { registry, members } = await loadFixture(deployFixture);
      expect(await registry.memberCount()).to.equal(5);

      await expect(registry.removeMember(members[1].address))
        .to.emit(registry, "MemberRemoved")
        .withArgs(members[1].address);
      expect(await registry.memberCount()).to.equal(4);
      expect(await registry.isMember(members[1].address)).to.equal(false);
      const listed = [];
      for (let i = 0; i < 4; i++) listed.push(await registry.memberAt(i));
      expect(listed).to.not.include(members[1].address);
    });

    it("rejects non-admin callers, duplicates, zero address and unknown members", async function () {
      const { registry, members, outsider } = await loadFixture(deployFixture);
      await expect(registry.connect(outsider).addMember(outsider.address)).to.be.revertedWithCustomError(
        registry,
        "AccessControlUnauthorizedAccount",
      );
      await expect(registry.addMember(members[0].address))
        .to.be.revertedWithCustomError(registry, "AlreadyMember")
        .withArgs(members[0].address);
      await expect(registry.addMember(ethers.ZeroAddress)).to.be.revertedWithCustomError(registry, "ZeroAddress");
      await expect(registry.removeMember(outsider.address)).to.be.revertedWithCustomError(registry, "NotMember");
    });

    it("lets governance update the minimum stake and treasury with events", async function () {
      const { registry, members, outsider } = await loadFixture(deployFixture);
      await expect(registry.setMinStake(MIN_STAKE * 2n))
        .to.emit(registry, "MinStakeUpdated")
        .withArgs(MIN_STAKE, MIN_STAKE * 2n);
      expect(await registry.isEligible(members[0].address)).to.equal(false);

      await expect(registry.setTreasury(outsider.address)).to.emit(registry, "TreasuryUpdated");
      await expect(registry.setTreasury(ethers.ZeroAddress)).to.be.revertedWithCustomError(registry, "ZeroAddress");
      await expect(registry.connect(outsider).setMinStake(0)).to.be.revertedWithCustomError(
        registry,
        "AccessControlUnauthorizedAccount",
      );
    });
  });

  describe("stake", function () {
    it("only allow-listed members can stake, and zero deposits are rejected", async function () {
      const { registry, members, outsider } = await loadFixture(deployFixture);
      await expect(registry.connect(outsider).depositStake({ value: MIN_STAKE })).to.be.revertedWithCustomError(
        registry,
        "NotMember",
      );
      await expect(registry.connect(members[0]).depositStake({ value: 0 })).to.be.revertedWithCustomError(
        registry,
        "ZeroAmount",
      );
    });

    it("withdraws unlocked stake and updates eligibility", async function () {
      const { registry, members } = await loadFixture(deployFixture);
      const m = members[0];
      await expect(registry.connect(m).withdrawStake(MIN_STAKE / 2n)).to.changeEtherBalances(
        [m, registry],
        [MIN_STAKE / 2n, -(MIN_STAKE / 2n)],
      );
      expect(await registry.isEligible(m.address)).to.equal(false);
    });

    it("rejects withdrawals that are zero, too large, or locked", async function () {
      const { registry, members } = await loadFixture(deployFixture);
      const m = members[0];
      await expect(registry.connect(m).withdrawStake(0)).to.be.revertedWithCustomError(registry, "ZeroAmount");
      await expect(registry.connect(m).withdrawStake(MIN_STAKE + 1n)).to.be.revertedWithCustomError(
        registry,
        "InsufficientStake",
      );

      // Grant the protocol role to the admin to exercise lockStake directly.
      const [admin] = await ethers.getSigners();
      await registry.grantRole(await registry.PROTOCOL_ROLE(), admin.address);
      const until = (await time.latest()) + 1000;
      await expect(registry.lockStake(m.address, until)).to.emit(registry, "StakeLocked");
      await expect(registry.connect(m).withdrawStake(1n)).to.be.revertedWithCustomError(registry, "StakeIsLocked");

      // A shorter lock never shortens an existing one.
      await registry.lockStake(m.address, until - 500);
      expect(await registry.lockedUntil(m.address)).to.equal(until);

      await time.increaseTo(until + 1);
      await expect(registry.connect(m).withdrawStake(1n)).to.not.be.reverted;
    });
  });

  describe("protocol hooks (PROTOCOL_ROLE only)", function () {
    it("only protocol contracts can slash, lock or change reputation", async function () {
      const { registry, members, outsider } = await loadFixture(deployFixture);
      const target = members[0].address;
      for (const call of [
        registry.connect(outsider).slash(target, 1n, ethers.encodeBytes32String("X"), ethers.ZeroAddress),
        registry.connect(outsider).lockStake(target, 1n),
        registry.connect(outsider).adjustReputation(target, -1),
      ]) {
        await expect(call).to.be.revertedWithCustomError(registry, "AccessControlUnauthorizedAccount");
      }
    });

    it("caps a slash at the member's stake and pays the treasury or a beneficiary", async function () {
      const { registry, members, treasury } = await loadFixture(deployFixture);
      const [admin] = await ethers.getSigners();
      await registry.grantRole(await registry.PROTOCOL_ROLE(), admin.address);
      const reason = ethers.encodeBytes32String("TEST");

      await expect(registry.slash(members[0].address, MIN_STAKE * 5n, reason, ethers.ZeroAddress))
        .to.emit(registry, "Slashed")
        .withArgs(members[0].address, MIN_STAKE, reason, treasury.address);
      expect(await registry.stakeOf(members[0].address)).to.equal(0);

      await expect(registry.slash(members[1].address, 100n, reason, members[2].address)).to.changeEtherBalance(
        members[2],
        100n,
      );
    });

    it("tracks signed reputation", async function () {
      const { registry, members } = await loadFixture(deployFixture);
      const [admin] = await ethers.getSigners();
      await registry.grantRole(await registry.PROTOCOL_ROLE(), admin.address);
      await registry.adjustReputation(members[0].address, 3);
      await expect(registry.adjustReputation(members[0].address, -5))
        .to.emit(registry, "ReputationChanged")
        .withArgs(members[0].address, -5, -2);
    });
  });

  it("rejects zero addresses at deployment", async function () {
    const [admin] = await ethers.getSigners();
    const Registry = await ethers.getContractFactory("Registry");
    await expect(Registry.deploy(MIN_STAKE, ethers.ZeroAddress, admin.address)).to.be.revertedWithCustomError(
      Registry,
      "ZeroAddress",
    );
  });
});

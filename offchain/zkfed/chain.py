"""web3.py wrapper around the deployed ZK-FedChain contracts.

ABIs are read from the Hardhat artifacts and addresses from
deployments/<network>.json, both produced by the JavaScript tool-chain, so
the Python nodes never hard-code contract details. Every transaction receipt
is kept in `receipts` with a label, which the end-to-end run uses to report
gas per function.
"""

from __future__ import annotations

import json
import time
from typing import Any

from web3 import Web3

from .config import NodeConfig

# Must match FedTypes.Phase in contracts/libraries/FedTypes.sol
PHASES = ["None", "Commit", "Reveal", "Aggregate", "Challenge", "Disputed", "Finalized"]
ROUND_FIELDS = [
    "phase", "commitDeadline", "revealDeadline", "aggregateDeadline", "challengeDeadline",
    "aggregator", "aggregatorBond", "prevModelHash", "modelHash", "modelCID",
    "acceptedBitmap", "numSubmissions", "aggregatorAttempts",
]
CONFIG_FIELDS = [
    "commitDuration", "revealDuration", "aggregateDuration", "challengeDuration", "normBoundSq",
    "rewardPerUpdate", "aggregatorReward", "aggregatorBond", "invalidProofPenalty", "noRevealPenalty",
    "aggregatorTimeoutPenalty", "badAggregatePenalty",
]
SUBMISSION_FIELDS = ["commitment", "salt", "updateCID", "index", "revealed", "exists"]


class FedChain:
    """Connection to RoundManager, Registry and DisputeResolver for one account."""

    def __init__(self, cfg: NodeConfig, private_key: str | None = None, w3: Web3 | None = None):
        self.cfg = cfg
        self.w3 = w3 or Web3(Web3.HTTPProvider(cfg.rpc_url))
        key = private_key or cfg.private_key
        self.account = self.w3.eth.account.from_key(key) if key else None
        self.receipts: list[tuple[str, Any]] = []

        deployment = json.loads(cfg.deployment_file.read_text())
        self.round_manager = self._contract("RoundManager", deployment["RoundManager"])
        self.registry = self._contract("Registry", deployment["Registry"])
        self.dispute_resolver = self._contract("DisputeResolver", deployment["DisputeResolver"])
        self.token = self._contract("FedRewardToken", deployment["FedRewardToken"])

    @property
    def address(self) -> str:
        return self.account.address

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    def current_round(self) -> int:
        return self.round_manager.functions.currentRoundId().call()

    def get_round(self, round_id: int) -> dict[str, Any]:
        """FedTypes.Round as a dict, with the phase name resolved."""
        out = dict(zip(ROUND_FIELDS, self.round_manager.functions.getRound(round_id).call()))
        out["phaseName"] = PHASES[out["phase"]]
        return out

    def config(self) -> dict[str, int]:
        return dict(zip(CONFIG_FIELDS, self.round_manager.functions.getConfig().call()))

    def latest_model(self) -> tuple[bytes, str, int]:
        """(model hash, storage CID, round that produced it)."""
        return tuple(self.round_manager.functions.latestModel().call())

    def submitters(self, round_id: int) -> list[str]:
        return self.round_manager.functions.submittersOf(round_id).call()

    def submission(self, round_id: int, client: str) -> dict[str, Any]:
        return dict(zip(SUBMISSION_FIELDS, self.round_manager.functions.getSubmission(round_id, client).call()))

    def norm_bound_sq(self) -> int:
        return self.config()["normBoundSq"]

    def is_eligible(self, member: str) -> bool:
        """Allow-listed and staked at least the minimum (Registry.isEligible)."""
        return self.registry.functions.isEligible(member).call()

    def stake_of(self, member: str) -> int:
        return self.registry.functions.stakeOf(member).call()

    def reputation_of(self, member: str) -> int:
        return self.registry.functions.reputationOf(member).call()

    def rewards_of(self, member: str) -> int:
        return self.token.functions.balanceOf(member).call()

    # ------------------------------------------------------------------
    # Writes (one method per contract entry point used by the nodes)
    # ------------------------------------------------------------------

    def add_member(self, member: str):
        return self._send(self.registry.functions.addMember(member), label="Registry.addMember")

    def deposit_stake(self, amount_wei: int):
        return self._send(self.registry.functions.depositStake(), value=amount_wei, label="Registry.depositStake")

    def start_round(self):
        return self._send(self.round_manager.functions.startRound(), label="RoundManager.startRound")

    def submit_update(self, round_id: int, commitment: int, proof: dict):
        """proof = {"a": [..2], "b": [[..2],[..2]], "c": [..2]} in snarkjs calldata order."""
        fn = self.round_manager.functions.submitUpdate(round_id, commitment, (proof["a"], proof["b"], proof["c"]))
        return self._send(fn, label="RoundManager.submitUpdate")

    def reveal_update(self, round_id: int, update_cid: str, salt: int):
        return self._send(self.round_manager.functions.revealUpdate(round_id, update_cid, salt),
                          label="RoundManager.revealUpdate")

    def post_aggregate(self, round_id: int, model_hash: bytes, model_cid: str, accepted_bitmap: int, bond_wei: int):
        fn = self.round_manager.functions.postAggregate(round_id, model_hash, model_cid, accepted_bitmap)
        return self._send(fn, value=bond_wei, label="RoundManager.postAggregate")

    def advance_phase(self, round_id: int):
        return self._send(self.round_manager.functions.advancePhase(round_id), label="RoundManager.advancePhase")

    def finalize_round(self, round_id: int):
        return self._send(self.round_manager.functions.finalizeRound(round_id), label="RoundManager.finalizeRound")

    def open_challenge(self, round_id: int, claimed_hash: bytes, evidence_cid: str, bond_wei: int):
        fn = self.dispute_resolver.functions.openChallenge(round_id, claimed_hash, evidence_cid)
        return self._send(fn, value=bond_wei, label="DisputeResolver.openChallenge")

    def cast_vote(self, dispute_id: int, support_challenger: bool):
        return self._send(self.dispute_resolver.functions.castVote(dispute_id, support_challenger),
                          label="DisputeResolver.castVote")

    def resolve(self, dispute_id: int):
        return self._send(self.dispute_resolver.functions.resolve(dispute_id), label="DisputeResolver.resolve")

    def set_mock_result(self, result: bool):
        """Development only: makes MockVerifier accept or reject the next proofs."""
        deployment = json.loads(self.cfg.deployment_file.read_text())
        if deployment["verifier"]["name"] != "MockVerifier":
            raise RuntimeError("only available with MockVerifier")
        mock = self._contract("MockVerifier", deployment["verifier"]["address"], folder="mocks/")
        return self._send(mock.functions.setResult(result), label="MockVerifier.setResult")

    # ------------------------------------------------------------------
    # Time helpers
    # ------------------------------------------------------------------

    def is_dev_chain(self) -> bool:
        return self.w3.eth.chain_id == 31337  # Hardhat / Anvil

    def wait_until(self, timestamp: int) -> None:
        """Waits until the chain time passes `timestamp` (instantly on a dev chain)."""
        now = self.w3.eth.get_block("latest")["timestamp"]
        if now > timestamp:
            return
        if self.is_dev_chain():
            self.w3.provider.make_request("evm_increaseTime", [int(timestamp - now + 1)])
            self.w3.provider.make_request("evm_mine", [])
        else:
            while self.w3.eth.get_block("latest")["timestamp"] <= timestamp:
                time.sleep(5)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _contract(self, name: str, address: str, folder: str = ""):
        artifact = self.cfg.artifacts_dir / f"{folder}{name}.sol" / f"{name}.json"
        abi = json.loads(artifact.read_text())["abi"]
        return self.w3.eth.contract(address=Web3.to_checksum_address(address), abi=abi)

    def _send(self, fn, value: int = 0, label: str = ""):
        """Builds, signs and sends a transaction; returns the receipt (raises on revert)."""
        if self.account is None:
            raise RuntimeError("no private key configured; this node is read-only")
        base = {"from": self.account.address, "value": value}
        # Pad the estimate: aggregator selection depends on block.prevrandao, so
        # the executed path can be a little longer than the estimated one.
        gas = min(int(fn.estimate_gas(base) * 1.3) + 50_000, 15_000_000)  # stay under the per-tx gas cap
        tx = fn.build_transaction({**base, "gas": gas, "nonce": self.w3.eth.get_transaction_count(self.account.address)})
        signed = self.account.sign_transaction(tx)
        raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction  # web3 v7+ / v6
        receipt = self.w3.eth.wait_for_transaction_receipt(self.w3.eth.send_raw_transaction(raw))
        if receipt["status"] != 1:
            raise RuntimeError(f"{label or 'transaction'} reverted")
        self.receipts.append((label, receipt))
        return receipt

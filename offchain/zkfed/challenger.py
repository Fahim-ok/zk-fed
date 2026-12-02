"""Challenger / voter node (any staked member).

During the Challenge phase a member re-runs the deterministic aggregation on
the revealed updates and compares the resulting model hash with the one the
aggregator posted. On a mismatch it opens a dispute; while a dispute is open,
every other member uses the same check to decide its vote.
"""

from __future__ import annotations

from .aggregator import Aggregator


class Challenger(Aggregator):
    """Reuses the aggregator's verification and aggregation code so results are identical."""

    def recompute_model_hash(self, round_id: int) -> bytes:
        _, model_hash, _ = self.compute_aggregate(round_id)
        return bytes(model_hash)

    def check_round(self, round_id: int) -> bool:
        """True if the posted aggregate matches this node's own re-execution."""
        posted = bytes(self.chain.get_round(round_id)["modelHash"])
        return self.recompute_model_hash(round_id) == posted

    def challenge_if_wrong(self, round_id: int, evidence_cid: str = "local://evidence") -> int | None:
        """Opens a dispute when the posted aggregate is wrong; returns the dispute id."""
        if self.check_round(round_id):
            return None
        bond = self.chain.dispute_resolver.functions.challengeBond().call()
        self.chain.open_challenge(round_id, self.recompute_model_hash(round_id), evidence_cid, bond)
        return self.chain.dispute_resolver.functions.disputeOfRound(round_id).call()

    def vote(self, dispute_id: int):
        """Votes for the challenger if this node's re-execution disagrees with the aggregator."""
        round_id = self.chain.dispute_resolver.functions.getDispute(dispute_id).call()[0]
        return self.chain.cast_vote(dispute_id, support_challenger=not self.check_round(round_id))

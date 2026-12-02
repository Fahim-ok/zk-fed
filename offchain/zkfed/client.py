"""FL client node.

One round on the client side:
  1. download the latest global model (RoundManager.latestModel -> storage),
  2. train locally on private data (behaviour may be malicious in experiments),
  3. quantize the update to signed 16-bit fixed point,
  4. prove with Groth16 that its squared norm is within the on-chain bound
     (the circuit also outputs the Poseidon commitment),
  5. submitUpdate(roundId, commitment, proof) during the Commit phase,
  6. after the commit deadline, upload the update and revealUpdate(roundId, cid, salt).

A client whose update is above the bound cannot produce a valid proof. In
the experiments such a client submits a garbage proof instead, which the
contract rejects and punishes by slashing.
"""

from __future__ import annotations

import secrets

import numpy as np

from .aggregator import params_from_bytes, update_to_bytes
from .attacks import make_update
from .prover import ProofError, ProofResult, build_circuit_input
from .quantize import quantize, squared_norm

GARBAGE_PROOF = {"a": [1, 2], "b": [[1, 2], [3, 4]], "c": [5, 6]}


class FLClient:
    def __init__(self, cfg, task, data, chain, store, behavior: str = "honest", seed: int = 0, name: str = ""):
        self.cfg, self.task, self.data, self.chain, self.store = cfg, task, data, chain, store
        self.behavior = behavior
        self.rng = np.random.default_rng(seed)
        self.name = name or chain.address[:8]
        self._pending: dict[int, tuple[np.ndarray, int]] = {}  # round -> (quantized update, salt)

    # ---- steps 1-3 -----------------------------------------------------

    def prepare(self, round_id: int) -> tuple[dict, np.ndarray, int]:
        """Trains and quantizes; returns (circuit input, quantized update, salt)."""
        _, model_cid, _ = self.chain.latest_model()
        params = params_from_bytes(self.store.cat(model_cid))
        bound = self.chain.norm_bound_sq()
        norm_cap = float(np.sqrt(bound)) / self.cfg.quant_scale
        update = make_update(self.task, params, self.data, self.behavior, self.rng, norm_cap=norm_cap)
        q = quantize(update, self.cfg.quant_scale)
        salt = secrets.randbelow(2**248)
        circuit_input = build_circuit_input(q, salt, round_id, self.chain.address, bound, self.cfg.circuit_dim)
        return circuit_input, q, salt

    # ---- steps 4-6 -----------------------------------------------------

    def submit(self, round_id: int, q: np.ndarray, salt: int, proof: ProofResult | ProofError):
        """Submits a valid proof, or a garbage proof if the update could not be proven."""
        if isinstance(proof, ProofResult):
            self._pending[round_id] = (q, salt)
            return self.chain.submit_update(round_id, proof.commitment, proof.proof)
        return self.chain.submit_update(round_id, 1, GARBAGE_PROOF)

    def reveal(self, round_id: int) -> str | None:
        """Uploads the committed update and reveals its CID and salt."""
        if round_id not in self._pending:
            return None
        q, salt = self._pending.pop(round_id)
        cid = self.store.add_bytes(update_to_bytes(q), name=f"update-r{round_id}.bin")
        self.chain.reveal_update(round_id, cid, salt)
        return cid

    @staticmethod
    def update_norm_sq(q: np.ndarray) -> int:
        return squared_norm(q)

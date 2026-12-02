"""Off-chain recomputation of update commitments.

The circuit outputs Poseidon(chain(packed update), salt, roundId, client).
The aggregator and challengers must recompute exactly the same value from a
revealed update file to confirm it is the update that was proven on-chain.
Poseidon over BN254 is computed by the Node helper offchain/js/commitment.js
(circomlibjs, the same implementation the circuit is built from); this module
calls it once per batch.
"""

from __future__ import annotations

import json
import subprocess

import numpy as np

from .config import NodeConfig


def compute_commitments(cfg: NodeConfig, items: list[dict]) -> list[int]:
    """Commitments for a batch of updates.

    Args:
        items: dicts with keys delta (int sequence), salt, round_id, client (hex address).
    """
    payload = {
        "dim": cfg.circuit_dim,
        "pack": cfg.circuit_pack,
        "items": [
            {
                "delta": [int(x) for x in np.asarray(it["delta"]).ravel()],
                "salt": str(it["salt"]),
                "roundId": str(it["round_id"]),
                "client": it["client"],
            }
            for it in items
        ],
    }
    out = subprocess.run(
        ["node", str(cfg.commitment_helper)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
    )
    return [int(c) for c in json.loads(out.stdout)["commitments"]]


def compute_commitment(cfg: NodeConfig, delta, salt: int, round_id: int, client: str) -> int:
    return compute_commitments(cfg, [{"delta": delta, "salt": salt, "round_id": round_id, "client": client}])[0]

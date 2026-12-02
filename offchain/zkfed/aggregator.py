"""Aggregator node (selected per round by the RoundManager).

Responsibilities in one round:
  1. read the revealed submissions (CID + salt) from the contract,
  2. download each update and re-check it against its on-chain commitment
     (Poseidon, same definition as the circuit),
  3. run a deterministic robust aggregation rule on the verified updates,
  4. store the new global model and call postAggregate with a bond.

Determinism matters because challengers re-run exactly the same computation
and compare model hashes. Everything below therefore works on the quantized
integer updates (exact distances, integer mean with a fixed rounding rule),
ordered by submission index, with no randomness.
"""

from __future__ import annotations

import numpy as np
from web3 import Web3

from .commitment import compute_commitments
from .config import NodeConfig
from .ipfs import make_store

# ----------------------------------------------------------------------
# Robust aggregation rules (pure functions, shared with the challenger)
# ----------------------------------------------------------------------


def multi_krum(updates: np.ndarray, num_byzantine: int, num_selected: int | None = None) -> tuple[np.ndarray, list[int]]:
    """Multi-Krum (Blanchard et al., 2017).

    Each update is scored by the sum of squared distances to its n - f - 2
    nearest neighbours; the `num_selected` lowest-scoring updates are averaged.

    Args:
        updates: array of shape (n, d), rows ordered by submission index.
        num_byzantine: assumed number of malicious clients f.
        num_selected: m, number of updates to keep (default n - f).

    Returns:
        (mean of the selected updates, selected row indices in ascending order)
    """
    n = updates.shape[0]
    f = num_byzantine
    m = num_selected if num_selected is not None else n - f
    k = n - f - 2
    if k < 1 or m < 1:
        raise ValueError("Multi-Krum needs n > f + 2")

    dists = np.sum((updates[:, None, :] - updates[None, :, :]) ** 2, axis=-1)
    scores = np.array([np.sort(np.delete(dists[i], i))[:k].sum() for i in range(n)])
    selected = sorted(np.argsort(scores, kind="stable")[:m].tolist())
    return updates[selected].mean(axis=0), selected


def trimmed_mean(updates: np.ndarray, trim_ratio: float = 0.1) -> np.ndarray:
    """Coordinate-wise trimmed mean (Yin et al., 2018)."""
    n = updates.shape[0]
    t = int(np.floor(trim_ratio * n))
    s = np.sort(updates, axis=0)
    return s[t : n - t].mean(axis=0)


def integer_mean(q_updates: np.ndarray) -> np.ndarray:
    """Exact, platform-independent mean of integer updates (round half up)."""
    q = np.asarray(q_updates, dtype=np.int64)
    m = q.shape[0]
    return (2 * q.sum(axis=0) + m) // (2 * m)


def robust_aggregate(q_updates: np.ndarray, rule: str = "multikrum", num_byzantine: int = 1) -> tuple[np.ndarray, list[int]]:
    """Deterministic aggregation of quantized updates.

    Returns (integer aggregate, accepted row indices).
    """
    q = np.asarray(q_updates, dtype=np.int64)
    n = q.shape[0]
    if rule == "mean" or n <= num_byzantine + 2:
        selected = list(range(n))  # too few updates for Multi-Krum; keep all
    elif rule == "multikrum":
        _, selected = multi_krum(q, num_byzantine)
    else:
        raise ValueError(f"unknown rule {rule!r}")
    return integer_mean(q[selected]), selected


def to_bitmap(indices: list[int]) -> int:
    """Encodes accepted submission indices as the uint256 bitmap used on-chain."""
    bitmap = 0
    for i in indices:
        bitmap |= 1 << i
    return bitmap


def params_to_bytes(params: np.ndarray) -> bytes:
    return np.asarray(params, dtype="<f8").tobytes()


def params_from_bytes(data: bytes) -> np.ndarray:
    return np.frombuffer(data, dtype="<f8").copy()


def update_to_bytes(q: np.ndarray) -> bytes:
    return np.asarray(q, dtype="<i2").tobytes()


def update_from_bytes(data: bytes) -> np.ndarray:
    return np.frombuffer(data, dtype="<i2").astype(np.int64)


# ----------------------------------------------------------------------
# Node logic
# ----------------------------------------------------------------------


class Aggregator:
    """Aggregates one round. `chain` is a FedChain bound to the aggregator's account."""

    def __init__(self, cfg: NodeConfig, chain, store=None, num_byzantine: int = 1, rule: str = "multikrum"):
        self.cfg = cfg
        self.chain = chain
        self.store = store or make_store(cfg)
        self.num_byzantine = num_byzantine
        self.rule = rule
        self.rejected: list[str] = []  # clients whose revealed file did not match the commitment

    def fetch_verified_updates(self, round_id: int) -> list[tuple[int, str, np.ndarray]]:
        """(submission index, client, quantized update) for every revealed update
        whose file matches its on-chain commitment, ordered by index."""
        records = []
        for client in self.chain.submitters(round_id):
            sub = self.chain.submission(round_id, client)
            if not sub["revealed"]:
                continue
            try:
                q = update_from_bytes(self.store.cat(sub["updateCID"]))
            except (OSError, ValueError):
                self.rejected.append(client)
                continue
            records.append((sub["index"], client, q, sub))
        if not records:
            return []

        expected = compute_commitments(
            self.cfg,
            [{"delta": q, "salt": s["salt"], "round_id": round_id, "client": c} for _, c, q, s in records],
        )
        verified = []
        for (index, client, q, sub), want in zip(records, expected):
            if want == sub["commitment"]:
                verified.append((index, client, q))
            else:
                self.rejected.append(client)  # revealed file differs from what was proven
        return sorted(verified, key=lambda t: t[0])

    def compute_aggregate(self, round_id: int) -> tuple[bytes, bytes, list[int]]:
        """Returns (new model file, keccak256 hash, accepted submission indices)."""
        _, prev_cid, _ = self.chain.latest_model()
        global_params = params_from_bytes(self.store.cat(prev_cid))
        records = self.fetch_verified_updates(round_id)
        if not records:
            raise RuntimeError("no verified updates to aggregate")
        q = np.stack([r[2] for r in records])
        agg, rows = robust_aggregate(q, self.rule, self.num_byzantine)
        new_params = global_params + agg[: global_params.size].astype(np.float64) / self.cfg.quant_scale
        model_bytes = params_to_bytes(new_params)
        return model_bytes, Web3.keccak(model_bytes), [records[i][0] for i in rows]

    def run_round(self, round_id: int):
        """Aggregates `round_id` and posts the result on-chain; returns the receipt."""
        model_bytes, model_hash, accepted = self.compute_aggregate(round_id)
        cid = self.store.add_bytes(model_bytes, name=f"global-r{round_id}.bin")
        bond = self.chain.config()["aggregatorBond"]
        return self.chain.post_aggregate(round_id, model_hash, cid, to_bitmap(accepted), bond)

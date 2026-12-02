"""Groth16 proof generation for the norm-bound circuit.

The circuit outputs the Poseidon commitment, so snarkjs returns the
commitment as public signal [0] together with the proof; clients do not need
their own Poseidon implementation. Proving runs in one Node process per batch
(offchain/js/prove.js).
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass

import numpy as np

from .config import REPO_ROOT, NodeConfig
from .quantize import field_encode, pad_to_dim


class ProofError(RuntimeError):
    """Raised when a witness violates the circuit (e.g. norm above the bound)."""


@dataclass
class ProofResult:
    commitment: int
    proof: dict  # {"a": [..2], "b": [[..2],[..2]], "c": [..2]} in contract calldata order
    ms: int  # proving time in milliseconds


def build_circuit_input(q_update: np.ndarray, salt: int, round_id: int, client: str, norm_bound_sq: int, dim: int) -> dict:
    """Creates the JSON input expected by circuits/norm_bound.circom."""
    return {
        "normBoundSq": str(norm_bound_sq),
        "roundId": str(round_id),
        "client": str(int(client, 16)),
        "delta": field_encode(pad_to_dim(q_update, dim)),
        "salt": str(salt),
    }


def prove_batch(cfg: NodeConfig, inputs: list[dict]) -> list[ProofResult | ProofError]:
    """Proves several circuit inputs; failed witnesses come back as ProofError objects."""
    req = {"wasm": str(cfg.circuit_wasm), "zkey": str(cfg.circuit_zkey), "inputs": inputs}
    out = subprocess.run(
        ["node", str(REPO_ROOT / "offchain" / "js" / "prove.js")],
        input=json.dumps(req), capture_output=True, text=True, check=True,
    )
    results = []
    for r in json.loads(out.stdout)["results"]:
        if r["ok"]:
            p = r["proof"]
            proof = {"a": [int(x) for x in p["a"]], "b": [[int(x) for x in row] for row in p["b"]], "c": [int(x) for x in p["c"]]}
            results.append(ProofResult(int(r["commitment"]), proof, r["ms"]))
        else:
            results.append(ProofError(r["error"]))
    return results


def prove(cfg: NodeConfig, circuit_input: dict) -> ProofResult:
    """Proves one input; raises ProofError if the witness is invalid."""
    res = prove_batch(cfg, [circuit_input])[0]
    if isinstance(res, ProofError):
        raise res
    return res

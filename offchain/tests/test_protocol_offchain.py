"""Off-chain protocol pieces: commitments, storage, training and attacks."""

import shutil

import numpy as np
import pytest

from offchain.zkfed.attacks import make_update
from offchain.zkfed.commitment import compute_commitment, compute_commitments
from offchain.zkfed.config import REPO_ROOT, NodeConfig
from offchain.zkfed.ipfs import LocalStore
from offchain.zkfed.training import DigitsTask, dirichlet_split

needs_node = pytest.mark.skipif(
    shutil.which("node") is None or not (REPO_ROOT / "node_modules" / "circomlibjs").exists(),
    reason="needs Node.js and `npm install`",
)


@needs_node
def test_commitment_matches_the_circuit_output():
    # Reference value: output signal of circuits/norm_bound.circom (NormBound(16, 15))
    # computed with circom + snarkjs for this exact witness.
    cfg = NodeConfig(circuit_dim=16)
    c = compute_commitment(cfg, [3, -5, 100, -32768, 32767], 12345, 1, "0x70997970C51812dc3A010C7d01b50e0d17dc79C8")
    assert c == 6236673923980756318542277045212009019694120562892422643334525598789973604588


@needs_node
def test_commitment_binds_salt_round_and_client():
    cfg = NodeConfig(circuit_dim=16)
    base = {"delta": [1, 2, 3], "salt": 9, "round_id": 1, "client": "0x" + "11" * 20}
    variants = [base, {**base, "salt": 10}, {**base, "round_id": 2}, {**base, "client": "0x" + "22" * 20},
                {**base, "delta": [1, 2, 4]}]
    values = compute_commitments(cfg, variants)
    assert len(set(values)) == len(values)


def test_local_store_is_content_addressed(tmp_path):
    store = LocalStore(tmp_path)
    cid = store.add_bytes(b"model bytes")
    assert cid.startswith("local://") and store.cat(cid) == b"model bytes"
    (tmp_path / cid.removeprefix("local://")).write_bytes(b"tampered")
    with pytest.raises(ValueError):
        store.cat(cid)


def test_dirichlet_split_covers_every_sample_once():
    labels = np.repeat(np.arange(10), 20)
    parts = dirichlet_split(labels, 5, 0.5, np.random.default_rng(0))
    joined = np.sort(np.concatenate(parts))
    assert np.array_equal(joined, np.arange(len(labels)))


def test_digits_training_improves_accuracy_and_fits_the_circuit():
    task = DigitsTask(num_clients=5, seed=0)
    assert task.dim <= NodeConfig().circuit_dim
    params, rng = task.init_params(), np.random.default_rng(0)
    for _ in range(3):
        params = params + np.mean([task.local_train(params, c, rng) for c in task.clients], axis=0)
    assert task.evaluate(params) > 0.7


def test_attack_behaviours():
    task = DigitsTask(num_clients=5, seed=0)
    params, rng, data = task.init_params(), np.random.default_rng(0), task.clients[1]
    honest = make_update(task, params, data, "honest", rng)
    boosted = make_update(task, params, data, "boosted_backdoor", rng)
    adaptive = make_update(task, params, data, "adaptive_backdoor", rng, norm_cap=3.5)
    assert np.linalg.norm(boosted) > 5 * np.linalg.norm(honest)
    assert np.linalg.norm(adaptive) <= 3.5
    with pytest.raises(ValueError):
        make_update(task, params, data, "unknown", rng)

"""Deterministic aggregation rules (no chain or storage needed).

Run from the repository root:  python -m pytest offchain/tests
"""

import numpy as np
import pytest

from offchain.zkfed.aggregator import (
    integer_mean, multi_krum, params_from_bytes, params_to_bytes, robust_aggregate, to_bitmap,
    trimmed_mean, update_from_bytes, update_to_bytes,
)


def test_multi_krum_drops_scaled_update():
    rng = np.random.default_rng(0)
    honest = rng.normal(0, 1, size=(5, 32))
    attacker = honest.mean(axis=0, keepdims=True) * 50  # model-replacement style scaling
    _, selected = multi_krum(np.vstack([honest, attacker]), num_byzantine=1)
    assert 5 not in selected
    assert selected == sorted(selected)


def test_multi_krum_needs_enough_updates():
    with pytest.raises(ValueError):
        multi_krum(np.zeros((3, 4)), num_byzantine=1)


def test_trimmed_mean_ignores_extremes():
    updates = np.array([[1.0], [1.1], [0.9], [100.0], [-100.0]])
    assert abs(trimmed_mean(updates, 0.2)[0] - 1.0) < 1e-9


def test_integer_mean_is_exact_and_rounds_half_up():
    q = np.array([[1, -1, 3], [2, -2, 4]])
    assert integer_mean(q).tolist() == [2, -1, 4]  # 1.5 -> 2, -1.5 -> -1, 3.5 -> 4


def test_robust_aggregate_is_deterministic_and_filters_outliers():
    rng = np.random.default_rng(1)
    q = rng.integers(-200, 200, size=(6, 64))
    q[2] *= 40  # outlier
    agg1, sel1 = robust_aggregate(q, "multikrum", num_byzantine=1)
    agg2, sel2 = robust_aggregate(q.copy(), "multikrum", num_byzantine=1)
    assert sel1 == sel2 and 2 not in sel1
    assert np.array_equal(agg1, agg2)
    # Too few updates for Multi-Krum: everything is kept.
    _, sel = robust_aggregate(q[:3], "multikrum", num_byzantine=1)
    assert sel == [0, 1, 2]


def test_bitmap_and_file_formats_round_trip():
    assert to_bitmap([0, 2, 3]) == 0b1101
    p = np.array([0.5, -1.25, 3.0])
    assert np.array_equal(params_from_bytes(params_to_bytes(p)), p)
    q = np.array([-32768, 0, 32767])
    assert update_from_bytes(update_to_bytes(q)).tolist() == q.tolist()

"""Fixed-point encoding shared with the circuit."""

import numpy as np
import pytest

from offchain.zkfed.prover import build_circuit_input
from offchain.zkfed.quantize import BN254_P, INT16_MAX, field_encode, pad_to_dim, quantize, squared_norm


def test_quantize_scales_rounds_and_clips():
    q = quantize(np.array([0.5, -0.25, 100.0]), scale=2**12)
    assert q.tolist() == [2048, -1024, INT16_MAX]
    assert squared_norm(q) == 2048**2 + 1024**2 + INT16_MAX**2


def test_negative_values_map_to_field():
    assert field_encode(np.array([-1, 3])) == [str(BN254_P - 1), "3"]


def test_padding_and_circuit_input():
    assert pad_to_dim(np.array([1, 2]), 4).tolist() == [1, 2, 0, 0]
    with pytest.raises(ValueError):
        pad_to_dim(np.arange(5), 4)
    inp = build_circuit_input(np.array([-1, 2]), 7, 3, "0x" + "ab" * 20, 100, 4)
    assert inp["delta"] == [str(BN254_P - 1), "2", "0", "0"]
    assert inp["roundId"] == "3" and inp["salt"] == "7" and inp["client"] == str(int("ab" * 20, 16))

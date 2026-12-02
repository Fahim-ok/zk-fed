"""Client behaviours used in the attack experiments and the end-to-end run.

* honest            - normal local training.
* label_flip        - trains on flipped labels (untargeted poisoning).
* backdoor          - adds triggered, relabelled copies of its data (targeted poisoning).
* boosted_backdoor  - model replacement (Bagdasaryan et al., 2020): the backdoor
                      update is multiplied by `boost` so it survives averaging.
                      Its norm is far above the bound, so the client cannot
                      produce a valid proof.
* adaptive_backdoor - an attacker that knows the bound: boosts its backdoor
                      update but scales it down to just under the bound, so it
                      CAN be proven. Robust aggregation must catch it.
"""

from __future__ import annotations

import numpy as np

BEHAVIORS = ["honest", "label_flip", "backdoor", "boosted_backdoor", "adaptive_backdoor"]


def make_update(task, params: np.ndarray, data, behavior: str, rng: np.random.Generator,
                boost: float = 10.0, norm_cap: float | None = None) -> np.ndarray:
    """Returns the float update a client with `behavior` would submit."""
    if behavior == "honest":
        return task.local_train(params, data, rng)
    if behavior == "label_flip":
        return task.local_train(params, task.label_flip(data), rng)
    backdoor = task.local_train(params, task.backdoor(data, rng), rng)
    if behavior == "backdoor":
        return backdoor
    boosted = boost * backdoor
    if behavior == "boosted_backdoor":
        return boosted
    if behavior == "adaptive_backdoor":
        if norm_cap is None:
            raise ValueError("adaptive_backdoor needs norm_cap")
        norm = np.linalg.norm(boosted)
        return boosted if norm <= norm_cap else boosted * (0.98 * norm_cap / norm)
    raise ValueError(f"unknown behaviour {behavior!r}")

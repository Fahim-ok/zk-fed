"""Shared configuration for client, aggregator and challenger nodes."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class NodeConfig:
    """Settings for one off-chain node.

    Values default to environment variables so the same code runs against a
    local Hardhat node, Sepolia, or a private Besu network.
    """

    network: str = os.getenv("FED_NETWORK", "localhost")
    rpc_url: str = os.getenv("FED_RPC_URL", "http://127.0.0.1:8545")
    private_key: str = os.getenv("FED_PRIVATE_KEY", "")
    ipfs_api_url: str = os.getenv("IPFS_API_URL", "http://127.0.0.1:5001")
    # Used when no IPFS daemon is reachable (content-addressed local folder).
    local_store_dir: Path = REPO_ROOT / "offchain" / "store"

    # Paths produced by `npx hardhat compile`, `scripts/deploy.js` and the circuit build.
    artifacts_dir: Path = REPO_ROOT / "artifacts" / "contracts"
    deployments_dir: Path = REPO_ROOT / "deployments"
    circuit_wasm: Path = REPO_ROOT / "circuits" / "build" / "norm_bound_js" / "norm_bound.wasm"
    circuit_zkey: Path = REPO_ROOT / "circuits" / "build" / "norm_bound.zkey"
    commitment_helper: Path = REPO_ROOT / "offchain" / "js" / "commitment.js"

    # Fixed-point encoding; must match the circuit (16-bit signed coordinates).
    quant_scale: float = 2**10
    circuit_dim: int = int(os.getenv("FED_CIRCUIT_DIM", "1024"))  # D in circuits/norm_bound.circom
    circuit_pack: int = 15  # coordinates packed per field element before hashing

    # Model / training. "digits" runs anywhere in seconds; "sst2-lora" needs
    # PyTorch, transformers, peft and access to the Hugging Face Hub.
    task: str = os.getenv("FED_TASK", "digits")
    base_model: str = "distilbert-base-uncased"
    lora_rank: int = 4
    lora_target_modules: list[str] = field(default_factory=lambda: ["q_lin", "v_lin"])
    local_epochs: int = 2

    @property
    def deployment_file(self) -> Path:
        return self.deployments_dir / f"{self.network}.json"

"""Storage for update and model files.

Members run a private IPFS cluster; only content identifiers (CIDs) are
written on-chain. For local development and tests, `LocalStore` provides the
same content-addressed interface on a plain folder, so the protocol can run
without an IPFS daemon. `make_store` picks IPFS when a daemon answers and
falls back to the local store otherwise.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import requests


class IPFSClient:
    """Minimal client for the IPFS (Kubo) HTTP API."""

    def __init__(self, api_url: str = "http://127.0.0.1:5001"):
        self.api = api_url.rstrip("/") + "/api/v0"

    def available(self) -> bool:
        try:
            return requests.post(f"{self.api}/version", timeout=2).ok
        except requests.RequestException:
            return False

    def add_bytes(self, data: bytes, name: str = "blob") -> str:
        """Uploads and pins bytes; returns an ipfs:// URI."""
        resp = requests.post(f"{self.api}/add", params={"pin": "true"}, files={"file": (name, data)}, timeout=60)
        resp.raise_for_status()
        return "ipfs://" + resp.json()["Hash"]

    def cat(self, cid: str) -> bytes:
        resp = requests.post(f"{self.api}/cat", params={"arg": cid.removeprefix("ipfs://")}, timeout=60)
        resp.raise_for_status()
        return resp.content


class LocalStore:
    """Content-addressed folder store with `local://<sha256>` identifiers."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def add_bytes(self, data: bytes, name: str = "blob") -> str:
        digest = hashlib.sha256(data).hexdigest()
        (self.root / digest).write_bytes(data)
        return f"local://{digest}"

    def cat(self, cid: str) -> bytes:
        digest = cid.removeprefix("local://")
        data = (self.root / digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"content of {cid} does not match its identifier")
        return data


def make_store(cfg) -> IPFSClient | LocalStore:
    """Returns an IPFS client if a daemon is reachable, otherwise a local store."""
    ipfs = IPFSClient(cfg.ipfs_api_url)
    return ipfs if ipfs.available() else LocalStore(cfg.local_store_dir)

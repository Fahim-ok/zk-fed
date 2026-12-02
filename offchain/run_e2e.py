"""End-to-end ZK-FedChain run on a local chain with real Groth16 proofs.

Every stakeholder is a separate account and every step is a real transaction:

  admin        deploys the contracts, admits members
  members      stake ETH; in each round one is the aggregator, the rest are clients
  clients      train locally (digits task), quantize, prove with snarkjs, submit, reveal
  aggregator   verifies each revealed file against its Poseidon commitment,
               runs Multi-Krum, stores the new model, posts it with a bond
  challengers  (optional cheating round) re-run the aggregation, dispute, vote
  anyone       advances phases and finalizes rounds

Two members are malicious by default: one sends a boosted backdoor (too large
to prove, so it submits a fake proof and is slashed) and one sends an
adaptive backdoor that stays under the bound (filtered by Multi-Krum).

Prerequisites:
  npx hardhat node                      # terminal 1
  npm run circuit:build                 # once; builds the real verifier
  python -m offchain.run_e2e            # terminal 2 (or: npm run e2e)

Options: --rounds N, --members N, --cheat-round K (aggregator posts a wrong model
in round K to exercise the dispute path), --mock (use MockVerifier, no circuit).
Results are written to docs/results/e2e_results.{md,json}.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import time
from collections import defaultdict

import numpy as np
from eth_account import Account
from web3 import Web3

from offchain.zkfed.aggregator import Aggregator, params_from_bytes, params_to_bytes
from offchain.zkfed.challenger import Challenger
from offchain.zkfed.chain import FedChain
from offchain.zkfed.client import FLClient
from offchain.zkfed.commitment import compute_commitment
from offchain.zkfed.config import REPO_ROOT, NodeConfig
from offchain.zkfed.ipfs import make_store
from offchain.zkfed.prover import ProofResult, prove_batch
from offchain.zkfed.training import DigitsTask

HARDHAT_MNEMONIC = "test test test test test test test test test test test junk"
BOUND_NORM = 3.5  # L2 bound on a float update; enforced on-chain on the quantized update
OUT = REPO_ROOT / "docs" / "results"


def hardhat_key(i: int) -> str:
    Account.enable_unaudited_hdwallet_features()
    return Account.from_mnemonic(HARDHAT_MNEMONIC, account_path=f"m/44'/60'/0'/0/{i}").key.hex()


def deploy(cfg: NodeConfig, genesis_hash: bytes, genesis_cid: str, bound_sq: int, real_verifier: bool) -> None:
    env = dict(os.environ, NORM_BOUND_SQ=str(bound_sq), GENESIS_MODEL_HASH="0x" + genesis_hash.hex(),
               GENESIS_MODEL_CID=genesis_cid, USE_REAL_VERIFIER="true" if real_verifier else "false")
    config_flag = ["--config", "hardhat.offline.config.js"] if (REPO_ROOT / "hardhat.offline.config.js").exists() else []
    subprocess.run(["npx", "hardhat", *config_flag, "run", "scripts/deploy.js", "--network", cfg.network],
                   cwd=REPO_ROOT, env=env, check=True, capture_output=True, text=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rounds", type=int, default=8)
    p.add_argument("--members", type=int, default=7)
    p.add_argument("--cheat-round", type=int, default=3, help="round in which the aggregator cheats (0 = never)")
    p.add_argument("--mock", action="store_true", help="use MockVerifier instead of the real circuit")
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args()

    cfg = NodeConfig()
    real = not args.mock
    if real and not cfg.circuit_zkey.exists():
        raise SystemExit("circuit not built: run `npm run circuit:build` first (or pass --mock)")
    store = make_store(cfg)
    w3 = Web3(Web3.HTTPProvider(cfg.rpc_url))
    if not w3.is_connected():
        raise SystemExit(f"no chain at {cfg.rpc_url}: start one with `npx hardhat node`")

    # ---- deployment and membership -----------------------------------
    task = DigitsTask(args.members, seed=args.seed)
    genesis = params_to_bytes(task.init_params())
    genesis_cid = store.add_bytes(genesis, "genesis.bin")
    bound_sq = int((BOUND_NORM * cfg.quant_scale) ** 2)
    deploy(cfg, bytes(Web3.keccak(genesis)), genesis_cid, bound_sq, real)

    admin = FedChain(cfg, hardhat_key(0), w3)
    names = ["Hospital-A", "Hospital-B", "Bank-C", "Insurer-D", "Clinic-E", "Lab-F", "Pharma-G", "Uni-H", "Telco-I"]
    behaviors = ["honest"] * args.members
    behaviors[1] = "boosted_backdoor"
    behaviors[2] = "adaptive_backdoor"
    members = []
    for i in range(args.members):
        chain = FedChain(cfg, hardhat_key(i + 1), w3)
        admin.add_member(chain.address)
        chain.deposit_stake(Web3.to_wei(0.05, "ether"))
        members.append({"name": names[i], "chain": chain, "behavior": behaviors[i],
                        "client": FLClient(cfg, task, task.clients[i], chain, store, behaviors[i], seed=args.seed + i, name=names[i])})
    by_addr = {m["chain"].address: m for m in members}
    print(f"Deployed with {'real Groth16' if real else 'mock'} verifier; {args.members} members; "
          f"norm bound {BOUND_NORM} (B^2 = {bound_sq}); storage: {type(store).__name__}")

    history, proof_ms = [], []
    for rnd in range(1, args.rounds + 1):
        t0 = time.time()
        admin.start_round()
        rid = admin.current_round()
        agg_member = by_addr[admin.get_round(rid)["aggregator"]]
        # Members slashed below the minimum stake can no longer take part.
        excluded = [m["name"] for m in members if m is not agg_member and not admin.is_eligible(m["chain"].address)]
        clients = [m for m in members if m is not agg_member and m["name"] not in excluded]

        # Commit: train, quantize, prove (one batch), submit.
        prepared = [m["client"].prepare(rid) for m in clients]
        proofs = prove_batch(cfg, [inp for inp, _, _ in prepared]) if real else None
        slashed = []
        for k, (m, (inp, q, salt)) in enumerate(zip(clients, prepared)):
            if real:
                res = proofs[k]
            else:  # mock verifier: emulate the circuit (bound check + the same Poseidon commitment)
                ok = int(np.dot(q, q)) <= bound_sq
                commitment = compute_commitment(cfg, q, salt, rid, m["chain"].address)
                res = ProofResult(commitment, {"a": [0, 0], "b": [[0, 0], [0, 0]], "c": [0, 0]}, 0) if ok else None
            if isinstance(res, ProofResult):
                if real:
                    proof_ms.append(res.ms)
                m["client"].submit(rid, q, salt, res)
            else:
                # No valid proof exists for this update: the client sends a fake one and is slashed.
                slashed.append(m["name"])
                if not real:
                    admin.set_mock_result(False)
                m["client"].submit(rid, q, salt, res)
                if not real:
                    admin.set_mock_result(True)

        r = admin.get_round(rid)
        admin.wait_until(r["commitDeadline"])
        admin.advance_phase(rid)
        for m in clients:
            m["client"].reveal(rid)
        admin.wait_until(r["revealDeadline"])
        admin.advance_phase(rid)

        # Aggregate (honestly, or with a wrong model in the cheat round).
        aggregator = Aggregator(cfg, agg_member["chain"], store, num_byzantine=2)
        disputed, cheater = False, None
        if rnd == args.cheat_round:
            cheater = agg_member["name"]
            model_bytes, _, accepted = aggregator.compute_aggregate(rid)
            bad = params_to_bytes(params_from_bytes(model_bytes) * 0.0)  # throws the round's progress away
            cid = store.add_bytes(bad, "bad.bin")
            bitmap = sum(1 << i for i in accepted)
            agg_member["chain"].post_aggregate(rid, Web3.keccak(bad), cid, bitmap, admin.config()["aggregatorBond"])
            # Any other member re-runs the aggregation and challenges; the rest vote.
            challenger = Challenger(cfg, clients[0]["chain"], store, num_byzantine=2)
            dispute_id = challenger.challenge_if_wrong(rid, evidence_cid=cid)
            for m in clients[1:]:
                try:
                    Challenger(cfg, m["chain"], store, num_byzantine=2).vote(dispute_id)
                except Exception:  # noqa: BLE001 - an ineligible member cannot vote; the others still can
                    pass
            d = admin.dispute_resolver.functions.getDispute(dispute_id).call()
            admin.wait_until(d[6])
            admin.resolve(dispute_id)
            disputed = True
            agg_member["behavior"] += f" (posted a wrong model as aggregator in round {rid})"
            r = admin.get_round(rid)
            agg_member = by_addr[r["aggregator"]]
            aggregator = Aggregator(cfg, agg_member["chain"], store, num_byzantine=2)
        aggregator.run_round(rid)
        admin.wait_until(admin.get_round(rid)["challengeDeadline"])
        admin.finalize_round(rid)

        # Evaluate the new global model straight from storage.
        _, cid, _ = admin.latest_model()
        params = params_from_bytes(store.cat(cid))
        r = admin.get_round(rid)
        accepted = []
        for addr in admin.submitters(rid):
            if (r["acceptedBitmap"] >> admin.submission(rid, addr)["index"]) & 1:
                accepted.append(by_addr[addr]["name"])
        row = {"round": rid, "aggregator": agg_member["name"], "accuracy": task.evaluate(params),
               "backdoor_success": task.attack_success_rate(params), "accepted": accepted,
               "rejected_by_proof": slashed, "excluded": excluded, "disputed": disputed, "overturned_aggregator": cheater,
               "seconds": round(time.time() - t0, 1)}
        history.append(row)
        print(f"round {rid}: acc={row['accuracy']:.3f} backdoor={row['backdoor_success']:.3f} "
              f"accepted={len(accepted)} proof-rejected={slashed} excluded={excluded} disputed={disputed} ({row['seconds']} s)")

    # ---- summary -------------------------------------------------------
    gas = defaultdict(list)
    for m in [admin] + [x["chain"] for x in members]:
        for label, rc in m.receipts:
            gas[label].append(rc["gasUsed"])
    final = [{"member": m["name"], "behavior": m["behavior"],
              "stake_eth": float(Web3.from_wei(admin.stake_of(m["chain"].address), "ether")),
              "reputation": admin.reputation_of(m["chain"].address),
              "rewards_fcr": float(Web3.from_wei(admin.rewards_of(m["chain"].address), "ether"))} for m in members]
    summary = {
        "verifier": "Groth16Verifier (real proofs)" if real else "MockVerifier",
        "rounds": history, "members": final,
        "gas_median": {k: int(statistics.median(v)) for k, v in sorted(gas.items())},
        "proof_ms_mean": round(statistics.mean(proof_ms)) if proof_ms else None,
        "proofs": len(proof_ms),
    }
    write_report(summary, args)


def write_report(s: dict, args) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "e2e_results.json").write_text(json.dumps(s, indent=2))
    lines = [f"End-to-end run: {len(s['rounds'])} rounds, {args.members} members, verifier: {s['verifier']}.", ""]
    if s["proof_ms_mean"]:
        lines += [f"Proof generation (snarkjs, 1,024-value update): {s['proof_ms_mean']} ms on average over {s['proofs']} proofs.", ""]
    lines += ["| Round | Aggregator | Accepted | Rejected by proof (slashed) | Excluded (stake below minimum) | Dispute "
              "| Test accuracy | Backdoor success |",
              "|---|---|---|---|---|---|---|---|"]
    for r in s["rounds"]:
        dispute = f"{r['overturned_aggregator']} overturned, backup aggregated" if r["disputed"] else "-"
        lines.append(f"| {r['round']} | {r['aggregator']} | {len(r['accepted'])} | {', '.join(r['rejected_by_proof']) or '-'} "
                     f"| {', '.join(r['excluded']) or '-'} | {dispute} | {100*r['accuracy']:.1f}% | {100*r['backdoor_success']:.1f}% |")
    lines += ["", "| Member | Behaviour | Stake (ETH) | Reputation | Rewards (FCR) |", "|---|---|---|---|---|"]
    for m in s["members"]:
        lines.append(f"| {m['member']} | {m['behavior']} | {m['stake_eth']:.3f} | {m['reputation']} | {m['rewards_fcr']:.0f} |")
    lines += ["", "| Function | Median gas |", "|---|---|"]
    lines += [f"| `{k}` | {v:,} |" for k, v in s["gas_median"].items()]
    (OUT / "e2e_results.md").write_text("\n".join(lines) + "\n")
    print("\n" + "\n".join(lines))
    print(f"\nWrote {OUT / 'e2e_results.md'}")


if __name__ == "__main__":
    main()

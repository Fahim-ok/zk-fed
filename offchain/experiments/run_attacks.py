"""Attack experiments: how much does each ZK-FedChain defence layer help?

Simulates federated training on the digits task with 10 clients, 2 of them
malicious, under four defence settings:

  fedavg      - plain averaging, every update accepted (trusted-server baseline)
  zk-bound    - only the norm bound that the ZK proof enforces on-chain; an
                update above the bound cannot be proven and is rejected (and
                its sender would be slashed)
  multikrum   - only robust aggregation, no proof
  zk-fedchain - both layers, as in the deployed protocol

Every update is quantized exactly as on-chain, and aggregation uses the same
deterministic integer code as the aggregator node (offchain/zkfed/aggregator.py).

Usage (from the repository root):
    python -m offchain.experiments.run_attacks              # full run, about a minute
    python -m offchain.experiments.run_attacks --quick      # smoke test

Writes docs/results/attack_results.{csv,md,png}.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import numpy as np

from offchain.zkfed.aggregator import robust_aggregate
from offchain.zkfed.attacks import make_update
from offchain.zkfed.quantize import quantize, squared_norm
from offchain.zkfed.training import DigitsTask

ATTACKS = ["none", "label_flip", "boosted_backdoor", "adaptive_backdoor"]
DEFENSES = ["fedavg", "zk-bound", "multikrum", "zk-fedchain"]
OUT = Path(__file__).resolve().parents[2] / "docs" / "results"


def run(attack: str, defense: str, seed: int, rounds: int, num_clients: int, num_malicious: int,
        scale: float, bound_norm: float) -> dict:
    task = DigitsTask(num_clients, seed=seed)
    rng = np.random.default_rng(1000 + seed)
    # Malicious clients: the largest local data sets (worst case for the defence).
    sizes = np.array([len(c.y) for c in task.clients])
    malicious = set(np.argsort(-sizes)[:num_malicious].tolist()) if attack != "none" else set()
    bound_sq = int((bound_norm * scale) ** 2)
    use_bound = defense in ("zk-bound", "zk-fedchain")
    rule = "multikrum" if defense in ("multikrum", "zk-fedchain") else "mean"

    params = task.init_params()
    rejected_by_proof = 0
    for _ in range(rounds):
        q_updates = []
        for i, data in enumerate(task.clients):
            behavior = attack if i in malicious else "honest"
            u = make_update(task, params, data, behavior, rng, norm_cap=bound_norm)
            q = quantize(u, scale)
            if use_bound and squared_norm(q) > bound_sq:
                rejected_by_proof += 1  # cannot produce a valid proof -> rejected and slashed
                continue
            q_updates.append(q)
        agg, _ = robust_aggregate(np.stack(q_updates), rule, num_byzantine=num_malicious)
        params = params + agg / scale
    return {
        "attack": attack, "defense": defense, "seed": seed,
        "accuracy": task.evaluate(params), "asr": task.attack_success_rate(params),
        "rejected_by_proof": rejected_by_proof,
    }


def summarize(rows: list[dict]) -> list[dict]:
    out = []
    for a in ATTACKS:
        for d in DEFENSES:
            sel = [r for r in rows if r["attack"] == a and r["defense"] == d]
            acc = np.array([r["accuracy"] for r in sel])
            asr = np.array([r["asr"] for r in sel])
            out.append({
                "attack": a, "defense": d,
                "accuracy_mean": acc.mean(), "accuracy_std": acc.std(),
                "asr_mean": asr.mean(), "asr_std": asr.std(),
                "rejected_by_proof": float(np.mean([r["rejected_by_proof"] for r in sel])),
            })
    return out


def write_outputs(summary: list[dict], args) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "attack_results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(summary[0].keys()))
        w.writeheader()
        for r in summary:
            w.writerow({k: (f"{v:.4f}" if isinstance(v, float) else v) for k, v in r.items()})

    lines = [
        f"Digits task, {args.clients} clients ({args.malicious} malicious), {args.rounds} rounds, "
        f"mean of {len(args.seeds)} seeds. Norm bound = {args.bound} (float L2), quantization scale = {int(args.scale)}.",
        "",
        "| Attack | Defense | Test accuracy | Backdoor success | Updates rejected by the proof (per run) |",
        "|---|---|---|---|---|",
    ]
    for r in summary:
        lines.append(
            f"| {r['attack']} | {r['defense']} | {100*r['accuracy_mean']:.1f}% ± {100*r['accuracy_std']:.1f} "
            f"| {100*r['asr_mean']:.1f}% ± {100*r['asr_std']:.1f} | {r['rejected_by_proof']:.0f} |"
        )
    (OUT / "attack_results.md").write_text("\n".join(lines) + "\n")

    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    colors = {"fedavg": "#9AA5B1", "zk-bound": "#5B8DB8", "multikrum": "#E0A458", "zk-fedchain": "#1F4E79"}
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.8))
    x = np.arange(len(ATTACKS))
    width = 0.2
    for k, d in enumerate(DEFENSES):
        acc = [next(r for r in summary if r["attack"] == a and r["defense"] == d)["accuracy_mean"] * 100 for a in ATTACKS]
        asr = [next(r for r in summary if r["attack"] == a and r["defense"] == d)["asr_mean"] * 100 for a in ATTACKS]
        axes[0].bar(x + (k - 1.5) * width, acc, width, label=d, color=colors[d])
        axes[1].bar(x + (k - 1.5) * width, asr, width, label=d, color=colors[d])
    labels = ["no attack", "label flip", "boosted\nbackdoor", "adaptive\nbackdoor"]
    for ax, title in zip(axes, ["Test accuracy (%) - higher is better", "Backdoor success rate (%) - lower is better"]):
        ax.set_xticks(x)
        ax.set_xticklabels(labels)
        ax.set_title(title, fontsize=10)
        ax.set_ylim(0, 100)
        ax.grid(axis="y", alpha=0.3)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].legend(fontsize=8, loc="lower left", ncol=2)
    fig.tight_layout()
    fig.savefig(OUT / "attack_results.png", dpi=160)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rounds", type=int, default=30)
    p.add_argument("--clients", type=int, default=10)
    p.add_argument("--malicious", type=int, default=2)
    p.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    p.add_argument("--scale", type=float, default=2**10)
    p.add_argument("--bound", type=float, default=3.5, help="L2 norm bound on a (float) update")
    p.add_argument("--quick", action="store_true", help="2 rounds, 1 seed")
    args = p.parse_args()
    if args.quick:
        args.rounds, args.seeds = 2, [0]

    rows = []
    for a in ATTACKS:
        for d in DEFENSES:
            for s in args.seeds:
                rows.append(run(a, d, s, args.rounds, args.clients, args.malicious, args.scale, args.bound))
                r = rows[-1]
                print(f"{a:18s} {d:12s} seed={s}  acc={r['accuracy']:.3f}  asr={r['asr']:.3f}  rejected={r['rejected_by_proof']}")
    summary = summarize(rows)
    if not args.quick:
        write_outputs(summary, args)
        print(f"\nWrote {OUT / 'attack_results.md'}")


if __name__ == "__main__":
    main()

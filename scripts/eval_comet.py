#!/usr/bin/env python3
"""Score two eval-mt JSON files with COMET and report paired differences."""

from __future__ import annotations

import argparse
import json
import os
import random
import statistics
from pathlib import Path

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

import comet  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument(
        "--model", default="Unbabel/wmt22-comet-da",
        help="COMET model id or a local checkpoint; the TF tokenizer may still be fetched",
    )
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--gpus", type=int, default=1)
    parser.add_argument("--bootstrap", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=20261221)
    parser.add_argument("--output", default="")
    return parser.parse_args()


def bootstrap_ci(values: list[float], iterations: int, seed: int) -> list[float]:
    rng = random.Random(seed)
    if not values:
        return [0.0, 0.0]
    means = []
    for _ in range(iterations):
        sample = [rng.choice(values) for _ in values]
        means.append(statistics.mean(sample))
    means.sort()
    lo = means[max(0, int(0.025 * iterations) - 1)]
    hi = means[min(iterations - 1, int(0.975 * iterations))]
    return [round(lo, 4), round(hi, 4)]


def main() -> None:
    args = parse_args()
    if os.path.exists(args.model):
        model_path = args.model
    else:
        model_path = comet.download_model(args.model)
    model = comet.load_from_checkpoint(model_path)

    base = json.loads(Path(args.baseline).read_text())
    cand = json.loads(Path(args.candidate).read_text())
    directions: dict[str, dict] = {}
    all_deltas: list[float] = []
    baseline_scores: list[float] = []
    candidate_scores: list[float] = []
    total_wins = total_losses = 0

    for direction, bdir in base["directions"].items():
        cdir = cand["directions"].get(direction)
        if not cdir:
            raise SystemExit(f"direction missing in candidate: {direction}")
        bex = bdir["examples"]
        cex = cdir["examples"]
        if len(bex) != len(cex):
            raise SystemExit(f"different example counts for {direction}")
        items = []
        for b, c in zip(bex, cex):
            if b["source"] != c["source"] or b["reference"] != c["reference"]:
                raise SystemExit(f"misaligned examples for {direction}")
            items.append({"src": b["source"], "ref": b["reference"], "mt": b["hypothesis"]})
            items.append({"src": b["source"], "ref": b["reference"], "mt": c["hypothesis"]})
        scores = model.predict(
            items,
            batch_size=args.batch_size,
            gpus=args.gpus,
            progress_bar=False,
        ).scores
        bs = [float(value) for value in scores[0::2]]
        cs = [float(value) for value in scores[1::2]]
        deltas = [c - b for b, c in zip(bs, cs)]
        wins = sum(1 for value in deltas if value > 0)
        losses = sum(1 for value in deltas if value < 0)
        total_wins += wins
        total_losses += losses
        all_deltas.extend(deltas)
        baseline_scores.extend(bs)
        candidate_scores.extend(cs)
        directions[direction] = {
            "n": len(bs),
            "baseline": round(statistics.mean(bs), 4),
            "candidate": round(statistics.mean(cs), 4),
            "delta": round(statistics.mean(deltas), 4),
            "wins": wins,
            "losses": losses,
        }
        print(
            f"[{direction}] COMET {directions[direction]['baseline']:.4f} -> "
            f"{directions[direction]['candidate']:.4f} "
            f"({directions[direction]['delta']:+.4f})",
            flush=True,
        )

    result = {
        "name": args.name,
        "comet_model": args.model,
        "baseline": args.baseline,
        "candidate": args.candidate,
        "directions": directions,
        "macro": {
            "baseline": round(
                statistics.mean(v["baseline"] for v in directions.values()), 4
            ),
            "candidate": round(
                statistics.mean(v["candidate"] for v in directions.values()), 4
            ),
            "delta": round(
                statistics.mean(v["delta"] for v in directions.values()), 4
            ),
        },
        "sentence_paired": {
            "n": len(all_deltas),
            "mean_delta": round(statistics.mean(all_deltas), 4),
            "ci95": bootstrap_ci(all_deltas, args.bootstrap, args.seed),
            "wins": total_wins,
            "losses": total_losses,
            "ties": len(all_deltas) - total_wins - total_losses,
        },
    }
    output = Path(args.output) if args.output else ROOT / "docs" / "benchmarks" / f"eval-comet-{args.name}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    print(f"wrote {output}", flush=True)


if __name__ == "__main__":
    main()

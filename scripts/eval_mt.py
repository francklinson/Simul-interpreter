#!/usr/bin/env python3
"""Evaluate Hy-MT2 translation on FLORES-200 test pairs."""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import time
from pathlib import Path
from typing import Any

import httpx
import pyarrow.parquet as pq
import sacrebleu

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "eval" / "flores200"
LANG_NAMES = {"en": "English", "zh": "Chinese", "ja": "Japanese", "fr": "French"}


def load_flores() -> list[dict[str, str]]:
    files = {
        "en-zh": ("en", "zh"),
        "en-ja": ("en", "ja"),
        "en-fr": ("en", "fr"),
    }
    rows_by_pair: dict[str, list[dict[str, str]]] = {}
    for pair, (left, right) in files.items():
        path = DATA / pair / "test.parquet"
        if not path.exists():
            raise FileNotFoundError(path)
        table = pq.read_table(path, columns=[pair])
        rows_by_pair[pair] = [row[pair] for row in table.to_pylist()]
    base = rows_by_pair["en-zh"]
    for pair in ("en-ja", "en-fr"):
        other = rows_by_pair[pair]
        if len(other) != len(base):
            raise RuntimeError(f"{pair} row count differs from en-zh")
        if any(a.get("en") != b.get("en") for a, b in zip(base, other)):
            raise RuntimeError(f"{pair} English alignment differs from en-zh")
    rows = []
    for i in range(len(base)):
        rows.append(
            {
                "en": base[i]["en"],
                "zh": base[i]["zh"],
                "ja": rows_by_pair["en-ja"][i]["ja"],
                "fr": rows_by_pair["en-fr"][i]["fr"],
            }
        )
    return rows


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)]


def tokenizer_for(target: str) -> str:
    if target == "zh":
        return "zh"
    if target == "ja":
        return "ja-mecab"
    return "13a"


def bleu_score(hyps: list[str], refs: list[str], target: str) -> float | None:
    tokenizers = [tokenizer_for(target)]
    if target == "ja":
        tokenizers.append("char")
    for tokenizer in tokenizers:
        try:
            metric = sacrebleu.BLEU(tokenize=tokenizer)
            return round(metric.corpus_score(hyps, [refs]).score, 3)
        except Exception:
            continue
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8002")
    parser.add_argument("--name", default="current-hy-mt2")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20261221)
    parser.add_argument(
        "--directions",
        nargs="+",
        default=[
            "en>zh",
            "zh>en",
            "en>ja",
            "ja>en",
            "en>fr",
            "fr>en",
            "zh>fr",
            "fr>zh",
            "zh>ja",
            "ja>zh",
            "fr>ja",
            "ja>fr",
        ],
    )
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    rows = load_flores()
    indices = sorted(random.Random(args.seed).sample(range(len(rows)), min(args.limit, len(rows))))

    results: dict[str, Any] = {
        "dataset": "haoranxu/FLORES-200 test (FLORES-200 CC-BY-SA-4.0)",
        "url": args.url,
        "name": args.name,
        "limit_per_direction": len(indices),
        "seed": args.seed,
        "directions": {},
    }
    client = httpx.Client(base_url=args.url, timeout=120.0)
    warmup_done = False
    for direction in args.directions:
        src, dst = direction.split(">")
        latencies: list[float] = []
        refs: list[str] = []
        hyps: list[str] = []
        errors = 0
        for idx in indices:
            source = rows[idx][src].replace("\xa0", " ").strip()
            target = rows[idx][dst].replace("\xa0", " ").strip()
            if not source or not target:
                continue
            if not warmup_done:
                # Warm the service, but do not count this request.
                try:
                    client.post(
                        "/translate",
                        json={"text": source, "source_lang": src, "target_lang": dst},
                    ).raise_for_status()
                except Exception:
                    pass
                warmup_done = True
            t0 = time.perf_counter()
            try:
                response = client.post(
                    "/translate",
                    json={"text": source, "source_lang": src, "target_lang": dst},
                )
                response.raise_for_status()
                hypothesis = str(response.json()["text"]).strip()
            except Exception:
                errors += 1
                hypothesis = ""
            latencies.append((time.perf_counter() - t0) * 1000.0)
            refs.append(target)
            hyps.append(hypothesis)
        chrf = round(sacrebleu.corpus_chrf(hyps, [refs]).score, 2) if refs else None
        bleu = bleu_score(hyps, refs, dst) if refs else None
        results["directions"][direction] = {
            "source": src,
            "target": dst,
            "count": len(refs),
            "errors": errors,
            "chrf": chrf,
            "bleu": bleu,
            "latency_ms": {
                "p50": round(percentile(latencies, 50) or 0, 1),
                "p90": round(percentile(latencies, 90) or 0, 1),
            },
            "examples": [
                {
                    "source": rows[idx][src].replace("\xa0", " ").strip(),
                    "reference": rows[idx][dst].replace("\xa0", " ").strip(),
                    "hypothesis": hyp,
                }
                for idx, hyp in zip(indices, hyps)
            ],
        }
        print(
            f"[{direction}] chrF={chrf} bleu={bleu} "
            f"p50={results['directions'][direction]['latency_ms']['p50']}ms "
            f"n={len(refs)} errors={errors}",
            flush=True,
        )

    scores = [v["chrf"] for v in results["directions"].values() if v["chrf"] is not None]
    if scores:
        results["macro_chrf"] = round(statistics.mean(scores), 2)
    output = Path(args.output) if args.output else ROOT / "docs" / "benchmarks" / f"eval-mt-{args.name}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, ensure_ascii=False, indent=2))
    print(f"wrote {output}", flush=True)


if __name__ == "__main__":
    main()

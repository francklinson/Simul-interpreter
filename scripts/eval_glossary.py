#!/usr/bin/env python3
"""Evaluate the gateway glossary feature on IFMTBench terminology items."""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.languages import LANGUAGES  # noqa: E402
from scripts.eval_asr import compact, percentile  # noqa: E402

DATA = ROOT / "data" / "eval" / "ifmtbench" / "data" / "test_single_constraint.jsonl"


def language_aliases() -> dict[str, str]:
    aliases: dict[str, str] = {}
    for code, info in LANGUAGES.items():
        for name in (info.label, info.native, info.mt_zh, info.mt_en):
            if name:
                aliases[name.strip()] = code
        aliases.setdefault(info.label.split("（")[0], code)
    aliases.update(
        {
            "中文": "zh",
            "英文": "en",
            "法文": "fr",
            "德文": "de",
            "日文": "ja",
            "韩文": "ko",
            "西班牙文": "es",
            "意大利文": "it",
            "葡萄牙文": "pt",
            "俄文": "ru",
            "阿拉伯文": "ar",
            "泰文": "th",
            "越南文": "vi",
            "印尼文": "id",
            "土耳其文": "tr",
            "印地文": "hi",
            "马来文": "ms",
            "荷兰文": "nl",
            "波兰文": "pl",
            "捷克文": "cs",
        }
    )
    return aliases


def load_items(aliases: dict[str, str]) -> list[dict[str, Any]]:
    items = []
    for line in DATA.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if not any("术语表" in value for value in row.get("class", [])):
            continue
        raw_terms = row.get("term_dict")
        if not raw_terms:
            continue
        try:
            terms = (
                json.loads(raw_terms)
                if isinstance(raw_terms, str)
                else raw_terms
            )
        except Exception:
            continue
        if not isinstance(terms, dict) or not terms:
            continue
        source = aliases.get(str(row.get("origin_language") or "").strip())
        target = aliases.get(str(row.get("target_language") or "").strip())
        if not source or not target or source not in LANGUAGES or target not in LANGUAGES:
            continue
        if source == target:
            continue
        glossary = []
        accepted: dict[str, list[str]] = {}
        for source_term, targets in terms.items():
            values = targets if isinstance(targets, list) else [targets]
            values = [str(value).strip() for value in values if str(value).strip()]
            if not values:
                continue
            glossary.append({"source": str(source_term), "target": values[0]})
            accepted[str(source_term)] = values
        if not glossary:
            continue
        items.append(
            {
                "md5": row.get("md5"),
                "source": source,
                "target": target,
                "text": str(row.get("origin_text") or "").strip(),
                "reference": str(row.get("output") or "").strip(),
                "glossary": glossary,
                "accepted": accepted,
            }
        )
    return items


def score_terms(output: str, accepted: dict[str, list[str]]) -> dict[str, Any]:
    compact_output = compact(output)
    matches = [
        source
        for source, targets in accepted.items()
        if any(compact(target) and compact(target) in compact_output for target in targets)
    ]
    return {"matched": len(matches), "total": len(accepted)}


def call(client: httpx.Client, url: str, item: dict[str, Any], *, use_glossary: bool) -> tuple[str, float]:
    payload: dict[str, Any] = {
        "text": item["text"],
        "source_lang": item["source"],
        "target_lang": item["target"],
    }
    if use_glossary:
        payload["glossary"] = item["glossary"]
    response = client.post(f"{url}/translate", json=payload)
    response.raise_for_status()
    body = response.json()
    return str(body["text"]).strip(), float(body["elapsed_ms"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8002")
    parser.add_argument("--name", required=True)
    parser.add_argument("--limit", type=int, default=0, help="0 means all usable items")
    parser.add_argument("--seed", type=int, default=20261221)
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    aliases = language_aliases()
    items = load_items(aliases)
    if args.limit and args.limit < len(items):
        rng = random.Random(args.seed)
        items = [items[index] for index in sorted(rng.sample(range(len(items)), args.limit))]

    per_direction: dict[str, dict[str, int]] = defaultdict(
        lambda: {"terms": 0, "baseline": 0, "glossary": 0, "items": 0}
    )
    baseline_matches = glossary_matches = total_terms = 0
    baseline_sentences = glossary_sentences = 0
    lat_base: list[float] = []
    lat_gloss: list[float] = []
    examples = []
    errors = 0

    with httpx.Client(timeout=180.0) as client:
        for index, item in enumerate(items, start=1):
            try:
                baseline, ms_base = call(client, args.url, item, use_glossary=False)
                with_glossary, ms_gloss = call(client, args.url, item, use_glossary=True)
            except Exception as exc:  # noqa: BLE001
                errors += 1
                print(f"[{index}/{len(items)}] error {exc}", flush=True)
                continue
            base_score = score_terms(baseline, item["accepted"])
            gloss_score = score_terms(with_glossary, item["accepted"])
            direction = f"{item['source']}>{item['target']}"
            bucket = per_direction[direction]
            bucket["items"] += 1
            bucket["terms"] += base_score["total"]
            bucket["baseline"] += base_score["matched"]
            bucket["glossary"] += gloss_score["matched"]
            total_terms += base_score["total"]
            baseline_matches += base_score["matched"]
            glossary_matches += gloss_score["matched"]
            baseline_sentences += int(base_score["matched"] == base_score["total"])
            glossary_sentences += int(gloss_score["matched"] == gloss_score["total"])
            lat_base.append(ms_base)
            lat_gloss.append(ms_gloss)
            if len(examples) < 20:
                examples.append(
                    {
                        "md5": item["md5"],
                        "source": item["source"],
                        "target": item["target"],
                        "text": item["text"],
                        "terms": item["accepted"],
                        "baseline": {
                            **base_score,
                            "text": baseline,
                        },
                        "glossary": {
                            **gloss_score,
                            "text": with_glossary,
                        },
                    }
                )
            if index % 25 == 0:
                print(
                    f"[{index}/{len(items)}] term adherence "
                    f"{glossary_matches}/{total_terms} (baseline "
                    f"{baseline_matches}/{total_terms})",
                    flush=True,
                )

    processed = len(lat_base)
    result = {
        "dataset": "tencent/IFMTBench test_single_constraint (terminology subset)",
        "name": args.name,
        "url": args.url,
        "items": processed,
        "errors": errors,
        "terms": total_terms,
        "baseline": {
            "term_matches": baseline_matches,
            "term_rate": round(baseline_matches / total_terms, 4) if total_terms else None,
            "all_terms_sentences": baseline_sentences,
            "all_terms_rate": round(baseline_sentences / processed, 4) if processed else None,
            "latency_ms": {
                "p50": percentile(lat_base, 50),
                "p90": percentile(lat_base, 90),
            },
        },
        "glossary": {
            "term_matches": glossary_matches,
            "term_rate": round(glossary_matches / total_terms, 4) if total_terms else None,
            "all_terms_sentences": glossary_sentences,
            "all_terms_rate": round(glossary_sentences / processed, 4) if processed else None,
            "latency_ms": {
                "p50": percentile(lat_gloss, 50),
                "p90": percentile(lat_gloss, 90),
            },
        },
        "per_direction": {
            direction: {
                **bucket,
                "baseline_rate": round(bucket["baseline"] / bucket["terms"], 4)
                if bucket["terms"]
                else None,
                "glossary_rate": round(bucket["glossary"] / bucket["terms"], 4)
                if bucket["terms"]
                else None,
            }
            for direction, bucket in per_direction.items()
        },
        "examples": examples,
    }
    output = Path(args.output) if args.output else ROOT / "docs" / "benchmarks" / f"eval-glossary-{args.name}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps({k: result[k] for k in ("items", "terms", "baseline", "glossary")}, ensure_ascii=False, indent=2))
    print(f"wrote {output}", flush=True)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Evaluate Qwen3-ASR on a deterministic FLEURS validation subset."""

from __future__ import annotations

import argparse
import io
import json
import math
import random
import statistics
import time
import unicodedata
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import soundfile as sf
import torch
from qwen_asr import Qwen3ASRModel

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "eval" / "fleurs"

LANGUAGES = {
    "en_us": ("English", False, "wer"),
    "cmn_hans_cn": ("Chinese", True, "cer"),
    "ja_jp": ("Japanese", True, "cer"),
    "fr_fr": ("French", False, "wer"),
    "yue_hant_hk": ("Cantonese", True, "cer"),
}


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    out = []
    for ch in text:
        category = unicodedata.category(ch)
        if category.startswith("P") or category.startswith("S"):
            out.append(" ")
        else:
            out.append(ch)
    return " ".join("".join(out).split())


def compact(text: str) -> str:
    return "".join(normalize_text(text).split())


def sample_indices(total: int, limit: int, seed: int) -> list[int]:
    if total <= limit:
        return list(range(total))
    return sorted(random.Random(seed).sample(range(total), limit))


def score_language(
    refs: list[str], hyps: list[str], *, cjk: bool
) -> dict[str, Any]:
    import jiwer

    refs_n = [normalize_text(x) for x in refs]
    hyps_n = [normalize_text(x) for x in hyps]
    if cjk:
        refs_eval = [compact(x) for x in refs_n]
        hyps_eval = [compact(x) for x in hyps_n]
        ref_corpus = "".join(refs_eval)
        hyp_corpus = "".join(hyps_eval)
        cer_corpus = float(jiwer.cer(ref_corpus, hyp_corpus))
        cer_mean = statistics.mean(
            [float(jiwer.cer(r, h)) for r, h in zip(refs_eval, hyps_eval)]
        )
        return {
            "metric": "cer",
            "corpus": round(cer_corpus, 4),
            "mean": round(cer_mean, 4),
        }

    ref_corpus = " ".join(refs_n)
    hyp_corpus = " ".join(hyps_n)
    wer_corpus = float(jiwer.wer(ref_corpus, hyp_corpus))
    wer_mean = statistics.mean(
        [float(jiwer.wer(r, h)) for r, h in zip(refs_n, hyps_n)]
    )
    cer_corpus = float(jiwer.cer(ref_corpus, hyp_corpus))
    return {
        "metric": "wer",
        "corpus": round(wer_corpus, 4),
        "mean": round(wer_mean, 4),
        "wer": round(wer_corpus, 4),
        "wer_mean": round(wer_mean, 4),
        "cer": round(cer_corpus, 4),
    }


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--languages", nargs="+", default=list(LANGUAGES))
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--seed", type=int, default=20261221)
    parser.add_argument("--mode", choices=["hint", "auto"], default="hint")
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--output", default="")
    parser.add_argument("--data-root", default=str(DATA))
    args = parser.parse_args()

    started = time.perf_counter()
    model = Qwen3ASRModel.from_pretrained(
        args.model,
        dtype=torch.bfloat16,
        device_map=args.device,
        max_inference_batch_size=1,
        max_new_tokens=512,
    )
    load_seconds = time.perf_counter() - started

    results: dict[str, Any] = {
        "dataset": "google/fleurs validation",
        "model": args.model,
        "name": args.name,
        "mode": args.mode,
        "limit_per_language": args.limit,
        "seed": args.seed,
        "device": args.device,
        "load_seconds": round(load_seconds, 2),
        "languages": {},
    }

    # Warm the model on one sample before recording latency.
    warmup_done = False
    for lang in args.languages:
        path = Path(args.data_root) / lang / "validation.parquet"
        if not path.exists():
            print(f"[skip] missing {path}", flush=True)
            continue
        table = pq.read_table(path, columns=["id", "num_samples", "transcription", "audio"])
        rows = table.to_pylist()
        if not rows:
            continue
        selected = sample_indices(len(rows), args.limit, args.seed)
        chunks = []
        for idx in selected:
            row = rows[idx]
            wav, sr = sf.read(io.BytesIO(row["audio"]["bytes"]), dtype="float32")
            if sr != 16000:
                raise RuntimeError(f"{lang}#{idx}: expected 16 kHz, got {sr}")
            wav = wav.reshape(-1)
            chunks.append((wav, normalize_text(row["transcription"])))
        if not warmup_done:
            wav, _ = chunks[0]
            model.transcribe(audio=(wav, 16000), language=LANGUAGES[lang][0] if args.mode == "hint" else None)
            warmup_done = True

        refs: list[str] = []
        hyps: list[str] = []
        examples: list[dict[str, Any]] = []
        latencies: list[float] = []
        for wav, reference in chunks:
            language = LANGUAGES[lang][0] if args.mode == "hint" else None
            t0 = time.perf_counter()
            with torch.inference_mode():
                result = model.transcribe(audio=(wav, 16000), language=language)[0]
            latency = (time.perf_counter() - t0) * 1000.0
            hypothesis = normalize_text(getattr(result, "text", "") or "")
            refs.append(reference)
            hyps.append(hypothesis)
            latencies.append(latency)
            examples.append(
                {
                    "latency_ms": round(latency, 1),
                    "recognized_language": getattr(result, "language", None),
                    "reference": reference,
                    "hypothesis": hypothesis,
                }
            )

        cjk = LANGUAGES[lang][1]
        scores = score_language(refs, hyps, cjk=cjk)
        stats = {
            "language": LANGUAGES[lang][0],
            "primary_metric": scores["metric"],
            "score": scores,
            "count": len(chunks),
            "latency_ms": {
                "p50": round(percentile(latencies, 50) or 0, 1),
                "p90": round(percentile(latencies, 90) or 0, 1),
            },
            "examples": examples,
        }
        results["languages"][lang] = stats
        print(
            f"[{lang}] {scores['metric']}={scores['corpus']:.4f} "
            f"mean={scores.get('mean', scores.get('wer_mean')):.4f} "
            f"latency_p50={stats['latency_ms']['p50']}ms n={len(chunks)}",
            flush=True,
        )

    results["gpu_peak_allocated_mib"] = round(
        torch.cuda.max_memory_allocated() / (1024 * 1024), 1
    )
    if results["languages"]:
        primaries = [
            float(info["score"]["corpus"])
            for info in results["languages"].values()
        ]
        results["macro_primary_metric"] = {
            "value": round(statistics.mean(primaries), 4),
            "kind": "lower_is_better",
        }
    output = Path(args.output) if args.output else ROOT / "docs" / "benchmarks" / f"eval-asr-{args.name}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, ensure_ascii=False, indent=2))
    print(f"wrote {output}", flush=True)


if __name__ == "__main__":
    main()

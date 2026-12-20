#!/usr/bin/env python3
"""Evaluate audio.cpp TTS: first-chunk latency and ASR round-trip intelligibility."""

from __future__ import annotations

import argparse
import base64
import json
import math
import random
import re
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pyarrow.parquet as pq
import scipy.signal
import torch
from qwen_asr import Qwen3ASRModel

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.languages import LANGUAGES  # noqa: E402
from eval_asr import normalize_text, score_language  # noqa: E402

DATA = ROOT / "data" / "eval" / "flores200"
LANG_NAMES = {
    "en": "English",
    "zh": "Chinese",
    "ja": "Japanese",
    "fr": "French",
}


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)]


def load_sentences() -> dict[str, list[str]]:
    base = pq.read_table(DATA / "en-zh" / "test.parquet", columns=["en-zh"]).to_pylist()
    ja = pq.read_table(DATA / "en-ja" / "test.parquet", columns=["en-ja"]).to_pylist()
    fr = pq.read_table(DATA / "en-fr" / "test.parquet", columns=["en-fr"]).to_pylist()
    if not (len(base) == len(ja) == len(fr)):
        raise RuntimeError("FLORES pair files differ in row count")
    en_rows = [row["en-zh"]["en"] for row in base]
    if any(row["en-ja"]["en"] != source for row, source in zip(ja, en_rows)):
        raise RuntimeError("FLORES en-ja alignment differs")
    if any(row["en-fr"]["en"] != source for row, source in zip(fr, en_rows)):
        raise RuntimeError("FLORES en-fr alignment differs")
    return {
        "en": en_rows,
        "zh": [row["en-zh"]["zh"] for row in base],
        "ja": [row["en-ja"]["ja"] for row in ja],
        "fr": [row["en-fr"]["fr"] for row in fr],
    }


def eligible(text: str) -> bool:
    text = text.replace("\xa0", " ").strip()
    if not 20 <= len(text) <= 220:
        return False
    if re.search(r"[0-9０-９]", text):
        return False
    return bool(re.search(r"[A-Za-z\u4e00-\u9fff\u3040-\u30ff]", text))


def stream_tts(
    client: httpx.Client,
    *,
    model: str,
    text: str,
    voice: str,
    language: str,
) -> dict[str, Any]:
    payload = {
        "model": model,
        "input": text,
        "voice": voice,
        "language": language,
        "stream": True,
        "stream_format": "sse",
        "response_format": "pcm",
    }
    started = time.perf_counter()
    first_chunk: float | None = None
    pcm = bytearray()
    error = None
    try:
        with client.stream(
            "POST",
            "/v1/audio/speech",
            json=payload,
            headers={"Accept": "text/event-stream"},
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if not raw or raw == "[DONE]":
                    continue
                event = json.loads(raw)
                if event.get("type") == "speech.audio.delta":
                    audio = event.get("audio")
                    if audio:
                        if first_chunk is None:
                            first_chunk = (time.perf_counter() - started) * 1000.0
                        pcm.extend(base64.b64decode(audio))
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    return {
        "pcm": bytes(pcm),
        "first_chunk_ms": first_chunk,
        "total_ms": (time.perf_counter() - started) * 1000.0,
        "error": error,
    }


def pcm_to_16k(pcm: bytes) -> np.ndarray:
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    return scipy.signal.resample_poly(samples, 2, 3).astype(np.float32)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tts-url", default="http://127.0.0.1:8093")
    parser.add_argument("--tts-model", default="qwen3-tts-stream")
    parser.add_argument("--name", required=True)
    parser.add_argument("--asr-model", default=str(ROOT / "models" / "Qwen3-ASR-0.6B"))
    parser.add_argument("--languages", nargs="+", default=list(LANG_NAMES))
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--seed", type=int, default=20261221)
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    sentences = load_sentences()
    rng = random.Random(args.seed)
    selected: dict[str, list[str]] = {}
    for lang in args.languages:
        candidates = [
            text.replace("\xa0", " ").strip()
            for text in sentences[lang]
            if eligible(text)
        ]
        if len(candidates) > args.limit:
            candidates = rng.sample(candidates, args.limit)
        selected[lang] = candidates

    t0 = time.perf_counter()
    asr = Qwen3ASRModel.from_pretrained(
        args.asr_model,
        dtype=torch.bfloat16,
        device_map=args.device,
        max_inference_batch_size=1,
        max_new_tokens=512,
    )
    load_seconds = time.perf_counter() - t0

    results: dict[str, Any] = {
        "tts_url": args.tts_url,
        "tts_model": args.tts_model,
        "name": args.name,
        "asr_model": args.asr_model,
        "limit_per_language": args.limit,
        "seed": args.seed,
        "load_seconds": round(load_seconds, 2),
        "languages": {},
    }
    client = httpx.Client(base_url=args.tts_url, timeout=120.0)
    warmup = stream_tts(
        client,
        model=args.tts_model,
        text="Warmup.",
        voice="Ryan",
        language="en",
    )
    results["warmup_tts"] = {
        "ttft_ms": round(warmup["first_chunk_ms"], 1)
        if warmup["first_chunk_ms"] is not None
        else None,
        "total_ms": round(warmup["total_ms"], 1),
        "error": warmup["error"],
    }
    if warmup["pcm"]:
        audio16 = pcm_to_16k(warmup["pcm"])
        with torch.inference_mode():
            asr.transcribe(audio=(audio16, 16000), language="English")

    for lang in args.languages:
        refs: list[str] = []
        hyps: list[str] = []
        rows: list[dict[str, Any]] = []
        for text in selected[lang]:
            generated = stream_tts(
                client,
                model=args.tts_model,
                text=text,
                voice=LANGUAGES[lang].default_voice or "Ryan",
                language=lang,
            )
            pcm = generated["pcm"]
            if not pcm or generated["error"]:
                refs.append(text)
                hyps.append("")
                rows.append(
                    {
                        "input": text,
                        "error": generated["error"],
                        "ttft_ms": round(generated["first_chunk_ms"], 1)
                        if generated["first_chunk_ms"] is not None
                        else None,
                        "total_ms": round(generated["total_ms"], 1),
                    }
                )
                continue
            audio16 = pcm_to_16k(pcm)
            asr_started = time.perf_counter()
            with torch.inference_mode():
                recognized = asr.transcribe(
                    audio=(audio16, 16000),
                    language=LANG_NAMES[lang],
                )[0]
            asr_ms = (time.perf_counter() - asr_started) * 1000.0
            hypothesis = normalize_text(getattr(recognized, "text", "") or "")
            refs.append(text)
            hyps.append(hypothesis)
            rows.append(
                {
                    "input": text,
                    "asr": hypothesis,
                    "ttft_ms": round(generated["first_chunk_ms"] or 0, 1),
                    "total_ms": round(generated["total_ms"], 1),
                    "asr_ms": round(asr_ms, 1),
                    "audio_seconds": round(len(pcm) / 2 / 24000.0, 3),
                }
            )

        cjk = lang in {"zh", "ja"}
        scores = score_language(refs, hyps, cjk=cjk)
        rows_count = len(rows)
        results["languages"][lang] = {
            "voice": LANGUAGES[lang].default_voice,
            "count": rows_count,
            "roundtrip": scores,
            "ttft_ms": {
                "p50": round(percentile([r["ttft_ms"] for r in rows if r.get("ttft_ms") is not None], 50) or 0, 1),
                "p90": round(percentile([r["ttft_ms"] for r in rows if r.get("ttft_ms") is not None], 90) or 0, 1),
            },
            "total_ms_p50": round(percentile([r["total_ms"] for r in rows], 50) or 0, 1),
            "errors": sum(1 for r in rows if r.get("error")),
            "examples": rows,
        }
        print(
            f"[{lang}] roundtrip_{scores['metric']}={scores['corpus']:.4f} "
            f"ttft_p50={results['languages'][lang]['ttft_ms']['p50']}ms n={rows_count}",
            flush=True,
        )

    output = Path(args.output) if args.output else ROOT / "docs" / "benchmarks" / f"eval-tts-{args.name}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, ensure_ascii=False, indent=2))
    print(f"wrote {output}", flush=True)


if __name__ == "__main__":
    main()

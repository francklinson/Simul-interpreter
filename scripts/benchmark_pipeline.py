#!/usr/bin/env python3
"""Measure the live WebSocket pipeline end to end.

Each case is a 16 kHz mono WAV with one speech segment and trailing silence.
Audio is streamed in real time just like the browser microphone.  The script
measures the time from the last speech sample to the first returned audio
message (or PCM stream chunk), plus the component timings reported by the
server.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
import torch
import websockets
from silero_vad import get_speech_timestamps, load_silero_vad

CHUNK = 512
SAMPLE_RATE = 16000


def read_case(case: dict[str, Any], vad_model: Any) -> dict[str, Any]:
    wav, sr = sf.read(case["audio"], dtype="float32")
    if sr != SAMPLE_RATE:
        raise ValueError(f"{case['audio']}: expected {SAMPLE_RATE} Hz, got {sr}")
    wav = wav.reshape(-1)
    segments = get_speech_timestamps(
        torch.from_numpy(wav),
        vad_model,
        sampling_rate=SAMPLE_RATE,
        min_silence_duration_ms=550,
        speech_pad_ms=0,
        min_speech_duration_ms=300,
    )
    if not segments:
        raise ValueError(f"{case['audio']}: no speech detected")
    if len(segments) != 1:
        raise ValueError(
            f"{case['audio']}: expected one speech segment, got {len(segments)}"
        )
    case = dict(case)
    case["_pcm"] = (np.clip(wav, -1, 1) * 32767).astype(np.int16)
    case["_speech_end_sample"] = int(segments[0]["end"])
    case["_speech_seconds"] = case["_speech_end_sample"] / SAMPLE_RATE
    return case


async def run_round(
    case: dict[str, Any], url: str, token: str = ""
) -> dict[str, Any]:
    pcm = case["_pcm"]
    speech_end_sample = case["_speech_end_sample"]
    speech_end_wall: float | None = None
    first_audio_wall: float | None = None
    source_wall: float | None = None
    translation_wall: float | None = None
    wall_start = time.perf_counter()

    headers = {"Authorization": f"Bearer {token}"} if token else None
    async with websockets.connect(
        url, max_size=64 * 1024 * 1024, additional_headers=headers
    ) as ws:
        await ws.send(
            json.dumps(
                {
                    "type": "start",
                    "source_lang": case.get("source", "auto"),
                    "target_lang": case.get("target", "en"),
                    "speaker": case.get("speaker"),
                    "tts": True,
                    # Benchmark the fastest path a modern browser can use.
                    "stream_audio": True,
                }
            )
        )
        first = json.loads(await asyncio.wait_for(ws.recv(), timeout=60))
        if first.get("type") != "ready":
            raise RuntimeError(f"session refused: {first}")
        tts_mode = first.get("tts_mode", "unknown")

        async def sender() -> None:
            nonlocal speech_end_wall
            base = time.perf_counter()
            for offset in range(0, len(pcm), CHUNK):
                target = base + offset / SAMPLE_RATE
                delay = target - time.perf_counter()
                if delay > 0:
                    await asyncio.sleep(delay)
                await ws.send(pcm[offset : offset + CHUNK].tobytes())
                if offset <= speech_end_sample < offset + CHUNK:
                    speech_end_wall = time.perf_counter()
            # Extra guard silence in addition to the clip's trailing silence.
            await asyncio.sleep(0.25)
            await ws.send(json.dumps({"type": "stop"}))

        sender_task = asyncio.create_task(sender())
        timings: dict[str, Any] = {}
        while True:
            message = json.loads(
                await asyncio.wait_for(ws.recv(), timeout=240)
            )
            now = time.perf_counter()
            kind = message.get("type")
            if kind == "source" and source_wall is None:
                source_wall = now
            elif kind == "translation" and translation_wall is None:
                translation_wall = now
            elif kind in ("audio", "pcm") and first_audio_wall is None:
                first_audio_wall = now
            if kind in ("audio", "tts_end"):
                timings["tts_ms"] = message.get("tts_ms")
                timings["total_ms"] = message.get("total_ms")
            elif kind == "translation":
                timings["mt_ms"] = message.get("mt_ms")
                timings["translation_total_ms"] = message.get("total_ms")
                timings["translated_text"] = message.get("text")
            elif kind == "source":
                timings["asr_ms"] = message.get("asr_ms")
                timings["speech_ms"] = message.get("speech_ms")
                timings["source_text"] = message.get("text")
                timings["source_language"] = message.get("language")
            elif kind == "error":
                timings["error"] = message.get("message")
            elif kind == "done":
                break
        await sender_task

    if speech_end_wall is None:
        raise RuntimeError("speech end sample not sent")
    audio_measured = first_audio_wall is not None
    result = {
        "speech_seconds": round(case["_speech_seconds"], 3),
        "first_audio_e2e_ms": (
            round((first_audio_wall - speech_end_wall) * 1000, 1)
            if audio_measured
            else None
        ),
        "first_source_e2e_ms": (
            round((source_wall - speech_end_wall) * 1000, 1)
            if source_wall is not None
            else None
        ),
        "first_translation_e2e_ms": (
            round((translation_wall - speech_end_wall) * 1000, 1)
            if translation_wall is not None
            else None
        ),
        "round_wall_ms": round((time.perf_counter() - wall_start) * 1000, 1),
        "tts_mode": tts_mode,
        **timings,
    }
    return result


def summarize(rows: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
    values = [row[key] for row in rows if row.get(key) is not None]
    if not values:
        return None
    values = sorted(float(v) for v in values)
    p90_index = max(0, math.ceil(0.9 * len(values)) - 1)
    return {
        "n": len(values),
        "median": round(statistics.median(values), 1),
        "p90": round(values[p90_index], 1),
        "min": round(values[0], 1),
        "max": round(values[-1], 1),
    }


async def main_async(args: argparse.Namespace) -> int:
    cases = json.loads(Path(args.cases).read_text())
    vad_model = load_silero_vad()
    all_results: dict[str, Any] = {}
    for raw_case in cases:
        case = read_case(raw_case, vad_model)
        print(
            f"\n=== {case['name']} | {case.get('source', 'auto')} -> "
            f"{case.get('target', 'en')} | speech {case['_speech_seconds']:.2f}s ===",
            flush=True,
        )
        for _ in range(args.warmup):
            await run_round(case, args.url, args.token)
        rows = []
        for round_index in range(args.rounds):
            row = await run_round(case, args.url, args.token)
            rows.append(row)
            print(
                f"  round {round_index + 1}: first audio {row['first_audio_e2e_ms']} ms, "
                f"ASR {row.get('asr_ms')} ms, MT {row.get('mt_ms')} ms, "
                f"TTS {row.get('tts_ms')} ms, total {row.get('total_ms')} ms"
                + (f", ERROR {row['error']}" if row.get("error") else ""),
                flush=True,
            )
        summary = {
            key: summarize(rows, key)
            for key in (
                "first_audio_e2e_ms",
                "first_source_e2e_ms",
                "first_translation_e2e_ms",
                "asr_ms",
                "mt_ms",
                "tts_ms",
                "total_ms",
            )
        }
        summary["rounds"] = rows
        summary["sample"] = {
            "source_text": rows[-1].get("source_text"),
            "translated_text": rows[-1].get("translated_text"),
            "source_language": rows[-1].get("source_language"),
        }
        all_results[case["name"]] = summary
        print(json.dumps(summary, ensure_ascii=False, indent=2)[:4000], flush=True)
    if args.output:
        Path(args.output).write_text(
            json.dumps(all_results, ensure_ascii=False, indent=2)
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", required=True, help="JSON list of test cases")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--output", default="")
    parser.add_argument("--url", default="ws://127.0.0.1:8765/ws/stream")
    parser.add_argument(
        "--token", default=os.environ.get("SIMUL_ACCESS_TOKEN", ""),
        help="Bearer token when the gateway has access control enabled",
    )
    args = parser.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Send an audio file through the live interpreter WebSocket pipeline.

This is a diagnostic / batch helper; the browser UI is the normal interface.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
from pathlib import Path

import librosa
import numpy as np
import websockets


async def run(args: argparse.Namespace) -> int:
    audio, sample_rate = librosa.load(args.audio, sr=16000, mono=True)
    if sample_rate != 16000:
        raise SystemExit(f"Unexpected sample rate: {sample_rate}")
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sent_audio = False

    headers = (
        {"Authorization": f"Bearer {args.token}"} if args.token else None
    )
    async with websockets.connect(
        args.url, max_size=64 * 1024 * 1024, additional_headers=headers
    ) as ws:
        await ws.send(
            json.dumps(
                {
                    "type": "start",
                    "source_lang": args.source,
                    "target_lang": args.target,
                    "speaker": args.speaker,
                    "tts": not args.no_tts,
                }
            )
        )
        first = json.loads(await ws.recv())
        if first.get("type") != "ready":
            raise SystemExit(f"Service refused the session: {first}")
        print(
            f"ready: source={args.source} target={args.target} "
            f"voice={first.get('speaker')} tts={not args.no_tts}"
        )
        for offset in range(0, len(pcm), 512):
            await ws.send(pcm[offset : offset + 512].tobytes())
        await ws.send(json.dumps({"type": "stop"}))

        while True:
            message = json.loads(await asyncio.wait_for(ws.recv(), timeout=240))
            kind = message.get("type")
            if kind == "source":
                print(f"[{message.get('id')}] {message.get('language')}: {message.get('text')}")
            elif kind == "translation":
                print(f"[{message.get('id')}] => {message.get('text')}")
            elif kind == "audio":
                wav = base64.b64decode(message["data"])
                path = out_dir / f"{Path(args.audio).stem}_{args.target}_{message['id']}.wav"
                path.write_bytes(wav)
                sent_audio = True
                print(f"    audio: {path} ({len(wav)} bytes)")
            elif kind == "error":
                print(f"    error: {message.get('message')}")
            elif kind == "done":
                break
            if kind == "status" and args.verbose:
                print(f"    {message.get('message')}")
    if not sent_audio and not args.no_tts:
        print("No audio was returned.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", help="audio file to interpret")
    parser.add_argument("--source", default="auto", help="source language code or auto")
    parser.add_argument("--target", default="en", help="target language code")
    parser.add_argument("--speaker", default=None, help="TTS voice id")
    parser.add_argument("--no-tts", action="store_true", help="do not synthesize speech")
    parser.add_argument("--out-dir", default="tests_output", help="where to save TTS WAV files")
    parser.add_argument("--url", default="ws://127.0.0.1:8765/ws/stream")
    parser.add_argument(
        "--token", default=os.environ.get("SIMUL_ACCESS_TOKEN", ""),
        help="Bearer token when the gateway has access control enabled",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())

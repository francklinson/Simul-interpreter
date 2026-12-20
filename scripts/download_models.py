#!/usr/bin/env python3
"""Download the local inference models from ModelScope (China mirror)."""
import argparse
from pathlib import Path

from modelscope import snapshot_download

ROOT = Path(__file__).resolve().parents[1]

MODELS = {
    "asr": [("Qwen/Qwen3-ASR-0.6B", "Qwen3-ASR-0.6B")],
    "asr_quality": [("Qwen/Qwen3-ASR-1.7B", "Qwen3-ASR-1.7B")],
    "tts": [
        ("Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice", "Qwen3-TTS-12Hz-0.6B-CustomVoice"),
    ],
    "tts_quality": [
        (
            "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
            "Qwen3-TTS-12Hz-1.7B-CustomVoice",
        ),
    ],
    "mt": [("Tencent-Hunyuan/Hy-MT2-1.8B", "Hy-MT2-1.8B")],
    "mt_quality": [
        ("Tencent-Hunyuan/Hy-MT2-7B-GGUF", "Hy-MT2-7B-GGUF"),
    ],
}

FILE_PATTERNS = {
    "Hy-MT2-7B-GGUF": [
        "Hy-MT2-7B-Q4_K_M.gguf",
        "README_CN.md",
        "LICENSE.txt",
    ],
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("groups", nargs="+", choices=[*MODELS, "all"])
    args = parser.parse_args()
    groups = list(MODELS) if "all" in args.groups else args.groups
    for group in groups:
        for repo, folder in MODELS[group]:
            dest = ROOT / "models" / folder
            dest.mkdir(parents=True, exist_ok=True)
            print(f"[download] {repo} -> {dest}", flush=True)
            patterns = FILE_PATTERNS.get(folder)
            if patterns:
                snapshot_download(repo, local_dir=str(dest), allow_file_pattern=patterns)
            else:
                snapshot_download(repo, local_dir=str(dest))
            print(f"[done] {repo}", flush=True)


if __name__ == "__main__":
    main()

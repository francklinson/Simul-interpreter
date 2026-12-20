#!/usr/bin/env python3
"""Download the IFMTBench instruction-following translation benchmark."""

from __future__ import annotations

import os
from pathlib import Path

from huggingface_hub import hf_hub_download

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "data" / "eval" / "ifmtbench"
FILES = [
    "README.md",
    "README_zh.md",
    "LICENSE.txt",
    "run_eval.py",
    "data/sample_output.jsonl",
    "data/test_single_constraint.jsonl",
    "data/test_multi_constraint.jsonl",
]


def main() -> None:
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    for filename in FILES:
        path = hf_hub_download(
            repo_id="tencent/IFMTBench",
            repo_type="dataset",
            filename=filename,
            local_dir=str(DEST),
        )
        print(f"[ifmtbench] {filename} -> {path}", flush=True)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Download the local inference models from ModelScope (China mirror).

Requires ``modelscope`` (installed by ``scripts/install_envs.sh``; run this
script with ``.venv/bin/python``).  Use ``--revision`` to pin an upstream
commit; without it the downloaded revision is recorded as unpinned.
"""
import argparse
import json
import time
from pathlib import Path

try:
    from modelscope import snapshot_download
except ImportError as exc:  # pragma: no cover - environment check
    raise SystemExit(
        "缺少 modelscope。先运行 ./scripts/install_envs.sh，再用 "
        ".venv/bin/python scripts/download_models.py all"
    ) from exc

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
    parser.add_argument(
        "--revision",
        default=None,
        help="上游 commit/tag/分支；建议固定，否则仅记录为 unpinned",
    )
    args = parser.parse_args()
    groups = list(MODELS) if "all" in args.groups else args.groups
    revision = args.revision or None
    if revision is None:
        print(
            "NOTE: 未指定 --revision；上游模型可能漂移，建议固定 commit 并记录到 manifest",
            flush=True,
        )
    downloaded: list[dict[str, str | None]] = []
    for group in groups:
        for repo, folder in MODELS[group]:
            dest = ROOT / "models" / folder
            dest.mkdir(parents=True, exist_ok=True)
            print(f"[download] {repo} -> {dest}", flush=True)
            patterns = FILE_PATTERNS.get(folder)
            kwargs = {"local_dir": str(dest)}
            if revision:
                kwargs["revision"] = revision
            if patterns:
                snapshot_download(repo, allow_file_pattern=patterns, **kwargs)
            else:
                snapshot_download(repo, **kwargs)
            downloaded.append({"group": group, "repo": repo, "dest": str(dest)})
            print(f"[done] {repo}", flush=True)
    manifest = {
        "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "revision": revision,
        "revision_pinned": revision is not None,
        "models": downloaded,
    }
    manifest_path = ROOT / "models" / "download_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(f"[manifest] {manifest_path}", flush=True)


if __name__ == "__main__":
    main()

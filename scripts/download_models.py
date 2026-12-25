#!/usr/bin/env python3
"""Download the local inference models from ModelScope (China mirror).

Requires ``modelscope`` (installed by ``scripts/install_envs.sh``; run this
script with ``.venv/bin/python``).  Use ``--revision`` to pin an upstream
commit; without it the downloaded revision is recorded as unpinned.
"""
import argparse
import hashlib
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
LOCK_PATH = ROOT / "config" / "model_revisions.json"


def load_lock() -> dict:
    """Load pinned ModelScope revisions/key hashes (checked into the repo)."""
    try:
        return json.loads(LOCK_PATH.read_text())
    except FileNotFoundError:
        return {}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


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
        help="覆盖锁文件中的上游 revision（默认用 config/model_revisions.json 的固定 revision）",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="下载后用锁文件里的 sha256 校验关键权重文件",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只打印将下载的 repo/revision/目标目录，不联网",
    )
    args = parser.parse_args()
    groups = list(MODELS) if "all" in args.groups else args.groups
    lock = load_lock()
    lock_by_repo = {
        item["repo"]: item for item in lock.get("project_models", []) if item.get("repo")
    }
    downloaded: list[dict[str, object]] = []
    for group in groups:
        for repo, folder in MODELS[group]:
            dest = ROOT / "models" / folder
            pinned = lock_by_repo.get(repo, {})
            revision = args.revision or pinned.get("revision")
            key_files = pinned.get("key_files") or {}
            print(
                f"[download] {repo} revision={revision or 'unpinned'} -> {dest}",
                flush=True,
            )
            if args.dry_run:
                downloaded.append(
                    {"group": group, "repo": repo, "dest": str(dest), "revision": revision}
                )
                continue
            dest.mkdir(parents=True, exist_ok=True)
            patterns = FILE_PATTERNS.get(folder)
            kwargs = {"local_dir": str(dest)}
            if revision:
                kwargs["revision"] = revision
            if patterns:
                snapshot_download(repo, allow_file_pattern=patterns, **kwargs)
            else:
                snapshot_download(repo, **kwargs)
            verified: dict[str, str] = {}
            if args.verify and key_files:
                for rel, expected in key_files.items():
                    target = dest / rel
                    if not target.is_file():
                        raise SystemExit(f"verify failed: {target} missing")
                    actual = sha256_file(target)
                    if actual != expected:
                        raise SystemExit(
                            f"verify failed: {target} sha256 {actual} != {expected}"
                        )
                    verified[rel] = "ok"
                print(f"[verify] {len(verified)} key file(s) match lock", flush=True)
            downloaded.append(
                {
                    "group": group,
                    "repo": repo,
                    "dest": str(dest),
                    "revision": revision,
                    "verified": bool(verified),
                }
            )
            print(f"[done] {repo}", flush=True)
    all_revisions = {str(item.get("revision")) for item in downloaded if item.get("revision")}
    manifest = {
        "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "revisions": sorted(all_revisions),
        "revision_pinned": bool(downloaded) and all(item.get("revision") for item in downloaded),
        "dry_run": bool(args.dry_run),
        "models": downloaded,
    }
    if args.dry_run:
        print("[dry-run] manifest not written", flush=True)
        return
    manifest_path = ROOT / "models" / "download_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(f"[manifest] {manifest_path}", flush=True)


if __name__ == "__main__":
    main()

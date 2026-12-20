#!/usr/bin/env python3
"""Download small open evaluation sets (FLEURS + FLORES-200 + OPUS-100)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

from huggingface_hub import HfApi, hf_hub_download

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "eval"

FLEURS = "google/fleurs"
FLORES = "haoranxu/FLORES-200"
OPUS = "Helsinki-NLP/opus-100"

FLEURS_LANGS = {
    "en_us": "en",
    "cmn_hans_cn": "zh",
    "ja_jp": "ja",
    "fr_fr": "fr",
    "yue_hant_hk": "yue",
}

OPUS_PAIRS = ["en-zh", "en-ja", "en-fr", "fr-zh"]

FLORES_PAIRS = ["en-zh", "zh-en", "en-ja", "ja-en", "en-fr", "fr-en"]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch_one(
    repo: str,
    filename: str,
    target: Path,
    *,
    revision: str,
) -> dict:
    target.parent.mkdir(parents=True, exist_ok=True)
    local = hf_hub_download(
        repo_id=repo,
        repo_type="dataset",
        filename=filename,
        revision=revision,
        local_dir=str(target.parent),
    )
    source = Path(local)
    if source.resolve() != target.resolve():
        target.write_bytes(source.read_bytes())
    return {
        "repo": repo,
        "revision": revision,
        "file": filename,
        "local": str(target.relative_to(ROOT)),
        "bytes": target.stat().st_size,
        "sha256": sha256(target),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--languages",
        nargs="+",
        default=list(FLEURS_LANGS),
        help="FLEURS config names (e.g. en_us cmn_hans_cn)",
    )
    parser.add_argument(
        "--pairs",
        nargs="+",
        default=OPUS_PAIRS,
        help="OPUS-100 config names (e.g. en-zh)",
    )
    parser.add_argument(
        "--flores-pairs",
        nargs="+",
        default=FLORES_PAIRS,
        help="FLORES-200 language-pair configs (e.g. en-zh)",
    )
    parser.add_argument("--skip-fleurs", action="store_true")
    parser.add_argument("--skip-flores", action="store_true")
    parser.add_argument("--skip-opus", action="store_true")
    args = parser.parse_args()

    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    api = HfApi(endpoint=os.environ["HF_ENDPOINT"])

    revisions = {
        "fleurs": api.dataset_info(FLEURS).sha,
        "flores": api.dataset_info(FLORES).sha,
        "opus": api.dataset_info(OPUS).sha,
    }
    manifest_path = OUT / "manifest.json"
    existing_files: dict[str, dict] = {}
    if manifest_path.exists():
        try:
            existing = json.loads(manifest_path.read_text())
            existing_files = {
                item["local"]: item
                for item in existing.get("files", [])
                if isinstance(item, dict) and "local" in item
            }
        except Exception:
            existing_files = {}

    manifest: dict = {
        "sources": {
            FLEURS: {"license": "CC-BY-4.0 (see dataset card)", "revision": revisions["fleurs"]},
            FLORES: {"license": "CC-BY-SA-4.0 (FLORES-200); see source repository", "revision": revisions["flores"]},
            OPUS: {"license": "OPUS sources; see dataset card", "revision": revisions["opus"]},
        },
        "files": [],
    }
    manifest["files"] = list(existing_files.values())

    if not args.skip_fleurs:
        for lang in args.languages:
            filename = f"parquet-data/{lang}/validation-00000-of-00001.parquet"
            target = OUT / "fleurs" / lang / "validation.parquet"
            print(f"[fleurs] {lang}", flush=True)
            manifest["files"].append(fetch_one(FLEURS, filename, target, revision=revisions["fleurs"]))

    if not args.skip_flores:
        for pair in args.flores_pairs:
            filename = f"{pair}/test-00000-of-00001.parquet"
            target = OUT / "flores200" / pair / "test.parquet"
            print(f"[flores] {pair}", flush=True)
            manifest["files"].append(fetch_one(FLORES, filename, target, revision=revisions["flores"]))

    if not args.skip_opus:
        for pair in args.pairs:
            filename = f"{pair}/test-00000-of-00001.parquet"
            target = OUT / "opus100" / pair / "test.parquet"
            print(f"[opus] {pair}", flush=True)
            manifest["files"].append(fetch_one(OPUS, filename, target, revision=revisions["opus"]))

    deduped: dict[str, dict] = {}
    for item in manifest["files"]:
        deduped[item["local"]] = item
    manifest["files"] = list(deduped.values())
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(f"wrote {manifest_path}", flush=True)


if __name__ == "__main__":
    main()

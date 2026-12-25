#!/usr/bin/env python3
"""Prepare external workspaces and weights for the five-mode stack.

ModelScope-first design (target servers may only reach ModelScope):

* Weights available on ModelScope (CosyVoice3, Confucius4-R2T2,
  SeamlessStreaming) are downloaded with pinned revisions from
  ``config/model_revisions.json`` and verified by key-file SHA-256.
* ``SimulS2ST-Omni`` weights are NOT on ModelScope (HuggingFace only).  Fetch
  them through hf-mirror with ``--simul-hf`` (default endpoint
  ``https://hf-mirror.com``; HF direct is unreachable from the build machine),
  supply an offline bundle (``--simul-bundle``), or mirror them to an internal
  ModelScope repo and pass ``--simul-model OWNER/REPO``.
* Code repositories (audio.cpp, CosyVoice, seamless_communication,
  SimulS2ST-Omni) are NOT on ModelScope.  Stage them with
  ``scripts/pack_external_bundle.sh`` and pass ``--code-bundle``, or upload the
  bundle to an internal ModelScope repo and pass ``--code-model OWNER/REPO``.
  ``--allow-git`` is an explicit opt-in for environments that can reach GitHub.

Python virtualenvs for CosyVoice / Seamless / Simul are NOT created here (their
pip dependencies are not on ModelScope).  Pre-stage them as tarballs/wheels or
use an internal PyPI mirror; ``scripts/preflight_check.sh --level all`` checks
them.

Examples:
  .venv/bin/python scripts/prepare_external.py --list-sources
  .venv/bin/python scripts/prepare_external.py --dry-run
  .venv/bin/python scripts/prepare_external.py --only cosy,confucius
  .venv/bin/python scripts/prepare_external.py \
      --code-model my-org/simul-external --simul-model my-org/simul-external
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "config" / "model_revisions.json"
HOME = Path.home()


def load_lock() -> dict:
    return json.loads(LOCK_PATH.read_text())


def env_path(env_name: str, default: Path) -> Path:
    raw = os.environ.get(env_name, "").strip()
    return Path(raw).expanduser() if raw else default


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_key_files(dest: Path, key_files: dict[str, str], prefix: str = "") -> tuple[bool, int, list[str]]:
    bad: list[str] = []
    checked = 0
    for rel, expected in key_files.items():
        path = dest / prefix / rel
        if not path.is_file():
            bad.append(f"missing {prefix}{rel}")
            continue
        checked += 1
        actual = sha256_file(path)
        if actual != expected:
            bad.append(f"sha256 mismatch {prefix}{rel}")
    return (not bad), checked, bad


def find_existing_keys(dest: Path, key_files: dict[str, str]) -> bool:
    return dest.is_dir() and all((dest / rel).is_file() for rel in key_files)


def resolve_paths(args: argparse.Namespace) -> dict[str, Path]:
    return {
        "RESEARCH_ROOT": Path(args.research_root).expanduser(),
        "AUDIO_CPP_SRC": Path(args.audio_cpp_src).expanduser(),
        "SEAMLESS_HOME": Path(args.seamless_home).expanduser(),
        "SIMUL_HOME": Path(args.simul_home).expanduser(),
    }


def resolve_dest(template: str, paths: dict[str, Path]) -> Path:
    result = template
    for key, value in paths.items():
        result = result.replace("${" + key + "}", str(value))
    return Path(result).expanduser()


def snapshot_download(repo: str, revision: str | None, dest: Path, patterns: list[str] | None) -> None:
    try:
        from modelscope import snapshot_download as _snapshot_download
    except ImportError as exc:  # pragma: no cover - environment check
        raise SystemExit(
            "缺少 modelscope。先运行 ./scripts/install_envs.sh，再用 .venv/bin/python 运行本脚本。"
        ) from exc
    dest.mkdir(parents=True, exist_ok=True)
    kwargs: dict[str, object] = {"local_dir": str(dest)}
    if revision:
        kwargs["revision"] = revision
    if patterns:
        kwargs["allow_file_pattern"] = patterns
    _snapshot_download(repo, **kwargs)


def download_model(item: dict, dest: Path, args: argparse.Namespace, label: str) -> bool:
    """Download one ModelScope model with pinned revision and key-file verify."""
    key_files = item.get("key_files") or {}
    revision = item.get("revision")
    if find_existing_keys(dest, key_files) and not args.force:
        if args.no_verify:
            print(f"[present] {label}: {dest} (verification skipped)")
            return True
        ok, checked, bad = verify_key_files(dest, key_files)
        if ok:
            print(f"[present] {label}: {dest} ({checked} key files match lock)")
            return True
        print(f"[refresh] {label}: {dest} has {len(bad)} mismatched/missing key files: {bad[:2]}")
    print(
        f"[plan] {label}: {item['repo']}@{revision} -> {dest}"
        + (f" (patterns={len(item['patterns'])})" if item.get("patterns") else "")
    )
    if args.dry_run:
        return True
    snapshot_download(item["repo"], revision, dest, item.get("patterns"))
    if args.no_verify or not key_files:
        print(f"[done] {label} -> {dest} (verification skipped)")
        return True
    ok, checked, bad = verify_key_files(dest, key_files)
    if not ok:
        print(f"[FAIL] {label}: verification failed: {bad[:5]}", file=sys.stderr)
        return False
    print(f"[done] {label} -> {dest} ({checked} key files verified)")
    return True


def safe_extract(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:*") as tf:
        if hasattr(tarfile, "data_filter"):
            tf.extractall(dest, filter="data")
        else:  # pragma: no cover - Python < 3.12 fallback
            tf.extractall(dest)


def materialize(source: Path, tmp: Path) -> Path:
    """Return a directory for a bundle dir or tar archive."""
    source = source.expanduser()
    if source.is_dir():
        return source
    if not source.is_file():
        raise SystemExit(f"bundle not found: {source}")
    out = tmp / "bundle"
    safe_extract(source, out)
    # Unwrap a single top-level directory such as external-code/.
    children = [p for p in out.iterdir() if not p.name.startswith(".")]
    if len(children) == 1 and children[0].is_dir():
        return children[0]
    return out


def locate_bundle_dir(bundle: Path, names: list[str]) -> Path | None:
    """Find a code directory by name inside a bundle (depth <= 2)."""
    for name in names:
        direct = bundle / name
        if direct.is_dir():
            return direct
    for child in bundle.iterdir():
        if child.is_dir():
            for name in names:
                candidate = child / name
                if candidate.is_dir():
                    return candidate
    return None


CODE_SPECS = {
    "audio.cpp": {
        "dirs": ["audio.cpp", "audio-cpp", "audio_cpp"],
        "target": ("AUDIO_CPP_SRC",),
        "check": "CMakeLists.txt",
        "commit_key": "audio.cpp",
    },
    "CosyVoice": {
        "dirs": ["CosyVoice", "cosyvoice"],
        "target": ("RESEARCH_ROOT", "repos", "CosyVoice"),
        "check": "cosyvoice/cli/cosyvoice.py",
        "commit_key": "CosyVoice",
    },
    "seamless_streaming": {
        "dirs": ["seamless_streaming", "seamless_communication"],
        "target": ("SEAMLESS_HOME", "code"),
        "check": "src/seamless_communication",
        "commit_key": "seamless_communication",
    },
    "simuls2st": {
        "dirs": ["simuls2st", "SimulS2ST-Omni"],
        "target": ("SIMUL_HOME", "repo"),
        "check": "demo/server.py",
        "commit_key": "SimulS2ST-Omni code",
    },
}


def target_for(spec: dict, paths: dict[str, Path]) -> Path:
    target = paths[spec["target"][0]]
    for part in spec["target"][1:]:
        target = target / part
    return target


def patch_applied(path: Path, patch: Path) -> bool:
    if not (path / ".git").exists():
        # Non-git: probe with reverse dry-run.
        res = subprocess.run(
            ["patch", "-p1", "-R", "--dry-run", "--batch", "-d", str(path)],
            input=patch.read_text(), text=True, capture_output=True,
        )
        return res.returncode == 0
    res = subprocess.run(
        ["git", "-C", str(path), "apply", "--reverse", "--check", str(patch)],
        capture_output=True, text=True,
    )
    return res.returncode == 0


def apply_cosy_patch(dest: Path, patch: Path, args: argparse.Namespace) -> bool:
    if not patch.is_file():
        print(f"[WARN] patch missing: {patch}", file=sys.stderr)
        return True
    if patch_applied(dest, patch):
        print(f"[present] CosyVoice local patch already applied in {dest}")
        return True
    print(f"[plan] apply {patch.name} to {dest}")
    if args.dry_run:
        return True
    if (dest / ".git").exists():
        res = subprocess.run(
            ["git", "-C", str(dest), "apply", str(patch)], capture_output=True, text=True
        )
    else:
        res = subprocess.run(
            ["patch", "-p1", "--batch", "-d", str(dest)],
            input=patch.read_text(), text=True, capture_output=True,
        )
    if res.returncode != 0:
        print(f"[FAIL] applying CosyVoice patch: {res.stderr.strip()[:300]}", file=sys.stderr)
        return False
    print("[done] applied CosyVoice local patch")
    return True


def copy_code_dir(src: Path, dest: Path, commit: str | None, args: argparse.Namespace) -> bool:
    print(f"[plan] copy code {src} -> {dest}")
    if args.dry_run:
        return True
    if dest.exists():
        if not args.force_code:
            print(f"[WARN] {dest} exists; use --force-code to replace", file=sys.stderr)
            return False
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        src,
        dest,
        ignore=shutil.ignore_patterns(".git", "build", ".venv", "__pycache__", "*.pyc"),
    )
    if commit:
        (dest / "SOURCE_COMMIT").write_text(commit + "\n")
    print(f"[done] code -> {dest}" + (f" (source commit {commit})" if commit else ""))
    return True


def prepare_code(args: argparse.Namespace, lock: dict, paths: dict[str, Path], selected: set[str]) -> bool:
    """Install external code from bundle/model/git or confirm it already exists."""
    code_by_id = {item["id"]: item for item in lock["external_code"]}
    wanted = []
    for cid, spec in CODE_SPECS.items():
        if cid in selected or (selected == {"all"}):
            wanted.append(cid)
    if not wanted:
        return True
    # Resolve code bundle dir (from --code-bundle or --code-model).
    bundle_dir: Path | None = None
    tmp: tempfile.TemporaryDirectory[str] | None = None
    try:
        if args.code_bundle:
            tmp = tempfile.TemporaryDirectory(prefix="simul-code-")
            bundle_dir = materialize(Path(args.code_bundle), Path(tmp.name))
        elif args.code_model:
            tmp = tempfile.TemporaryDirectory(prefix="simul-code-")
            snap = Path(tmp.name) / "code-model"
            print(f"[plan] ModelScope code bundle: {args.code_model}@{args.code_revision or 'master'} -> {snap}")
            if args.dry_run:
                print("[dry-run] would download code bundle from ModelScope and extract it")
                return True
            snapshot_download(args.code_model, args.code_revision, snap, None)
            lic = None
            for name in ("MODEL_LICENSE", "Confucius4-R2T2.MODEL_LICENSE", "Confucius4-R2T2.MODEL_LICENSE.txt"):
                candidate = next(snap.rglob(name), None)
                if candidate and candidate.is_file():
                    lic = candidate
                    break
            if lic is not None:
                target_lic = ROOT / "licenses" / "Confucius4-R2T2.MODEL_LICENSE"
                if not target_lic.exists():
                    shutil.copyfile(lic, target_lic)
                    print(f"[done] archived {target_lic.relative_to(ROOT)} from code bundle")
            configured = snap / args.code_file if args.code_file else None
            if configured and configured.is_file():
                bundle_dir = materialize(configured, Path(tmp.name))
            elif configured and configured.is_dir():
                bundle_dir = configured
            else:
                bundle_dir = snap
    except SystemExit:
        if tmp:
            tmp.cleanup()
        raise

    try:
        ok_all = True
        for cid in wanted:
            spec = CODE_SPECS[cid]
            dest = target_for(spec, paths)
            code_info = code_by_id.get(spec["commit_key"], {})
            commit = code_info.get("commit")
            if dest.is_dir() and (dest / spec["check"]).exists():
                print(f"[present] code {cid}: {dest}")
                if cid == "CosyVoice":
                    ok_all = apply_cosy_patch(dest, ROOT / "patches/cosyvoice/local.patch", args) and ok_all
                continue
            # Missing: need bundle/model/git.
            if bundle_dir is not None:
                src = locate_bundle_dir(bundle_dir, spec["dirs"])
                if src is None:
                    print(f"[FAIL] {cid}: directory not found in code bundle (expected one of {spec['dirs']})", file=sys.stderr)
                    ok_all = False
                    continue
                if not copy_code_dir(src, dest, commit, args):
                    ok_all = False
                    continue
                if cid == "CosyVoice":
                    ok_all = apply_cosy_patch(dest, ROOT / "patches/cosyvoice/local.patch", args) and ok_all
                continue
            if args.code_model and args.dry_run:
                continue
            if args.allow_git and code_info.get("repo"):
                print(f"[plan] git clone {code_info['repo']} -> {dest} @ {code_info.get('commit_short', commit)}")
                if args.dry_run:
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                res = subprocess.run(["git", "clone", "--no-checkout", code_info["repo"], str(dest)], capture_output=True, text=True)
                if res.returncode == 0 and commit:
                    res = subprocess.run(["git", "-C", str(dest), "checkout", commit], capture_output=True, text=True)
                if res.returncode != 0:
                    print(f"[FAIL] git clone/checkout {cid}: {res.stderr.strip()[:300]}", file=sys.stderr)
                    ok_all = False
                    continue
                if cid == "CosyVoice":
                    ok_all = apply_cosy_patch(dest, ROOT / "patches/cosyvoice/local.patch", args) and ok_all
                continue
            print(
                f"[FAIL] code {cid} missing at {dest}. On a ModelScope-only server, create a code bundle\n"
                f"       with scripts/pack_external_bundle.sh and pass --code-bundle /path/external-code.tar.gz,\n"
                f"       or upload it to an internal ModelScope repo and pass --code-model OWNER/REPO.\n"
                f"       (--allow-git would clone from {code_info.get('repo')}, which needs GitHub/GitCode access.)",
                file=sys.stderr,
            )
            ok_all = False
        if args.dry_run and bundle_dir is None and args.code_model:
            return True
        return ok_all
    finally:
        if tmp:
            tmp.cleanup()


def simul_weights_dir_from(root: Path, key_files: dict[str, str]) -> Path | None:
    for candidate in (root / "cache" / "weights", root / "weights", root):
        if candidate.is_dir() and all((candidate / rel).is_file() for rel in key_files):
            return candidate
    return None


def prepare_simul(args: argparse.Namespace, lock: dict, paths: dict[str, Path]) -> bool:
    item = next(m for m in lock["external_models"] if m["id"] == "SimulS2ST-Omni weights")
    dest = resolve_dest(item["destination"], paths)
    key_files = item["key_files"]
    if args.skip_simul:
        print("[skip] SimulS2ST-Omni weights skipped (--skip-simul); preflight --level all will FAIL until staged")
        return True
    if find_existing_keys(dest, key_files) and not args.force:
        if args.no_verify:
            print(f"[present] SimulS2ST-Omni weights: {dest} (verification skipped)")
            return True
        ok, checked, bad = verify_key_files(dest, key_files)
        if ok:
            print(f"[present] SimulS2ST-Omni weights: {dest} ({checked} files match lock)")
            return True
        print(f"[refresh] SimulS2ST-Omni weights: {len(bad)} mismatched/missing files; will reinstall")
    if args.simul_hf and not args.simul_bundle and not args.simul_model:
        repo = args.simul_hf_repo or item.get("hf_repo") or "HA-SA-ki/SimulS2ST-Omni"
        revision = args.simul_revision or item.get("hf_revision")
        endpoint = args.simul_hf_endpoint
        print(f"[plan] SimulS2ST-Omni weights from {endpoint}/{repo}@{revision} -> {dest}")
        if args.dry_run:
            return True
        try:
            from huggingface_hub import snapshot_download as _hf_snapshot_download
        except ImportError:
            print(
                "[FAIL] huggingface_hub not installed. Install it from your internal PyPI/offline wheels,\n"
                "       or use --simul-bundle / --simul-model instead.",
                file=sys.stderr,
            )
            return False
        dest.mkdir(parents=True, exist_ok=True)
        try:
            _hf_snapshot_download(
                repo_id=repo,
                revision=revision,
                local_dir=str(dest),
                endpoint=endpoint,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] hf-mirror download failed: {exc}", file=sys.stderr)
            print(
                "       hf-mirror is a third-party mirror; verify target network/proxy, or use --simul-bundle.\n"
                "       Resume is supported by huggingface_hub; re-run after fixing the network.",
                file=sys.stderr,
            )
            return False
        ok, checked, bad = verify_key_files(dest, key_files)
        if not ok:
            print(f"[FAIL] SimulS2ST-Omni verification failed: {bad[:5]}", file=sys.stderr)
            return False
        print(f"[done] SimulS2ST-Omni weights -> {dest} ({checked} files verified, revision {str(revision)[:12]})")
        return True
    if not (args.simul_bundle or args.simul_model):
        print(
            "[FAIL] SimulS2ST-Omni weights are NOT on ModelScope (HA-SA-ki/SimulS2ST-Omni is HuggingFace-only).\n"
            "       Supply one of:\n"
            "         --simul-hf                                  (download from hf-mirror, pinned HF revision)\n"
            "         --simul-bundle /path/simul-weights.tar.gz   (made by scripts/pack_external_bundle.sh)\n"
            "         --simul-model OWNER/REPO                    (internal ModelScope mirror; optional --simul-file)\n"
            "       or re-run with --skip-simul to intentionally omit Simul (preflight --level all will then fail).",
            file=sys.stderr,
        )
        return False
    print(f"[plan] SimulS2ST-Omni weights -> {dest}")
    if args.dry_run:
        return True
    tmp = tempfile.TemporaryDirectory(prefix="simul-weights-")
    try:
        src_root = Path(tmp.name)
        if args.simul_bundle:
            bundle = materialize(Path(args.simul_bundle), src_root / "bundle")
            wdir = simul_weights_dir_from(bundle, key_files)
            if wdir is None:
                print("[FAIL] Simul bundle does not contain cache/weights or weight files", file=sys.stderr)
                return False
            source = wdir
        else:
            snap = src_root / "model"
            snapshot_download(args.simul_model, args.simul_revision, snap, None)
            if args.simul_file:
                f = snap / args.simul_file
                if f.is_file():
                    bundle = materialize(f, src_root / "file")
                elif f.is_dir():
                    bundle = f
                else:
                    print(f"[FAIL] --simul-file not found in ModelScope repo: {args.simul_file}", file=sys.stderr)
                    return False
            else:
                bundle = snap
            wdir = simul_weights_dir_from(bundle, key_files)
            if wdir is None:
                print("[FAIL] Simul model repo does not contain cache/weights or the expected weight files", file=sys.stderr)
                return False
            source = wdir
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, dest, dirs_exist_ok=True)
        # Ensure license/manifest/readme accompany the weights when present.
        for name in ("LICENSE", "README.md", "MANIFEST.sha256"):
            src_file = source / name
            if src_file.is_file():
                shutil.copyfile(src_file, dest / name)
    finally:
        tmp.cleanup()
    ok, checked, bad = verify_key_files(dest, key_files)
    if not ok:
        print(f"[FAIL] SimulS2ST-Omni verification failed: {bad[:5]}", file=sys.stderr)
        return False
    print(f"[done] SimulS2ST-Omni weights -> {dest} ({checked} files verified)")
    return True


def list_sources(lock: dict) -> None:
    print("Weights / code sources and ModelScope availability")
    print("=" * 88)
    print("Project models (download: .venv/bin/python scripts/download_models.py all):")
    for item in lock["project_models"]:
        print(f"  - {item['id']:<36} ModelScope {item['repo']} @ {item['revision'][:12]}  [{item['license']}]")
    print("\nExternal weights (scripts/prepare_external.py):")
    for item in lock["external_models"]:
        avail = "ModelScope" if item.get("modelscope_available") else "NOT on ModelScope"
        rev = item.get("revision") or "-"
        hf = item.get("hf_revision")
        revs = f"ms={rev[:12]}" if item.get("modelscope_available") else f"hf={str(hf)[:12]}"
        print(f"  - {item['id']:<28} {avail:<18} {item.get('repo') or item.get('upstream_hf')} @ {revs}  [{item['license']}]")
    print("\nExternal code (NOT on ModelScope; use code bundle / internal ModelScope mirror):")
    for item in lock["external_code"]:
        print(f"  - {item['id']:<28} {item['repo']} @ {item.get('commit_short')}  [{item['license']}]")
    print("\nModelScope-only notes:")
    for key, entries in lock["modelscope_only_summary"].items():
        print(f"  {key}:")
        for entry in entries:
            print(f"    - {entry}")
    print("\nLicense archive: licenses/ ; index: THIRD_PARTY_LICENSES.md ; details: docs/model-sources.md")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Prepare external workspaces/weights (ModelScope-first; see docstring).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--only", default="all", help="all|weights|code|cosy|confucius|seamless|simul|audio-cpp (comma-separated)")
    parser.add_argument("--research-root", default=str(env_path("SIMUL_RESEARCH_ROOT", HOME / "Audio" / "cascade-research")))
    parser.add_argument("--audio-cpp-src", default=str(env_path("SIMUL_AUDIO_CPP_HOME", HOME / "Audio" / "audio.cpp")))
    parser.add_argument("--seamless-home", default=str(env_path("SIMUL_SEAMLESS_HOME", HOME / "Audio" / "e2e-repro" / "seamless_streaming")))
    parser.add_argument("--simul-home", default=str(env_path("SIMUL_SIMUL_HOME", HOME / "Audio" / "e2e-repro" / "simuls2st")))
    parser.add_argument("--code-bundle", help="offline code tar.gz/dir (audio.cpp, CosyVoice, seamless_streaming, simuls2st)")
    parser.add_argument("--code-model", help="internal ModelScope repo holding the code bundle")
    parser.add_argument("--code-file", default="external-code.tar.gz", help="bundle filename inside --code-model")
    parser.add_argument("--code-revision", default=None)
    parser.add_argument("--simul-hf", action="store_true", help="download SimulS2ST-Omni weights via hf-mirror (pinned HF revision)")
    parser.add_argument("--simul-hf-endpoint", default="https://hf-mirror.com", help="HF endpoint (default hf-mirror)")
    parser.add_argument("--simul-hf-repo", default=None, help="override HF repo id (default HA-SA-ki/SimulS2ST-Omni)")
    parser.add_argument("--simul-bundle", help="offline SimulS2ST-Omni weights tar.gz/dir")
    parser.add_argument("--simul-model", help="internal ModelScope repo holding Simul weights/bundle")
    parser.add_argument("--simul-file", default=None, help="optional weight bundle filename inside --simul-model")
    parser.add_argument("--simul-revision", default=None)
    parser.add_argument("--allow-git", action="store_true", help="allow git clone from GitHub/GitCode if code missing (not ModelScope-only)")
    parser.add_argument("--skip-simul", action="store_true")
    parser.add_argument("--force", action="store_true", help="re-download/overwrite existing weights")
    parser.add_argument("--force-code", action="store_true", help="replace existing code dirs from bundle")
    parser.add_argument("--no-verify", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--list-sources", action="store_true")
    args = parser.parse_args()

    lock = load_lock()
    if args.list_sources:
        list_sources(lock)
        return 0
    paths = resolve_paths(args)
    tokens = [t.strip() for t in args.only.split(",") if t.strip()]
    if not tokens or "all" in tokens:
        model_ids = {m["id"] for m in lock["external_models"]}
        code_ids = set(CODE_SPECS)
    else:
        valid = {"weights", "code", "cosy", "confucius", "seamless", "simul", "audio-cpp"}
        unknown = set(tokens) - valid
        if unknown:
            print(f"unknown --only entries: {sorted(unknown)}", file=sys.stderr)
            return 2
        model_ids: set[str] = set()
        code_ids: set[str] = set()
        if "weights" in tokens:
            model_ids |= {m["id"] for m in lock["external_models"]}
        if "code" in tokens:
            code_ids |= set(CODE_SPECS)
        if "cosy" in tokens:
            model_ids.add("CosyVoice3-0.5B")
            code_ids.add("CosyVoice")
        if "confucius" in tokens:
            model_ids.add("Confucius4-R2T2")
            code_ids.add("audio.cpp")
        if "seamless" in tokens:
            model_ids.add("SeamlessStreaming")
            code_ids.add("seamless_streaming")
        if "simul" in tokens:
            model_ids.add("SimulS2ST-Omni weights")
            code_ids.add("simuls2st")
        if "audio-cpp" in tokens:
            code_ids.add("audio.cpp")

    print(f"Project: {ROOT}")
    print(f"Mode: {'dry-run' if args.dry_run else 'apply'} | only={args.only}")
    ok = True
    for item in lock["external_models"]:
        if item["id"] not in model_ids:
            continue
        if item["id"] == "SimulS2ST-Omni weights":
            ok = prepare_simul(args, lock, paths) and ok
        else:
            dest = resolve_dest(item["destination"], paths)
            ok = download_model(item, dest, args, item["id"]) and ok
    ok = prepare_code(args, lock, paths, code_ids) and ok
    if not args.dry_run and not args.no_verify and not args.skip_simul:
        item = next(m for m in lock["external_models"] if m["id"] == "SimulS2ST-Omni weights")
        dest = resolve_dest(item["destination"], paths)
        if dest.is_dir() and all((dest / rel).is_file() for rel in item["key_files"]):
            verified, count, bad = verify_key_files(dest, item["key_files"])
            print(f"[{'present' if verified else 'WARN'}] SimulS2ST-Omni weights: {count} files checked" + (f"; bad={bad[:2]}" if bad else ""))
    if not args.dry_run:
        print("\nNext steps:")
        print("  - Python envs for Cosy/Seamless/Simul are NOT created here (pip deps are not on ModelScope).")
        print("    Pre-stage tarballs/offline wheels or use an internal PyPI mirror; then run:")
        print("    ./scripts/preflight_check.sh --level all")
        print("  - Build audio.cpp: ./scripts/build_audiocpp.sh")
        print("  - Missing official Confucius MODEL_LICENSE? see licenses/Confucius4-R2T2.MODEL_LICENSE.MISSING.md")
    if not ok:
        print("\nRESULT: FAIL — one or more assets could not be prepared.", file=sys.stderr)
        return 1
    print("\nRESULT: OK" + (" (dry-run)" if args.dry_run else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

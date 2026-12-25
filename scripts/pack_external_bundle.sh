#!/usr/bin/env bash
# Package the non-ModelScope assets for a ModelScope-only target server:
#   - external-code.tar.gz   audio.cpp / CosyVoice / seamless_streaming / simuls2st code
#   - simul-weights.tar.gz   SimulS2ST-Omni weights (HF-only; ~18GB)
# The output directory can be copied to the target, or its files uploaded to an
# internal ModelScope repo (then use prepare_external.py --code-model/--simul-model).
#
# Usage:
#   scripts/pack_external_bundle.sh                 # both bundles -> dist/external-bundle/
#   scripts/pack_external_bundle.sh --code-only     # code bundle only (~300MB tar; fast)
#   scripts/pack_external_bundle.sh --weights-only  # Simul weights only (~18GB; slow)
#   scripts/pack_external_bundle.sh --dry-run
#
# ModelScope-downloadable weights (CosyVoice3, Confucius4-R2T2, SeamlessStreaming,
# Qwen3, Hy-MT2) are NOT packed; prepare_external.py/download_models.py fetch
# those directly from ModelScope with pinned revisions.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${SIMUL_EXTERNAL_BUNDLE_DIR:-$PROJECT/dist/external-bundle}"
RESEARCH_ROOT="${SIMUL_RESEARCH_ROOT:-$HOME/Audio/cascade-research}"
AUDIO_CPP_SRC="${SIMUL_AUDIO_CPP_HOME:-$HOME/Audio/audio.cpp}"
SEAMLESS_HOME="${SIMUL_SEAMLESS_HOME:-$HOME/Audio/e2e-repro/seamless_streaming}"
SIMUL_HOME="${SIMUL_SIMUL_HOME:-$HOME/Audio/e2e-repro/simuls2st}"
MODEL_LICENSE="${SIMUL_CONFUCIUS_MODEL_LICENSE:-$PROJECT/licenses/Confucius4-R2T2.MODEL_LICENSE}"
PACK_CODE=1
PACK_WEIGHTS=1
ALLOW_MISSING_SIMUL=0
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --out-dir) OUT_DIR="${2:?--out-dir needs a path}"; shift 2 ;;
    --code-only) PACK_WEIGHTS=0; shift ;;
    --weights-only) PACK_CODE=0; shift ;;
    --allow-missing-simul) ALLOW_MISSING_SIMUL=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
if [[ "$PACK_CODE" == "0" && "$PACK_WEIGHTS" == "0" ]]; then echo "nothing to pack" >&2; exit 2; fi

echo "Output:        $OUT_DIR"
echo "audio.cpp:     $AUDIO_CPP_SRC"
echo "CosyVoice:     $RESEARCH_ROOT/repos/CosyVoice"
echo "Seamless code: $SEAMLESS_HOME/code"
echo "Simul code:    $SIMUL_HOME/repo"
echo "Simul weights: $SIMUL_HOME/cache/weights"
echo "Model license: $MODEL_LICENSE"

# Use pigz when available (18GB Simul weights compress much faster in parallel).
if command -v pigz >/dev/null 2>&1; then
  TAR_COMPRESS=("--use-compress-program=pigz -p ${PIGZ_THREADS:-$(nproc)}")
  COMPRESS_DESC="pigz -p ${PIGZ_THREADS:-$(nproc)}"
else
  TAR_COMPRESS=("-z")
  COMPRESS_DESC="gzip"
fi
echo "Compressor:    $COMPRESS_DESC"

run() {
  if [[ "$DRY_RUN" == "1" ]]; then printf '  [dry-run] %s\n' "$*"; else "$@"; fi
}

pack_weights() {
  local weights="$SIMUL_HOME/cache/weights"
  if [[ ! -d "$weights" || ! -f "$weights/MANIFEST.sha256" ]]; then
    if [[ "$ALLOW_MISSING_SIMUL" == "1" ]]; then
      echo "[WARN] Simul weights not found at $weights; skipping (--allow-missing-simul)" >&2
      return 0
    fi
    echo "ERROR: Simul weights not found at $weights (needed because they are not on ModelScope)." >&2
    echo "       Run with --code-only or --allow-missing-simul if you intentionally omit Simul." >&2
    exit 1
  fi
  local out="$OUT_DIR/simul-weights.tar.gz"
  echo "[weights] $weights -> $out (exclude .cache)"
  if [[ "$DRY_RUN" == "1" ]]; then
    echo "  [dry-run] tar ${TAR_COMPRESS[*]} -C $weights --exclude=.cache -cf $out ."
    return 0
  fi
  run mkdir -p "$OUT_DIR"
  tar "${TAR_COMPRESS[@]}" -C "$weights" --exclude=.cache -cf "$out" .
  sha256sum "$out" | tee "$out.sha256"
  ls -lh "$out"
}

pack_code() {
  local required=(
    "$AUDIO_CPP_SRC/CMakeLists.txt"
    "$RESEARCH_ROOT/repos/CosyVoice/cosyvoice/cli/cosyvoice.py"
    "$SEAMLESS_HOME/code/src/seamless_communication"
    "$SIMUL_HOME/repo/demo/server.py"
  )
  for path in "${required[@]}"; do
    if [[ ! -e "$path" ]]; then
      echo "ERROR: required code missing: $path" >&2
      echo "       Prepare the workspaces first (see REPRODUCING.md / docs/model-sources.md)." >&2
      exit 1
    fi
  done
  local out="$OUT_DIR/external-code.tar.gz"
  echo "[code] packaging audio.cpp, CosyVoice, seamless_streaming, simuls2st -> $out"
  if [[ "$DRY_RUN" == "1" ]]; then
    echo "  [dry-run] stage code into temp dir, add MANIFEST.json, tar ${TAR_COMPRESS[*]} -cf $out"
    if [[ -f "$MODEL_LICENSE" ]]; then echo "  [dry-run] include Confucius4-R2T2.MODEL_LICENSE"; else echo "  [dry-run] WARN: $MODEL_LICENSE missing (official Confucius model license not archived yet)"; fi
    return 0
  fi
  run mkdir -p "$OUT_DIR"
  local stage
  stage="$(mktemp -d "${TMPDIR:-/tmp}/simul-code-stage.XXXXXX")"
  trap 'rm -rf "$stage"' RETURN
  # Stage each workspace, excluding build artifacts, VCS metadata and venvs.
  mkdir -p "$stage/audio.cpp" "$stage/CosyVoice" "$stage/seamless_streaming" "$stage/simuls2st"
  tar -C "$AUDIO_CPP_SRC" --exclude=./build --exclude=./.git --exclude=./.venv -cf - . | tar -C "$stage/audio.cpp" -xf -
  tar -C "$RESEARCH_ROOT/repos/CosyVoice" --exclude=./.git --exclude=./.venv -cf - . | tar -C "$stage/CosyVoice" -xf -
  tar -C "$SEAMLESS_HOME/code" --exclude=./.git --exclude=./.venv --exclude='*/__pycache__' -cf - . | tar -C "$stage/seamless_streaming" -xf -
  tar -C "$SIMUL_HOME/repo" --exclude=./.git --exclude=./.venv --exclude=./external/SimulEval -cf - . | tar -C "$stage/simuls2st" -xf -
  if [[ -f "$MODEL_LICENSE" ]]; then
    cp "$MODEL_LICENSE" "$stage/Confucius4-R2T2.MODEL_LICENSE"
  else
    echo "WARNING: official Confucius MODEL_LICENSE not found at $MODEL_LICENSE; bundle will omit it." >&2
  fi
  "$PROJECT/.venv/bin/python" - "$PROJECT" "$stage/MANIFEST.json" "$stage" <<'PYMAN'
import json, sys
from pathlib import Path
project=Path(sys.argv[1]); out=Path(sys.argv[2]); stage=Path(sys.argv[3])
lock=json.loads((project/'config/model_revisions.json').read_text())
manifest={
    'created_by': 'scripts/pack_external_bundle.sh',
    'note': 'Code snapshot for ModelScope-only target servers; code repos are not hosted on ModelScope.',
    'external_code': lock['external_code'],
    'contents': sorted(p.name for p in stage.iterdir()),
}
out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n')
PYMAN
  tar "${TAR_COMPRESS[@]}" -C "$stage" -cf "$out" .
  rm -rf "$stage"
  trap - RETURN
  sha256sum "$out" | tee "$out.sha256"
  ls -lh "$out"
}

if [[ "$PACK_CODE" == "1" ]]; then pack_code; fi
if [[ "$PACK_WEIGHTS" == "1" ]]; then pack_weights; fi
echo "Done. Next (target server):"
echo "  # copy dist/external-bundle/* to target (or upload to an internal ModelScope repo)"
echo "  .venv/bin/python scripts/prepare_external.py --code-bundle /path/external-code.tar.gz --simul-bundle /path/simul-weights.tar.gz"
echo "  # or, if uploaded to an internal ModelScope repo:"
echo "  .venv/bin/python scripts/prepare_external.py --code-model ORG/REPO --simul-model ORG/REPO --simul-file simul-weights.tar.gz"

#!/usr/bin/env bash
# Reproducibility self-check for a new machine / colleague.
#
# Levels:
#   --level code        repo + Python + basic deps (works on any dev machine/CI; no GPU/models)
#   --level cascade     single-GPU standard cascade + P1 portal (default; 24GB GPU, models, audio.cpp)
#   --level all         cascade + all five modes (Cosy/Confucius/Seamless/Simul external workspaces)
#   --level multi-gpu   all + at least 3 GPUs for real multi-GPU acceptance (8x4090 target)
#
# Options:
#   --strict        treat warnings as failure
#   --run-tests     also run the Python unit tests (needs model-free code + deps)
#   --no-color      plain output
#
# Exit: 0 = no FAIL (and no WARN with --strict); 1 = FAIL; 2 = bad usage.
# It never prints token values.  See REPRODUCING.md and docs/deployment.md §9.
set -uo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LEVEL="cascade"
STRICT=0
RUN_TESTS=0
PASS=0
WARN=0
FAIL=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --level) LEVEL="${2:?--level needs code|cascade|all|multi-gpu}"; shift 2 ;;
    --strict) STRICT=1; shift ;;
    --run-tests) RUN_TESTS=1; shift ;;
    --no-color) shift ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
case "$LEVEL" in code|cascade|all|multi-gpu) ;; *) echo "--level must be code|cascade|all|multi-gpu" >&2; exit 2 ;; esac

ok() { printf '  [PASS] %s\n' "$*"; PASS=$((PASS + 1)); }
warn() { printf '  [WARN] %s\n' "$*"; WARN=$((WARN + 1)); }
fail() { printf '  [FAIL] %s\n' "$*"; FAIL=$((FAIL + 1)); }
info() { printf '  [INFO] %s\n' "$*"; }
section() { printf '\n== %s ==\n' "$*"; }
have() { command -v "$1" >/dev/null 2>&1; }
relpath() { case "$1" in "$PROJECT"/*) printf '%s' "${1#"$PROJECT"/}";; *) printf '%s' "$1";; esac; }

MODELS="$PROJECT/models"
AUDIO_CPP_SRC="${SIMUL_AUDIO_CPP_HOME:-$HOME/Audio/audio.cpp}"
AUDIO_CPP_BIN="${SIMUL_AUDIOCPP_BIN:-$AUDIO_CPP_SRC/build/cuda-rel/bin/audiocpp_server}"
RESEARCH_ROOT="${SIMUL_RESEARCH_ROOT:-$HOME/Audio/cascade-research}"
STREAM_WEIGHTS="${SIMUL_STREAM_ASR_MODEL_PATH:-$RESEARCH_ROOT/weights/Confucius4-R2T2}"
SEAMLESS_HOME="${SIMUL_SEAMLESS_HOME:-$HOME/Audio/e2e-repro/seamless_streaming}"
SIMUL_HOME="${SIMUL_SIMUL_HOME:-$HOME/Audio/e2e-repro/simuls2st}"
EVAL_DATA="${SIMUL_EVAL_DATA_ROOT:-$PROJECT/data/eval}"
ENV_FILE="${SIMUL_ENV_FILE:-$HOME/.config/simul-interpreter.env}"

# Verify without the script deciding to source the env file.
ENV_TOKEN_SET=""
if [[ -f "$ENV_FILE" ]] && grep -qE '^[[:space:]]*(export[[:space:]]+)?SIMUL_ACCESS_TOKEN=.+' "$ENV_FILE" 2>/dev/null; then
  ENV_TOKEN_SET=1
fi
if [[ -n "${SIMUL_ACCESS_TOKEN:-}" ]]; then ENV_TOKEN_SET=1; fi

# Pick an interpreter: explicit PYTHON > project venv (for runtime levels) > python3.
if [[ -n "${PYTHON:-}" ]]; then PY="$PYTHON"
elif [[ "$LEVEL" != "code" && -x "$PROJECT/.venv/bin/python" ]]; then PY="$PROJECT/.venv/bin/python"
elif [[ -x "$PROJECT/.venv/bin/python" ]]; then PY="$PROJECT/.venv/bin/python"
else PY="$(command -v python3 || true)"; fi

echo "Project: $PROJECT"
echo "Level:   $LEVEL"
echo "Python:  ${PY:-<missing>}"

# ---------------------------------------------------------------- common
section "Repository and interpreter"
if [[ -d "$PROJECT" && -f "$PROJECT/app/portal.py" && -f "$PROJECT/app/main.py" ]]; then
  ok "project tree present ($(relpath "$PROJECT/app/portal.py"))"
else
  fail "not a simul-interpreter checkout: $PROJECT"
fi
if have git && git -C "$PROJECT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  ok "git checkout: $(git -C "$PROJECT" rev-parse --short HEAD 2>/dev/null || echo unknown) $(git -C "$PROJECT" branch --show-current 2>/dev/null || true)"
else
  warn "no git metadata (tarball checkout?); version identification is limited"
fi
if [[ -n "$PY" ]]; then
  py_ver="$("$PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null || true)"
  if [[ -n "$py_ver" ]]; then
    if "$PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
      ok "Python $py_ver >= 3.12"
    else
      fail "Python $py_ver < 3.12 (project requires >= 3.12)"
    fi
  else
    fail "Python interpreter unusable: $PY"
  fi
else
  fail "python3 not found"
fi

if [[ "$LEVEL" == "code" ]]; then
  section "Code-level checks (no GPU/models required)"
  if [[ -f "$PROJECT/requirements-ci.txt" && -f "$PROJECT/requirements-dev.txt" ]]; then
    ok "requirements-ci.txt / requirements-dev.txt present"
  else
    fail "requirements files missing"
  fi
  if have node; then ok "node $(node --version 2>/dev/null) available for JS syntax checks"; else warn "node not found (only needed for JS syntax checks)"; fi
  missing_imports=""
  for mod in fastapi httpx websockets silero_vad; do
    "$PY" -c "import $mod" 2>/dev/null || missing_imports="$missing_imports $mod"
  done
  if [[ -z "$missing_imports" ]]; then
    ok "core Python imports available ($PY)"
  else
    warn "missing Python imports:$missing_imports (install: pip install -r requirements-ci.txt; CI runs this in a fresh env)"
  fi
  # Guard against regressions of the portability fixes (portable stream config and
  # no personal /home paths in config/code/research scripts; historical docs are exempt).
  if "$PY" - "$PROJECT/config/audiocpp-stream-asr.json" <<'PYCHECK' 2>/dev/null
import json, sys
from pathlib import Path
cfg = Path(sys.argv[1])
data = json.loads(cfg.read_text())
model = data["models"][0]["path"]
if model.startswith(("/home/", "~")):
    raise SystemExit(1)
raw = Path(model)
resolved = raw if raw.is_absolute() else (cfg.parent / raw).resolve()
if "cascade-research/weights/Confucius4-R2T2" not in str(resolved):
    raise SystemExit(1)
PYCHECK
  then
    ok "config/audiocpp-stream-asr.json model path is portable (relative to config/)"
  else
    fail "config/audiocpp-stream-asr.json contains a personal absolute path; use a relative path (see REPRODUCING.md)"
  fi
  personal_hits="$(grep -RIn '/home/' "$PROJECT/config" "$PROJECT/scripts" --include='*.py' --include='*.sh' --include='*.json' --exclude='preflight_check.sh' 2>/dev/null | head -3 || true)"
  if [[ -z "$personal_hits" ]]; then
    ok "no personal /home paths in config/, scripts/ (research scripts use env overrides)"
  else
    fail "personal /home paths remain in code/config: $(printf '%s' "$personal_hits" | head -1)"
  fi
  section "Model revisions and license archive"
  if "$PY" - "$PROJECT/config/model_revisions.json" <<'PYCHECK' 2>/dev/null
import json, sys
d=json.load(open(sys.argv[1]))
assert d.get("schema") == 1
assert len(d.get("project_models", [])) >= 6
assert len(d.get("external_models", [])) >= 4
assert all(m.get("revision") for m in d["project_models"])
PYCHECK
  then
    ok "config/model_revisions.json present and parseable (pinned revisions)"
    info "$("$PY" - "$PROJECT/config/model_revisions.json" <<'PYINFO'
import json, sys
d=json.load(open(sys.argv[1]))
print(f"project models={len(d['project_models'])}, external models={len(d['external_models'])}, code repos={len(d['external_code'])}")
PYINFO
)"
  else
    fail "config/model_revisions.json missing/invalid; model revisions are not pinned"
  fi
  if [[ -f "$PROJECT/THIRD_PARTY_LICENSES.md" && -f "$PROJECT/licenses/Apache-2.0.txt" ]]; then
    n="$(find "$PROJECT/licenses" -maxdepth 1 -type f | wc -l | tr -d ' ')"
    ok "license archive present: licenses/ ($n files) + THIRD_PARTY_LICENSES.md"
  else
    fail "license archive missing (licenses/ or THIRD_PARTY_LICENSES.md)"
  fi
  if [[ -f "$PROJECT/licenses/Confucius4-R2T2.MODEL_LICENSE" ]]; then
    ok "official Confucius4-R2T2 MODEL_LICENSE archived"
  else
    warn "official Confucius4-R2T2 MODEL_LICENSE not archived (not hosted on ModelScope; see licenses/Confucius4-R2T2.MODEL_LICENSE.MISSING.md)"
  fi
  if [[ -f "$PROJECT/licenses/Confucius4-R2T2.MODEL_LICENSE.MISSING.md" ]]; then
    ok "Confucius MODEL_LICENSE missing-status documented"
  fi
  info "Sources/ModelScope-only plan: docs/model-sources.md; external prep: scripts/prepare_external.py --list-sources"
  info "Full runtime/asset checks: ./scripts/preflight_check.sh --level cascade|all|multi-gpu"
  if [[ "$RUN_TESTS" == "1" ]]; then
    section "Unit tests"
    if (cd "$PROJECT" && "$PY" -m unittest discover -s tests >/tmp/simul-preflight-tests.log 2>&1); then
      ok "unit tests passed: $(grep -E '^Ran ' /tmp/simul-preflight-tests.log | tail -1)"
    else
      fail "unit tests failed; see /tmp/simul-preflight-tests.log"
      tail -5 /tmp/simul-preflight-tests.log | sed 's/^/    /'
    fi
  fi
else
  # ---------------------------------------------------------------- GPU
  section "GPU / CUDA / build tools"
  if have nvidia-smi; then
    gpu_lines="$(nvidia-smi --query-gpu=name,memory.total,compute_cap --format=csv,noheader 2>/dev/null || true)"
    gpu_count="$(printf '%s\n' "$gpu_lines" | grep -c . || true)"
    if [[ "$gpu_count" -ge 1 ]]; then
      info "detected $gpu_count GPU(s):"
      while IFS= read -r line; do [[ -n "$line" ]] && info "  $line"; done <<< "$gpu_lines"
      # Require at least one >= 23GB card for the 24GB profiles.
      good=0; small=0
      while IFS= read -r line; do
        [[ -z "$line" ]] && continue
        mem_mib="$(printf '%s' "$line" | awk -F, '{gsub(/[^0-9]/,"",$2); print $2}')"
        if [[ "$mem_mib" -ge 23000 ]]; then good=$((good + 1)); elif [[ "$mem_mib" -ge 20000 ]]; then small=$((small + 1)); fi
      done <<< "$gpu_lines"
      if [[ "$good" -ge 1 ]]; then
        ok "at least one >=23GB GPU (24GB-class profiles)"
      elif [[ "$small" -ge 1 ]]; then
        warn "only 20-23GB GPUs detected; 24GB profiles may OOM"
      else
        fail "no >=20GB GPU detected; cascade/stream/Cosy/Simul profiles need a 24GB-class card"
      fi
      if [[ "$LEVEL" == "multi-gpu" ]]; then
        if [[ "$gpu_count" -ge 3 ]]; then
          ok "multi-GPU target: $gpu_count GPUs detected (3-card minimum met)"
          [[ "$gpu_count" -ge 8 ]] && ok "8 GPUs detected" || warn "only $gpu_count GPUs; 8-card target not met (3-card strategy still applies)"
        else
          fail "multi-gpu level needs >=3 GPUs; detected $gpu_count. Use --level cascade/all for single-GPU verification."
        fi
      fi
    else
      fail "nvidia-smi returned no GPU; runtime levels need an NVIDIA GPU"
    fi
  else
    fail "nvidia-smi not found; install the NVIDIA driver (runtime levels need a GPU)"
  fi
  if have nvcc || [[ -x /usr/local/cuda-12.8/bin/nvcc ]]; then ok "CUDA toolkit/nvcc present"; else warn "nvcc not found (needed only to rebuild audio.cpp; runtime binary may already exist)"; fi
  for tool in cmake ninja gcc-13 g++-13; do
    if have "$tool" || [[ -x "$HOME/.local/bin/$tool" ]] || [[ -x "$PROJECT/.venv/bin/$tool" ]]; then
      ok "build tool $tool present"
    else
      warn "build tool $tool not found (only needed to rebuild audio.cpp; see scripts/build_audiocpp.sh)"
    fi
  done

  # ---------------------------------------------------------------- venv/deps
  section "Python runtime environment ($PY)"
  if [[ -x "$PROJECT/.venv/bin/python" ]]; then
    ok ".venv present"
  else
    fail ".venv missing; run ./scripts/install_envs.sh (needs system CUDA PyTorch)"
  fi
  for mod in torch transformers qwen_asr qwen_tts silero_vad fastapi httpx websockets modelscope; do
    if "$PY" -c "import $mod" >/dev/null 2>&1; then ok "import $mod"; else fail "import $mod failed (run ./scripts/install_envs.sh)"; fi
  done
  if "$PY" -c 'import torch; raise SystemExit(0 if torch.cuda.is_available() else 1)' >/dev/null 2>&1; then
    info "torch $(PYTHONWARNINGS=ignore "$PY" -c 'import torch; print(torch.__version__)' 2>/dev/null) with CUDA available"
  else
    fail "torch.cuda.is_available() is false; install CUDA PyTorch (current verified: 2.7.1+cu128) and check the driver"
  fi
  if [[ -x "$PROJECT/.venv-mt/bin/python" ]]; then ok ".venv-mt present"; else warn ".venv-mt missing (only needed for transformers MT fallback; Ollama backend does not need it)"; fi

  # ---------------------------------------------------------------- models
  section "Project models ($MODELS)"
  check_model_dir() {
    local label="$1" dir="$2" required="$3"
    if [[ -d "$dir" ]] && find "$dir" -maxdepth 1 -type f \( -name '*.safetensors' -o -name '*.gguf' -o -name 'config.json' -o -name '*.yaml' \) -print -quit 2>/dev/null | grep -q .; then
      ok "model $label present: $(relpath "$dir")"
    elif [[ "$required" == "required" ]]; then
      fail "model $label missing: $dir"
    else
      warn "optional model $label missing: $dir"
    fi
  }
  check_model_dir "Qwen3-ASR-1.7B" "$MODELS/Qwen3-ASR-1.7B" required
  check_model_dir "Qwen3-TTS-0.6B" "$MODELS/Qwen3-TTS-12Hz-0.6B-CustomVoice" required
  if [[ -f "$MODELS/Hy-MT2-7B-GGUF/Hy-MT2-7B-Q4_K_M.gguf" ]]; then
    ok "Hy-MT2-7B GGUF present: $(relpath "$MODELS/Hy-MT2-7B-GGUF/Hy-MT2-7B-Q4_K_M.gguf")"
  else
    fail "Hy-MT2-7B GGUF missing: $MODELS/Hy-MT2-7B-GGUF/Hy-MT2-7B-Q4_K_M.gguf"
  fi
  check_model_dir "Qwen3-ASR-0.6B" "$MODELS/Qwen3-ASR-0.6B" optional
  check_model_dir "Qwen3-TTS-1.7B" "$MODELS/Qwen3-TTS-12Hz-1.7B-CustomVoice" optional
  check_model_dir "Hy-MT2-1.8B" "$MODELS/Hy-MT2-1.8B" optional
  if [[ -f "$MODELS/download_manifest.json" ]]; then
    info "models/download_manifest.json present (revision pinned: $("$PY" -c 'import json; d=json.load(open("'"$MODELS"'/download_manifest.json")); print(d.get("revision_pinned"))' 2>/dev/null || echo unknown))"
  else
    warn "models/download_manifest.json missing; rerun .venv/bin/python scripts/download_models.py all (records revision)"
  fi

  # ---------------------------------------------------------------- audio.cpp
  section "audio.cpp (optional TTS; required for streaming ASR)"
  if [[ -x "$AUDIO_CPP_BIN" ]]; then
    ok "audiocpp_server executable: $(relpath "$AUDIO_CPP_BIN")"
    info "sha256 $(sha256sum "$AUDIO_CPP_BIN" 2>/dev/null | awk '{print $1}')"
    if [[ -d "$AUDIO_CPP_SRC/.git" ]]; then
      c="$(git -C "$AUDIO_CPP_SRC" rev-parse --short HEAD 2>/dev/null || echo unknown)"
      if [[ "$c" == "11937ed" ]]; then ok "audio.cpp source commit 11937ed"; else warn "audio.cpp source commit $c (verified build used 11937ed)"; fi
    else
      info "audio.cpp source repo not present at $AUDIO_CPP_SRC (binary only is enough to run; rebuild needs source)"
    fi
  else
    if [[ "$LEVEL" == "cascade" ]]; then
      warn "audiocpp_server missing at $AUDIO_CPP_BIN; cascade falls back to Python TTS; streaming mode needs it"
    else
      fail "audiocpp_server missing at $AUDIO_CPP_BIN; build with ./scripts/build_audiocpp.sh"
    fi
  fi
  if "$PY" - "$PROJECT/config/audiocpp-stream-asr.json" <<'PYCHECK' 2>/dev/null
import json, sys
from pathlib import Path
cfg = Path(sys.argv[1])
data = json.loads(cfg.read_text())
model = data["models"][0]["path"]
raw = Path(model)
resolved = raw if raw.is_absolute() else (cfg.parent / raw).resolve()
if model.startswith(("/home/", "~")):
    raise SystemExit(2)
raise SystemExit(0 if resolved.exists() else 1)
PYCHECK
  then
    ok "config/audiocpp-stream-asr.json model path is portable and resolves"
  else
    rc=$?
    if [[ "$rc" == "2" ]]; then
      fail "config/audiocpp-stream-asr.json still contains a personal absolute path; use a relative path or SIMUL_STREAM_ASR_CONFIG"
    elif [[ "$rc" == "1" ]]; then
      warn "config/audiocpp-stream-asr.json model path does not resolve on this machine (edit relative path or set SIMUL_STREAM_ASR_MODEL_PATH / SIMUL_STREAM_ASR_CONFIG)"
    else
      warn "config/audiocpp-stream-asr.json could not be parsed"
    fi
  fi

  # ---------------------------------------------------------------- Ollama
  section "Ollama / MT backend"
  if have ollama; then
    ok "ollama CLI present: $(ollama --version 2>/dev/null | tail -1)"
    if timeout 10 ollama list 2>/dev/null | grep -q 'simul-hy-mt2-7b-q4'; then
      ok "Ollama model simul-hy-mt2-7b-q4 imported"
    elif [[ -f "$HOME/.local/share/simul-multi-gpu/ollama/models/manifests/registry.ollama.ai/library/simul-hy-mt2-7b-q4/latest" ]]; then
      ok "portal user-level Ollama model store has simul-hy-mt2-7b-q4 (imported on first start)"
    else
      warn "simul-hy-mt2-7b-q4 not imported; run ./scripts/install_ollama_mt.sh (legacy) or start the portal once with P2 (auto-import); fallback: SIMUL_MT_BACKEND=transformers + Hy-MT2-1.8B"
    fi
  else
    warn "ollama CLI not found; install Ollama and import simul-hy-mt2-7b-q4, or use SIMUL_MT_BACKEND=transformers with Hy-MT2-1.8B"
  fi

  # ---------------------------------------------------------------- external
  section "External workspaces ($([[ "$LEVEL" == "cascade" ]] && echo "optional for cascade" || echo "required for all/multi-gpu"))"
  ext_required="optional"; [[ "$LEVEL" == "all" || "$LEVEL" == "multi-gpu" ]] && ext_required="required"
  ext_check() {
    local label="$1" path="$2" kind="${3:-file}"
    local good=0
    if [[ "$kind" == "dir" ]]; then [[ -d "$path" ]] && good=1; else [[ -e "$path" ]] && good=1; fi
    if [[ "$good" == "1" ]]; then ok "$label present: $(relpath "$path")"
    elif [[ "$ext_required" == "required" ]]; then fail "$label missing: $path"
    else warn "$label missing (optional for cascade; needed for all modes): $path"; fi
  }
  ext_check "CosyVoice env" "$RESEARCH_ROOT/envs/cosyvoice/bin/python" file
  ext_check "CosyVoice weights" "$RESEARCH_ROOT/weights/Fun-CosyVoice3-0.5B-2512/cosyvoice3.yaml" file
  ext_check "CosyVoice repo" "$RESEARCH_ROOT/repos/CosyVoice/cosyvoice/cli/cosyvoice.py" file
  ext_check "CosyVoice local patch" "$PROJECT/patches/cosyvoice/local.patch" file
  ext_check "Confucius4-R2T2 weights" "$STREAM_WEIGHTS/model.safetensors" file
  ext_check "Seamless env" "$SEAMLESS_HOME/.venv/bin/uvicorn" file
  ext_check "Seamless weights" "$SEAMLESS_HOME/modelscope_weights" dir
  ext_check "SimulS2ST env" "$SIMUL_HOME/envs/inference/bin/python" file
  # Confucius needs the rebuilt audio.cpp family; we can only check the binary/weights here.
  if [[ "$ext_required" == "required" ]]; then
    info "streaming ASR requires audiocpp_server built with -DAUDIOCPP_MODELS=...,confucius4_r2t2 (scripts/build_audiocpp.sh); binary flags are not self-describing"
  fi

  # ---------------------------------------------------------------- config/data
  section "Configuration, data and services"
  if [[ -f "$ENV_FILE" ]]; then
    ok "env file present: $ENV_FILE"
    perm="$(stat -c '%a' "$ENV_FILE" 2>/dev/null || echo '')"
    if [[ -n "$perm" && "$perm" != "600" && "$perm" != "400" ]]; then warn "env file permissions are $perm (recommend chmod 600; it may contain tokens)"; else ok "env file permissions ${perm:-unknown}"; fi
    if [[ -n "$ENV_TOKEN_SET" ]]; then ok "SIMUL_ACCESS_TOKEN is set (value not printed)"; else warn "no SIMUL_ACCESS_TOKEN in env file/environment (fine for localhost; required for remote)"; fi
  else
    warn "env file missing: $ENV_FILE (local no-auth works; remote deployment needs tokens and Caddy)"
  fi
  for var in SIMUL_GPU_POOL SIMUL_GPU_POOL_FILE SIMUL_SHARED_INFRA; do
    if [[ -n "${!var:-}" ]]; then info "$var is set in this shell (value not printed)"; fi
  done
  if [[ -f "$PROJECT/scripts/fixtures/benchmark/cases.json" ]]; then
    n="$(find "$PROJECT/scripts/fixtures/benchmark" -maxdepth 1 -name '*.wav' | wc -l | tr -d ' ')"
    if [[ "$n" -ge 5 ]]; then ok "benchmark fixtures present ($n WAV + cases.json)"; else warn "benchmark fixtures incomplete ($n WAV)"; fi
  else
    warn "scripts/fixtures/benchmark/cases.json missing"
  fi
  if [[ -d "$EVAL_DATA" ]]; then ok "eval data present: $(relpath "$EVAL_DATA")"; else warn "eval data missing: $EVAL_DATA (needed to rerun FLEURS/FLORES/IFMTBench; see docs/deployment.md §9.6)"; fi

  section "Runtime services and ports"
  ready="$(curl -fsS --max-time 3 http://127.0.0.1:8765/api/ready 2>/dev/null || true)"
  if [[ -n "$ready" ]]; then
    ok "portal/legacy service responds at http://127.0.0.1:8765/api/ready"
    info "/api/health and acceptance: ./scripts/acceptance_check.sh"
  elif (exec 3<>/dev/tcp/127.0.0.1/8765) 2>/dev/null; then
    warn "port 8765 is in use, but /api/ready did not answer; inspect the running service"
  else
    info "port 8765 is free; start with ./scripts/use_multi_gpu_stack.sh (portal) or ./scripts/install_services.sh + ./scripts/use_cascade_stack.sh"
  fi
  if [[ -n "$ready" ]]; then
    info "runtime bundle states (via /api/health):"
    "$PY" - <<'PYH' 2>/dev/null | sed 's/^/    /'
import json, urllib.request
try:
    d=json.load(urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3))
    if isinstance(d.get('bundles'), dict):
        print(', '.join(f"{k}={v.get('state')}" for k,v in d['bundles'].items()))
    else:
        print('ready=', d.get('ready'), 'mode=', d.get('mode'))
except Exception as exc:
    print('unavailable:', exc)
PYH
  fi

  if [[ "$RUN_TESTS" == "1" ]]; then
    section "Unit tests"
    if (cd "$PROJECT" && "$PY" -m unittest discover -s tests >/tmp/simul-preflight-tests.log 2>&1); then
      ok "unit tests passed: $(grep -E '^Ran ' /tmp/simul-preflight-tests.log | tail -1)"
    else
      fail "unit tests failed; see /tmp/simul-preflight-tests.log"
      tail -5 /tmp/simul-preflight-tests.log | sed 's/^/    /'
    fi
  fi
fi

section "Summary"
echo "  level=$LEVEL  pass=$PASS  warn=$WARN  fail=$FAIL"
if [[ "$FAIL" -gt 0 ]]; then
  echo "  RESULT: FAIL — fix the failing items above (see REPRODUCING.md / docs/deployment.md §9)."
  exit 1
fi
if [[ "$STRICT" == "1" && "$WARN" -gt 0 ]]; then
  echo "  RESULT: FAIL (--strict: warnings present)."
  exit 1
fi
if [[ "$WARN" -gt 0 ]]; then
  echo "  RESULT: PASS with warnings — review the warnings (optional assets/modes or rebuild tooling)."
else
  echo "  RESULT: PASS."
fi
exit 0

#!/usr/bin/env bash
# Recreate the two virtual environments used by the app.
#
# This machine already has a CUDA-enabled PyTorch and the audio stack in the
# system/user Python environment.  The venvs deliberately reuse them through
# system-site-packages because the project pins two conflicting Transformers
# versions (4.57 for Qwen3-ASR/TTS and 5.6 for Hy-MT2).
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT"

if ! python3 - <<'PY'
import sys
try:
    import torch
except Exception as exc:
    print(f"CUDA PyTorch is required in the system Python: {exc}", file=sys.stderr)
    raise SystemExit(1)
if not torch.cuda.is_available():
    print("The system Python has no usable CUDA device.", file=sys.stderr)
    raise SystemExit(1)
print("Using system PyTorch", torch.__version__, "CUDA", torch.cuda.is_available())
PY
then
  exit 1
fi

echo "[1/2] Qwen3-ASR + Qwen3-TTS environment"
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -q -U pip setuptools wheel
.venv/bin/pip install -q "qwen-asr==0.0.6"
# Needed by scripts/download_models.py (run it with .venv/bin/python).
.venv/bin/pip install -q "modelscope==1.15.0"
# Build tools for the optional external audio.cpp server (see scripts/build_audiocpp.sh).
.venv/bin/pip install -q "cmake==4.5.1" "ninja==1.13.2"
# qwen-tts pins transformers==4.57.3 while qwen-asr pins 4.57.6.  The package
# works with 4.57.6; install it without dependencies and keep qwen-asr's pin.
.venv/bin/pip install -q --no-deps "qwen-tts==0.1.1"
.venv/bin/pip install -q \
  "transformers==4.57.6" "accelerate==1.12.0" "einops" "silero-vad==6.3" \
  "websockets" "httpx" "uvicorn[standard]" "prometheus_client" \
  "python-socketio==5.9.0" "aiohttp"

echo "[2/2] Hy-MT2 environment"
python3 -m venv --system-site-packages .venv-mt
.venv-mt/bin/pip install -q -U pip setuptools wheel
.venv-mt/bin/pip install -q "accelerate" "safetensors" "sentencepiece" \
  "websockets" "httpx" "uvicorn[standard]"

echo "Environments ready. Next: .venv/bin/python scripts/download_models.py all"

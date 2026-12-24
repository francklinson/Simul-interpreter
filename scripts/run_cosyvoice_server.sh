#!/usr/bin/env bash
# Run the optional CosyVoice3 TTS service in its dedicated environment.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RESEARCH_HOME="${SIMUL_COSYVOICE_HOME:-$HOME/Audio/cascade-research}"
ENV_DIR="${COSYVOICE_ENV_DIR:-$RESEARCH_HOME/envs/cosyvoice}"
USER_SITE="${PYTHON_USER_SITE:-$HOME/.local/lib/python3.12/site-packages}"
export COSYVOICE_REPO="${COSYVOICE_REPO:-$RESEARCH_HOME/repos/CosyVoice}"
export COSYVOICE_WEIGHTS="${COSYVOICE_WEIGHTS:-$RESEARCH_HOME/weights/Fun-CosyVoice3-0.5B-2512}"
export COSYVOICE_DEFAULT_PROMPT="${COSYVOICE_DEFAULT_PROMPT:-$COSYVOICE_REPO/asset/zero_shot_prompt.wav}"
export PYTHONPATH="$ENV_DIR/lib/python3.12/site-packages:$USER_SITE:$COSYVOICE_REPO:$COSYVOICE_REPO/third_party/Matcha-TTS:$PROJECT"
export PYTHONUNBUFFERED=1
export COSYVOICE_DISABLE_WETEXT="${COSYVOICE_DISABLE_WETEXT:-1}"
cd "$PROJECT"
exec "$ENV_DIR/bin/python" -m app.cosyvoice_server

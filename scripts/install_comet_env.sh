#!/usr/bin/env bash
# Optional separate environment for reference-based COMET scoring.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT"

python3 -m venv --system-site-packages .venv-comet
.venv-comet/bin/pip install -q -U pip setuptools wheel
.venv-comet/bin/pip install -q unbabel-comet

echo "COMET environment ready; run scripts/eval_comet.py with .venv-comet/bin/python"

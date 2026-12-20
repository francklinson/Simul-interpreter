#!/usr/bin/env bash
# Extra packages used only by the open-data evaluation scripts.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT"

.venv/bin/pip install -q \
  "huggingface_hub" "pyarrow" "jiwer" "sacrebleu[ja]" "scipy"

echo "Evaluation dependencies installed in .venv"

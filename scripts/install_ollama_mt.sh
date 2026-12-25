#!/usr/bin/env bash
# Import the official Hy-MT2-7B Q4_K_M GGUF into a local Ollama installation.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GGUF="$PROJECT/models/Hy-MT2-7B-GGUF/Hy-MT2-7B-Q4_K_M.gguf"
MODEL="${1:-simul-hy-mt2-7b-q4}"

if ! command -v ollama >/dev/null 2>&1; then
  echo "ollama CLI not found. Install Ollama and make sure the service is running." >&2
  exit 1
fi
if [[ ! -f "$GGUF" ]]; then
  echo "GGUF not found: $GGUF" >&2
  echo "Download it first with: .venv/bin/python scripts/download_models.py mt_quality" >&2
  exit 1
fi

TMPFILE="$(mktemp)"
trap 'rm -f "$TMPFILE"' EXIT
cat > "$TMPFILE" <<EOF
FROM $GGUF

# This is the official Hy-MT2-7B chat template, NOT the 1.8B one.
TEMPLATE """<|startoftext|>{{ .Prompt }}<|extra_0|>"""

PARAMETER stop "<|eos|>"
PARAMETER stop "<|extra_5|>"
PARAMETER stop "<|endoftext|>"
PARAMETER temperature 0.7
PARAMETER top_p 0.6
PARAMETER top_k 20
PARAMETER repeat_penalty 1.05
PARAMETER num_predict 1024
EOF

ollama create "$MODEL" -f "$TMPFILE"
ollama show "$MODEL" --modelfile | sed -n '1,24p'

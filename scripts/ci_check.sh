#!/usr/bin/env bash
# Local/CI static + unit checks.  Frontend smoke runs when RUN_FRONTEND_SMOKE=1
# (it needs Playwright + Chromium or CHROME_BIN, but no model services).
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT"

if [[ -n "${PYTHON:-}" ]]; then PY="$PYTHON"; elif [[ -x "$PROJECT/.venv/bin/python" ]]; then PY="$PROJECT/.venv/bin/python"; else PY=python3; fi
if [[ -n "${RUFF:-}" ]]; then RUFF_BIN="$RUFF"; elif [[ -x "$PROJECT/.venv/bin/ruff" ]]; then RUFF_BIN="$PROJECT/.venv/bin/ruff"; else RUFF_BIN=ruff; fi
if [[ -n "${MYPY:-}" ]]; then MYPY_BIN="$MYPY"; elif [[ -x "$PROJECT/.venv/bin/mypy" ]]; then MYPY_BIN="$PROJECT/.venv/bin/mypy"; else MYPY_BIN=mypy; fi

echo "[1/7] ruff (app, tests, scripts)"
"$RUFF_BIN" check app tests scripts

echo "[2/7] mypy (app; incremental config in pyproject.toml)"
"$MYPY_BIN" app

echo "[3/7] unit tests"
"$PY" -m unittest discover -s tests

echo "[4/7] frontend JS syntax"
node --check app/static/app.js

echo "[5/7] shell syntax"
for file in scripts/*.sh; do
  bash -n "$file"
done
echo "  bash -n: $(ls scripts/*.sh | wc -l) scripts ok"

echo "[6/7] frontend browser smoke"
if [[ "${RUN_FRONTEND_SMOKE:-0}" == "1" ]]; then
  "$PY" scripts/frontend_smoke.py
else
  echo "  skipped (set RUN_FRONTEND_SMOKE=1; requires Playwright/Chromium or CHROME_BIN)"
fi

echo "[7/7] preflight self-check (code level, no GPU/models)"
bash scripts/preflight_check.sh --level code

echo "ci_check passed"

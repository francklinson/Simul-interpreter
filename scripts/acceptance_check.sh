#!/usr/bin/env bash
# Quick production acceptance check for the local or token-protected gateway.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT"

AUTH=()
if [[ -n "${SIMUL_ACCESS_TOKEN:-}" ]]; then
  AUTH=(-H "Authorization: Bearer ${SIMUL_ACCESS_TOKEN}")
fi

echo "[1/4] systemd services"
for unit in simul-interpreter.service simul-interpreter-mt.service simul-interpreter-audiocpp.service; do
  systemctl --user is-active --quiet "$unit"
  echo "  $unit active"
done
systemctl is-active --quiet ollama
echo "  ollama.service active"

echo "[2/4] gateway readiness"
curl -fsS --max-time 10 http://127.0.0.1:8765/api/ready > /tmp/simul-acceptance-ready.json
python3 - "$PROJECT" <<'PY'
import json, sys
d=json.load(open('/tmp/simul-acceptance-ready.json'))
print('  ready =', d.get('ready'), 'degraded =', d.get('degraded'))
print('  ASR =', d.get('asr', {}).get('asr'))
print('  TTS primary =', d.get('tts_backend'), 'Python fallback =', d.get('asr', {}).get('tts'))
print('  MT =', d.get('mt', {}).get('model'), 'backend =', d.get('mt', {}).get('backend'))
if not d.get('ready'):
    raise SystemExit('gateway is not ready')
PY

echo "[3/4] authenticated health and GPU metrics"
curl -fsS --max-time 10 "${AUTH[@]}" http://127.0.0.1:8765/api/health > /tmp/simul-acceptance-health.json
curl -fsS --max-time 10 "${AUTH[@]}" http://127.0.0.1:8765/metrics \
  | grep -E '^simul_(sessions_active|gpu_memory_used_mib|gpu_memory_total_mib|gpu_utilization_percent)' \
  | sort

echo "[4/4] tests and Ollama residency"
ollama ps | sed -n '1,3p'
.venv/bin/python -m unittest discover -s tests
echo "acceptance check passed"

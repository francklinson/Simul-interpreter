#!/usr/bin/env bash
# Quick production acceptance check for the local or token-protected gateway.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT"
# shellcheck source=scripts/lib_env.sh
source "$PROJECT/scripts/lib_env.sh"

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/simul-acceptance.XXXXXX")"
trap 'rm -rf "$TMP_DIR"; rm -f "${CURL_AUTH_CONFIG:-}"' EXIT
AUTH=("${CURL_AUTH[@]}")
READY_FILE="$TMP_DIR/ready.json"
HEALTH_FILE="$TMP_DIR/health.json"

SIMUL_PROFILE=0
if systemctl --user is-active --quiet simul-interpreter-portal.service; then
  SIMUL_PROFILE=4
elif systemctl --user is-active --quiet simul-interpreter-simul-gateway.service; then
  SIMUL_PROFILE=1
elif systemctl --user is-active --quiet simul-interpreter-cosyvoice-gateway.service; then
  SIMUL_PROFILE=2
elif systemctl --user is-active --quiet simul-interpreter-stream-gateway.service; then
  SIMUL_PROFILE=3
fi

echo "[1/4] systemd services"
if [[ "$SIMUL_PROFILE" == "4" ]]; then
  echo "  profile: multi-GPU elastic portal (all modes in one page)"
  systemctl --user is-active --quiet simul-interpreter-portal.service
  echo "  simul-interpreter-portal.service active"
  echo "  bundles/GPU placements: see /api/health (cold starts are on demand)"
elif [[ "$SIMUL_PROFILE" == "1" ]]; then
  echo "  profile: SimulS2ST-Omni (24GB)"
  for unit in simul-interpreter-simul.service simul-interpreter-simul-gateway.service; do
    systemctl --user is-active --quiet "$unit"
    echo "  $unit active"
  done
elif [[ "$SIMUL_PROFILE" == "2" ]]; then
  echo "  profile: cascade + CosyVoice3 (dialect / clone)"
  for unit in simul-interpreter-cosyvoice.service simul-interpreter-cosyvoice-gateway.service simul-interpreter-mt.service; do
    systemctl --user is-active --quiet "$unit"
    echo "  $unit active"
  done
  systemctl is-active --quiet ollama
  echo "  ollama.service active"
elif [[ "$SIMUL_PROFILE" == "3" ]]; then
  echo "  profile: cascade-stream (Confucius4-R2T2 + audio.cpp)"
  for unit in simul-interpreter-stream-asr.service simul-interpreter-stream-gateway.service simul-interpreter-audiocpp.service simul-interpreter-mt.service; do
    systemctl --user is-active --quiet "$unit"
    echo "  $unit active"
  done
  systemctl is-active --quiet ollama
  echo "  ollama.service active"
else
  echo "  profile: cascade + Seamless"
  for unit in simul-interpreter.service simul-interpreter-mt.service simul-interpreter-audiocpp.service; do
    systemctl --user is-active --quiet "$unit"
    echo "  $unit active"
  done
  systemctl is-active --quiet ollama
  echo "  ollama.service active"
fi

echo "[2/4] gateway readiness"
curl -fsS --max-time 10 http://127.0.0.1:8765/api/ready > "$READY_FILE"
if [[ -n "${SIMUL_ACCESS_TOKEN:-}" ]]; then
  UNAUTH_CODE="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 http://127.0.0.1:8765/api/health || true)"
  if [[ "$UNAUTH_CODE" != "401" ]]; then
    echo "ERROR: unauthenticated /api/health returned $UNAUTH_CODE (expected 401)" >&2
    exit 1
  fi
  echo "  auth: unauthenticated /api/health = 401 (ok)"
fi
if [[ "$SIMUL_PROFILE" == "4" ]]; then
  # /api/ready is a minimal anonymous probe; /api/health has the full detail.
  curl -fsS --max-time 10 "${AUTH[@]}" http://127.0.0.1:8765/api/health > "$READY_FILE"
fi
python3 - "$PROJECT" "$SIMUL_PROFILE" "$READY_FILE" <<'PY'
import json, sys
d=json.load(open(sys.argv[3]))
profile = sys.argv[2]
print('  ready =', d.get('ready'), 'cascade_ready =', d.get('cascade_ready'),
      'cosyvoice_ready =', d.get('cosyvoice_ready'),
      'cascade_stream_ready =', d.get('cascade_stream_ready'),
      'simul =', d.get('simul'), 'degraded =', d.get('degraded'))
print('  ASR =', d.get('asr', {}).get('asr'))
print('  TTS primary =', d.get('tts_backend'), 'Python fallback =', d.get('asr', {}).get('tts'))
if profile == '4':
    if d.get('mode') != 'multi-gpu':
        raise SystemExit(f"expected multi-gpu mode, got {d.get('mode')!r}")
    modes = d.get('supported_modes') or []
    if not modes:
        raise SystemExit('no supported modes reported by the portal')
    allowed = (d.get('gpus') or {}).get('allowed') or []
    if not allowed:
        raise SystemExit('portal has no allowed GPUs; set SIMUL_GPU_POOL or SIMUL_GPU_POOL_FILE')
    print('  supported modes =', ','.join(modes))
    print('  allowed GPUs =', allowed)
    for name, info in (d.get('bundles') or {}).items():
        print(f"  bundle {name}: state={info.get('state')} gpu={info.get('gpu')}")
elif profile == '1':
    if not d.get('simul'):
        raise SystemExit('SimulS2ST-Omni service is not ready')
elif profile == '2':
    if not d.get('cosyvoice_ready'):
        raise SystemExit('CosyVoice3 service is not ready')
    print('  MT =', d.get('mt', {}).get('model'), 'backend =', d.get('mt', {}).get('backend'))
elif profile == '3':
    if not d.get('cascade_stream_ready'):
        raise SystemExit('cascade-stream services are not ready')
    print('  MT =', d.get('mt', {}).get('model'), 'backend =', d.get('mt', {}).get('backend'))
    print('  stream ASR =', d.get('stream_asr', {}).get('model'), 'ready =', d.get('stream_asr', {}).get('ready'))
else:
    print('  MT =', d.get('mt', {}).get('model'), 'backend =', d.get('mt', {}).get('backend'))
if not d.get('ready'):
    raise SystemExit('gateway is not ready')
PY

echo "[3/4] authenticated health and GPU metrics"
curl -fsS --max-time 10 "${AUTH[@]}" http://127.0.0.1:8765/api/health > "$HEALTH_FILE"
if [[ "$SIMUL_PROFILE" == "4" ]]; then
  curl -fsS --max-time 10 "${AUTH[@]}" http://127.0.0.1:8765/metrics \
    | grep -E '^simul_(multi_gpu_|sessions_active|queue_depth)' \
    | sort
else
  curl -fsS --max-time 10 "${AUTH[@]}" http://127.0.0.1:8765/metrics \
    | grep -E '^simul_(sessions_active|gpu_memory_used_mib|gpu_memory_total_mib|gpu_utilization_percent)' \
    | sort
fi

echo "[4/4] tests and Ollama residency"
if [[ "$SIMUL_PROFILE" == "4" ]]; then
  echo "  Multi-GPU portal: each bundle owns a user-level Ollama; idle bundles unload after TTL"
elif [[ "$SIMUL_PROFILE" == "1" ]]; then
  echo "  Simul profile: Ollama model is expected to be unloaded"
elif [[ "$SIMUL_PROFILE" == "2" ]]; then
  echo "  CosyVoice profile: Ollama model is expected to be loaded"
elif [[ "$SIMUL_PROFILE" == "3" ]]; then
  echo "  Cascade-stream profile: Ollama model is expected to be loaded"
fi
ollama ps | sed -n '1,3p'
.venv/bin/python -m unittest discover -s tests
echo "acceptance check passed"

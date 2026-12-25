#!/usr/bin/env bash
# Start the multi-GPU elastic portal (P1): one 8765 UI/queue, self-contained
# mode bundles placed on allowed GPUs, pressure eviction and idle-TTL unload.
#
# GPU allow-list (required when only some cards are usable):
#   Put SIMUL_GPU_POOL=0,1,2 in ~/.config/simul-interpreter.env, or point
#   SIMUL_GPU_POOL_FILE at a file containing one comma-separated GPU list.
#   With neither set the portal auto-detects every visible GPU.
#
# Pass --enable to make the portal the boot default (disables legacy profiles).
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/lib_env.sh
source "$PROJECT/scripts/lib_env.sh"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"
for unit in \
  simul-interpreter-portal.service \
  simul-interpreter.service \
  simul-interpreter-mt.service \
  simul-interpreter-audiocpp.service \
  simul-interpreter-seamless.service \
  simul-interpreter-simul.service \
  simul-interpreter-simul-gateway.service \
  simul-interpreter-cosyvoice.service \
  simul-interpreter-cosyvoice-gateway.service \
  simul-interpreter-stream-asr.service \
  simul-interpreter-stream-gateway.service; do
  if [[ -f "$PROJECT/systemd/$unit" ]]; then
    ln -sfn "$PROJECT/systemd/$unit" "$UNIT_DIR/$unit"
  fi
done
systemctl --user daemon-reload

# Only one 8765 owner may run.  The portal owns all backend model processes.
systemctl --user stop \
  simul-interpreter-portal.service \
  simul-interpreter-stream-gateway.service \
  simul-interpreter-stream-asr.service \
  simul-interpreter-cosyvoice-gateway.service \
  simul-interpreter-cosyvoice.service \
  simul-interpreter.service \
  simul-interpreter-audiocpp.service \
  simul-interpreter-seamless.service \
  simul-interpreter-simul-gateway.service \
  simul-interpreter-simul.service \
  simul-interpreter-mt.service || true

# Make sure no legacy Ollama model stays resident while the portal starts;
# each bundle owns its own user-level Ollama instance on its assigned GPU.
if command -v ollama >/dev/null 2>&1 && ollama ps 2>/dev/null | grep -q 'simul-hy-mt2-7b-q4'; then
  ollama stop simul-hy-mt2-7b-q4 >/dev/null 2>&1 || true
fi

systemctl --user start simul-interpreter-portal.service

if [[ "${1:-}" == "--enable" ]]; then
  systemctl --user disable \
    simul-interpreter.service \
    simul-interpreter-mt.service \
    simul-interpreter-audiocpp.service \
    simul-interpreter-seamless.service \
    simul-interpreter-simul.service \
    simul-interpreter-simul-gateway.service \
    simul-interpreter-cosyvoice.service \
    simul-interpreter-cosyvoice-gateway.service \
    simul-interpreter-stream-asr.service \
    simul-interpreter-stream-gateway.service || true
  systemctl --user enable simul-interpreter-portal.service
  echo "Multi-GPU portal is now the boot default."
fi

READY=0
for _ in $(seq 1 90); do
  if curl "${CURL_AUTH[@]}" -fsS --max-time 2 http://127.0.0.1:8765/api/ready 2>/dev/null | grep -q '"ready":true'; then
    READY=1
    break
  fi
  sleep 1
done
if [[ "$READY" != "1" ]]; then
  echo "ERROR: multi-GPU portal did not become ready; check:" >&2
  echo "  journalctl --user -u simul-interpreter-portal -n 80 --no-pager" >&2
  echo "  curl -s http://127.0.0.1:8765/api/health" >&2
  echo "  ensure at least one GPU is in SIMUL_GPU_POOL (or auto-detect works)" >&2
  exit 1
fi

echo "Open: http://127.0.0.1:8765"
echo "Modes: 标准级联 / Seamless / SimulS2ST / CosyVoice / 流式级联（统一页面，冷启动按需加载）"
echo "GPU pool: ${SIMUL_GPU_POOL:-${SIMUL_GPU_POOL_FILE:-auto-detect}}"
echo "Bundle logs: $PROJECT/logs/multi-gpu/"
echo "Portal logs: journalctl --user -u simul-interpreter-portal -f"
if [[ "${1:-}" != "--enable" ]]; then
  echo "Note: this started the portal for now; pass --enable to make it the boot default."
fi

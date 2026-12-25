#!/usr/bin/env bash
# Switch the local 24GB GPU back to the cascade + SeamlessStreaming stack.
# Stops the SimulS2ST-Omni profile first so the MT/ASR/TTS models fit.
#
# Pass --enable to make the cascade/Seamless profile the boot default.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/lib_env.sh
source "$PROJECT/scripts/lib_env.sh"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"
for unit in \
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

systemctl --user stop \
  simul-interpreter-portal.service \
  simul-interpreter-simul-gateway.service \
  simul-interpreter-simul.service \
  simul-interpreter-cosyvoice-gateway.service \
  simul-interpreter-cosyvoice.service \
  simul-interpreter-stream-gateway.service \
  simul-interpreter-stream-asr.service || true

if systemctl --user list-unit-files simul-interpreter-audiocpp.service >/dev/null 2>&1; then
  systemctl --user start simul-interpreter-audiocpp.service || true
fi
systemctl --user start simul-interpreter-mt.service
if systemctl --user list-unit-files simul-interpreter-seamless.service >/dev/null 2>&1; then
  systemctl --user start simul-interpreter-seamless.service || true
fi
systemctl --user start simul-interpreter.service

if [[ "${1:-}" == "--enable" ]]; then
  systemctl --user disable \
    simul-interpreter-portal.service \
    simul-interpreter-simul.service \
    simul-interpreter-simul-gateway.service \
    simul-interpreter-cosyvoice.service \
    simul-interpreter-cosyvoice-gateway.service \
    simul-interpreter-stream-asr.service \
    simul-interpreter-stream-gateway.service || true
  systemctl --user enable \
    simul-interpreter.service \
    simul-interpreter-mt.service \
    simul-interpreter-audiocpp.service \
    simul-interpreter-seamless.service || true
  echo "Cascade/Seamless is now the boot default."
fi

systemctl --user --no-pager --full status \
  simul-interpreter.service \
  simul-interpreter-mt.service \
  simul-interpreter-audiocpp.service \
  simul-interpreter-seamless.service || true

READY=0
for _ in $(seq 1 90); do
  if curl "${CURL_AUTH[@]}" -fsS --max-time 2 http://127.0.0.1:8765/api/ready 2>/dev/null | grep -q '"ready":true'; then
    READY=1
    break
  fi
  sleep 1
done
if [[ "$READY" != "1" ]]; then
  echo "ERROR: cascade/Seamless profile did not become ready in 90s; see journalctl --user -u ..." >&2
  exit 1
fi

echo "Open: http://127.0.0.1:8765"
echo "Logs: journalctl --user -u simul-interpreter -u simul-interpreter-mt -u simul-interpreter-audiocpp -u simul-interpreter-seamless -f"

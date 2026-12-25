#!/usr/bin/env bash
# Switch the 24GB GPU to the optional cascade-stream profile:
# Confucius4-R2T2 streaming ASR + Hy-MT2 + audio.cpp Qwen3-TTS.
# No Seamless, no Python cascade engine, no CosyVoice.
#
# Pass --enable to make this profile the boot default.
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
  simul-interpreter-stream-gateway.service \
  simul-interpreter-stream-asr.service \
  simul-interpreter-cosyvoice-gateway.service \
  simul-interpreter-cosyvoice.service \
  simul-interpreter.service \
  simul-interpreter-audiocpp.service \
  simul-interpreter-seamless.service \
  simul-interpreter-simul-gateway.service \
  simul-interpreter-simul.service || true

systemctl --user start simul-interpreter-mt.service
systemctl --user start simul-interpreter-audiocpp.service
systemctl --user start simul-interpreter-stream-asr.service
systemctl --user start simul-interpreter-stream-gateway.service

if [[ "${1:-}" == "--enable" ]]; then
  systemctl --user disable \
    simul-interpreter-portal.service \
    simul-interpreter.service \
    simul-interpreter-seamless.service \
    simul-interpreter-simul.service \
    simul-interpreter-simul-gateway.service \
    simul-interpreter-cosyvoice.service \
    simul-interpreter-cosyvoice-gateway.service || true
  systemctl --user enable \
    simul-interpreter-mt.service \
    simul-interpreter-audiocpp.service \
    simul-interpreter-stream-asr.service \
    simul-interpreter-stream-gateway.service
  echo "Cascade-stream (Confucius4-R2T2) profile is now the boot default."
fi

systemctl --user --no-pager --full status \
  simul-interpreter-stream-asr.service \
  simul-interpreter-stream-gateway.service \
  simul-interpreter-audiocpp.service \
  simul-interpreter-mt.service || true

READY=0
for _ in $(seq 1 120); do
  if curl "${CURL_AUTH[@]}" -fsS --max-time 2 http://127.0.0.1:8765/api/ready 2>/dev/null | grep -q '"ready":true'; then
    READY=1
    break
  fi
  sleep 1
done
if [[ "$READY" != "1" ]]; then
  echo "ERROR: cascade-stream profile did not become ready in 120s; see journalctl --user -u ..." >&2
  exit 1
fi

echo "Open: http://127.0.0.1:8765"
echo "Stream mode: 翻译模式 → 级联（流式同传 · 实验）"
echo "Logs: journalctl --user -u simul-interpreter-stream-gateway -u simul-interpreter-stream-asr -u simul-interpreter-audiocpp -u simul-interpreter-mt -f"

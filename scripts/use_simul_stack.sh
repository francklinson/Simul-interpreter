#!/usr/bin/env bash
# Switch the local 24GB GPU from the cascade/Seamless stack to the
# SimulS2ST-Omni stack (gateway + SimulS2ST-Omni model on 8766).
#
# By default this only stops/starts units for the current boot; it does not
# change which units are enabled at login.  Pass --enable to make the Simul
# profile the boot default (this disables the cascade/Seamless units, not
# just stops them).
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/lib_env.sh
source "$PROJECT/scripts/lib_env.sh"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"
for unit in \
  simul-interpreter.service \
  simul-interpreter-simul.service \
  simul-interpreter-simul-gateway.service \
  simul-interpreter-cosyvoice.service \
  simul-interpreter-cosyvoice-gateway.service \
  simul-interpreter-stream-asr.service \
  simul-interpreter-stream-gateway.service; do
  ln -sfn "$PROJECT/systemd/$unit" "$UNIT_DIR/$unit"
done
systemctl --user daemon-reload

# 24GB cannot hold the cascade/Seamless stack and SimulS2ST-Omni together.
systemctl --user stop \
  simul-interpreter-portal.service \
  simul-interpreter-cosyvoice-gateway.service \
  simul-interpreter-cosyvoice.service \
  simul-interpreter-stream-gateway.service \
  simul-interpreter-stream-asr.service \
  simul-interpreter.service \
  simul-interpreter-mt.service \
  simul-interpreter-audiocpp.service \
  simul-interpreter-seamless.service || true

# The cascade MT model runs in system-level Ollama with keep_alive=-1.  Stopping
# the MT adapter does not evict it, and its ~4.4GB would make Simul OOM on 24GB.
if command -v ollama >/dev/null 2>&1 && ollama ps 2>/dev/null | grep -q 'simul-hy-mt2-7b-q4'; then
  ollama stop simul-hy-mt2-7b-q4 >/dev/null 2>&1 || true
  sleep 2
fi

systemctl --user start simul-interpreter-simul.service
systemctl --user start simul-interpreter-simul-gateway.service

if [[ "${1:-}" == "--enable" ]]; then
  systemctl --user disable \
    simul-interpreter-portal.service \
    simul-interpreter.service \
    simul-interpreter-mt.service \
    simul-interpreter-audiocpp.service \
    simul-interpreter-seamless.service \
    simul-interpreter-cosyvoice.service \
    simul-interpreter-cosyvoice-gateway.service \
    simul-interpreter-stream-asr.service \
    simul-interpreter-stream-gateway.service || true
  systemctl --user enable simul-interpreter-simul.service simul-interpreter-simul-gateway.service
  echo "SimulS2ST-Omni is now the boot default."
fi

systemctl --user --no-pager --full status \
  simul-interpreter-simul.service \
  simul-interpreter-simul-gateway.service || true

READY=0
for _ in $(seq 1 60); do
  if curl "${CURL_AUTH[@]}" -fsS --max-time 2 http://127.0.0.1:8765/api/ready 2>/dev/null | grep -q '"simul":true'; then
    READY=1
    break
  fi
  sleep 1
done
if [[ "$READY" != "1" ]]; then
  echo "ERROR: SimulS2ST-Omni profile did not become ready in 60s; see journalctl --user -u simul-interpreter-simul-gateway" >&2
  exit 1
fi

echo "Open: http://127.0.0.1:8765"
echo "SimulS2ST mode: 翻译模式 → 端到端 SimulS2ST-Omni（中英）"
echo "Logs: journalctl --user -u simul-interpreter-simul-gateway -u simul-interpreter-simul -f"

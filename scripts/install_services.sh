#!/usr/bin/env bash
# Install and start the two user-level systemd services.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"

for unit in simul-interpreter-mt.service simul-interpreter.service; do
  ln -sfn "$PROJECT/systemd/$unit" "$UNIT_DIR/$unit"
done

systemctl --user daemon-reload
systemctl --user enable simul-interpreter-mt.service
systemctl --user enable simul-interpreter.service
systemctl --user restart simul-interpreter-mt.service
systemctl --user restart simul-interpreter.service

systemctl --user --no-pager --full status \
  simul-interpreter-mt.service simul-interpreter.service || true

echo
echo "Open: http://127.0.0.1:8765"
echo "Logs: journalctl --user -u simul-interpreter -u simul-interpreter-mt -f"

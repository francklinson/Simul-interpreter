#!/usr/bin/env bash
# Install and start the user-level systemd services.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"

for unit in \
  simul-interpreter-audiocpp.service \
  simul-interpreter-mt.service \
  simul-interpreter.service; do
  ln -sfn "$PROJECT/systemd/$unit" "$UNIT_DIR/$unit"
done

systemctl --user daemon-reload
AUDIOCPP_BIN="$HOME/Audio/audio.cpp/build/cuda-rel/bin/audiocpp_server"
if [[ -x "$AUDIOCPP_BIN" ]]; then
  systemctl --user enable simul-interpreter-audiocpp.service
  if ! systemctl --user restart simul-interpreter-audiocpp.service; then
    echo "警告：audio.cpp 服务未能启动，网关会自动回退到 Python TTS（延迟会更高）。"
  fi
else
  systemctl --user disable simul-interpreter-audiocpp.service >/dev/null 2>&1 || true
  echo "未找到 $AUDIOCPP_BIN，跳过 audio.cpp 服务；网关将使用 Python TTS 回退路径。"
fi

if ! command -v ollama >/dev/null 2>&1; then
  echo "警告：未找到 Ollama；MT 7B 后端不可用。请安装 Ollama 后执行 ./scripts/install_ollama_mt.sh。"
elif ! ollama list 2>/dev/null | grep -q 'simul-hy-mt2-7b-q4'; then
  echo "警告：Ollama 未导入 simul-hy-mt2-7b-q4；请先执行 ./scripts/install_ollama_mt.sh，否则 MT 不就绪。"
fi

systemctl --user enable simul-interpreter-mt.service
systemctl --user enable simul-interpreter.service
systemctl --user restart simul-interpreter-mt.service
systemctl --user restart simul-interpreter.service

systemctl --user --no-pager --full status \
  simul-interpreter-audiocpp.service \
  simul-interpreter-mt.service \
  simul-interpreter.service || true

if [[ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || true)" != "yes" ]]; then
  echo
  echo "提示：当前用户未启用 linger；未登录/重启后用户级服务不会自动启动。"
  echo "远程服务器请执行： sudo loginctl enable-linger $USER"
fi

echo
echo "Open: http://127.0.0.1:8765"
echo "Logs: journalctl --user -u simul-interpreter -u simul-interpreter-mt -u simul-interpreter-audiocpp -f"

#!/usr/bin/env bash
# Install and start the user-level systemd services.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"

for unit in \
  simul-interpreter-audiocpp.service \
  simul-interpreter-mt.service \
  simul-interpreter.service \
  simul-interpreter-portal.service; do
  ln -sfn "$PROJECT/systemd/$unit" "$UNIT_DIR/$unit"
done

SEAMLESS_HOME="$HOME/Audio/e2e-repro/seamless_streaming"
SEAMLESS_UNIT="$PROJECT/systemd/simul-interpreter-seamless.service"
if [[ -x "$SEAMLESS_HOME/.venv/bin/uvicorn" && -f "$SEAMLESS_UNIT" ]]; then
  ln -sfn "$SEAMLESS_UNIT" "$UNIT_DIR/simul-interpreter-seamless.service"
  SEAMLESS_AVAILABLE=1
else
  SEAMLESS_AVAILABLE=0
  echo "未找到 SeamlessStreaming 工作区，跳过端到端服务；页面只提供级联模式。"
fi

COSYVOICE_HOME="${SIMUL_COSYVOICE_HOME:-$HOME/Audio/cascade-research}"
COSYVOICE_UNITS=(
  "$PROJECT/systemd/simul-interpreter-cosyvoice.service"
  "$PROJECT/systemd/simul-interpreter-cosyvoice-gateway.service"
)
if [[ -x "$COSYVOICE_HOME/envs/cosyvoice/bin/python" && -f "$COSYVOICE_HOME/weights/Fun-CosyVoice3-0.5B-2512/cosyvoice3.yaml" && -f "$COSYVOICE_HOME/repos/CosyVoice/cosyvoice/cli/cosyvoice.py" ]]; then
  for unit in "${COSYVOICE_UNITS[@]}"; do
    ln -sfn "$unit" "$UNIT_DIR/$(basename "$unit")"
  done
  COSYVOICE_AVAILABLE=1
else
  COSYVOICE_AVAILABLE=0
  echo "未找到 CosyVoice3 工作区，跳过可选方言/克隆模式；页面其他模式不受影响。"
fi

STREAM_UNITS=(
  "$PROJECT/systemd/simul-interpreter-stream-asr.service"
  "$PROJECT/systemd/simul-interpreter-stream-gateway.service"
)
if [[ -x "$HOME/Audio/audio.cpp/build/cuda-rel/bin/audiocpp_server" && -f "$HOME/Audio/cascade-research/weights/Confucius4-R2T2/model.safetensors" ]]; then
  for unit in "${STREAM_UNITS[@]}"; do
    ln -sfn "$unit" "$UNIT_DIR/$(basename "$unit")"
  done
  STREAM_AVAILABLE=1
else
  STREAM_AVAILABLE=0
  echo "未找到 Confucius4-R2T2 / audio.cpp 流式 ASR 工作区，跳过流式同传模式；页面其他模式不受影响。"
fi

SIMUL_S2ST_HOME="$HOME/Audio/e2e-repro/simuls2st"
SIMUL_S2ST_UNITS=(
  "$PROJECT/systemd/simul-interpreter-simul.service"
  "$PROJECT/systemd/simul-interpreter-simul-gateway.service"
)
if [[ -x "$SIMUL_S2ST_HOME/envs/inference/bin/python" && -f "$SIMUL_S2ST_HOME/repo/demo/server.py" ]]; then
  for unit in "${SIMUL_S2ST_UNITS[@]}"; do
    ln -sfn "$unit" "$UNIT_DIR/$(basename "$unit")"
  done
  SIMUL_S2ST_AVAILABLE=1
else
  SIMUL_S2ST_AVAILABLE=0
  echo "未找到 SimulS2ST-Omni 工作区，跳过多模式服务；页面只提供级联/Seamless 模式。"
fi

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
if [[ "$SEAMLESS_AVAILABLE" == "1" ]]; then
  systemctl --user enable simul-interpreter-seamless.service
  systemctl --user restart simul-interpreter-seamless.service
fi
systemctl --user enable simul-interpreter.service
systemctl --user restart simul-interpreter-mt.service
systemctl --user restart simul-interpreter.service

systemctl --user --no-pager --full status \
  simul-interpreter-audiocpp.service \
  simul-interpreter-mt.service \
  simul-interpreter.service \
  simul-interpreter-seamless.service || true

if [[ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || true)" != "yes" ]]; then
  echo
  echo "提示：当前用户未启用 linger；未登录/重启后用户级服务不会自动启动。"
  echo "远程服务器请执行： sudo loginctl enable-linger $USER"
fi

echo
echo "Multi-GPU portal unit installed but not enabled by default."
echo "  Start:  ./scripts/use_multi_gpu_stack.sh"
echo "  Enable as boot default: ./scripts/use_multi_gpu_stack.sh --enable"
echo
echo "Open: http://127.0.0.1:8765"
echo "Logs: journalctl --user -u simul-interpreter -u simul-interpreter-mt -u simul-interpreter-audiocpp -u simul-interpreter-seamless -f"
if [[ "$COSYVOICE_AVAILABLE" == "1" ]]; then
  echo
  echo "CosyVoice3 方言/音色克隆模式已安装，但不会和当前级联/Seamless 栈同时启动。"
  echo "切换到 CosyVoice 栈：./scripts/use_cosyvoice_stack.sh"
fi
if [[ "$STREAM_AVAILABLE" == "1" ]]; then
  echo
  echo "流式同传（Confucius4-R2T2）模式已安装，但不会和当前级联/Seamless 栈同时启动。"
  echo "切换到流式级联栈：./scripts/use_stream_stack.sh"
fi
if [[ "$SIMUL_S2ST_AVAILABLE" == "1" ]]; then
  echo
  echo "SimulS2ST-Omni 模式已安装，但不会和当前级联/Seamless 栈自动同时启动。"
  echo "切换到 Simul 栈（推荐 24GB 单卡使用）：./scripts/use_simul_stack.sh"
  echo "切回级联/Seamless 栈：./scripts/use_cascade_stack.sh"
  echo "希望开机默认 Simul 栈：./scripts/use_simul_stack.sh --enable"
fi

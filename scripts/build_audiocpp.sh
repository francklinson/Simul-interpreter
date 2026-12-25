#!/usr/bin/env bash
# Build the external audio.cpp server (CUDA) used for low-latency TTS and
# streaming Confucius4-R2T2 ASR.
#
# audio.cpp is a third-party repository and is NOT vendored here.  Clone it at
# commit 11937ed (or a newer revision that still supports the families below):
#   git clone https://gitcode.com/gh_mirrors/au/audio.cpp.git ~/Audio/audio.cpp
#   git -C ~/Audio/audio.cpp checkout 11937ed
#
# Usage:
#   scripts/build_audiocpp.sh                 # TTS + streaming ASR (confucius4_r2t2)
#   scripts/build_audiocpp.sh --tts-only      # TTS only (qwen3_tts), no confucius
#   scripts/build_audiocpp.sh --arch 89       # e.g. RTX 4090 (auto-detected by default)
#   scripts/build_audiocpp.sh --dry-run
#
# Requires: NVIDIA driver + CUDA toolkit (12.8 verified), GCC 13, CMake 4.x,
# Ninja.  The build output is ~/Audio/audio.cpp/build/cuda-rel/bin/audiocpp_server.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="${SIMUL_AUDIO_CPP_HOME:-$HOME/Audio/audio.cpp}"
BUILD_DIR=""
ARCH="${SIMUL_AUDIO_CPP_ARCH:-}"
CUDA_ROOT="${CUDAToolkit_ROOT:-${SIMUL_CUDA_ROOT:-}}"
CC_BIN="${CC:-}"
CXX_BIN="${CXX:-}"
CMAKE_BIN="${CMAKE:-}"
NINJA_BIN="${NINJA:-}"
MODELS="qwen3_asr,qwen3_tts,confucius4_r2t2"
TTS_ONLY=0
DRY_RUN=0
JOBS="$(nproc 2>/dev/null || echo 4)"
EXPECTED_COMMIT="11937ed"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --src) SRC="${2:?--src needs a path}"; shift 2 ;;
    --build-dir) BUILD_DIR="${2:?--build-dir needs a path}"; shift 2 ;;
    --arch) ARCH="${2:?--arch needs a compute capability, e.g. 86 or 89}"; shift 2 ;;
    --cuda-root) CUDA_ROOT="${2:?--cuda-root needs a path}"; shift 2 ;;
    --cc) CC_BIN="${2:?--cc needs a path}"; shift 2 ;;
    --cxx) CXX_BIN="${2:?--cxx needs a path}"; shift 2 ;;
    --jobs) JOBS="${2:?--jobs needs a number}"; shift 2 ;;
    --models) MODELS="${2:?--models needs a comma separated family list}"; shift 2 ;;
    --tts-only) TTS_ONLY=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) sed -n '2,26p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
[[ "$JOBS" =~ ^[0-9]+$ && "$JOBS" -ge 1 ]] || { echo "--jobs must be a positive integer" >&2; exit 2; }
if [[ "$TTS_ONLY" == "1" ]]; then MODELS="qwen3_asr,qwen3_tts"; fi
[[ -d "$SRC" && -f "$SRC/CMakeLists.txt" ]] || {
  cat >&2 <<MSG
ERROR: audio.cpp source not found at $SRC
Clone it first (not part of this repo):
  git clone https://gitcode.com/gh_mirrors/au/audio.cpp.git "$SRC"
  git -C "$SRC" checkout $EXPECTED_COMMIT
Or pass --src / set SIMUL_AUDIO_CPP_HOME.
MSG
  exit 1
}
SRC="$(cd "$SRC" && pwd)"
BUILD_DIR="${BUILD_DIR:-$SRC/build/cuda-rel}"
BIN="$BUILD_DIR/bin/audiocpp_server"

commit="$(git -C "$SRC" rev-parse --short HEAD 2>/dev/null || echo unknown)"
if [[ "$commit" != "$EXPECTED_COMMIT" ]]; then
  echo "WARNING: audio.cpp HEAD is $commit (verified build used $EXPECTED_COMMIT); continuing." >&2
fi

# GPU architecture: nvidia-smi reports e.g. 8.6 -> 86.
if [[ -z "$ARCH" ]]; then
  cap="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | head -1 | tr -d ' .' || true)"
  if [[ "$cap" =~ ^[0-9]+$ ]]; then
    ARCH="$cap"
  else
    echo "ERROR: could not auto-detect GPU compute capability; pass --arch (3090=86, 4090=89)." >&2
    exit 1
  fi
fi
[[ "$ARCH" =~ ^[0-9]+$ ]] || { echo "--arch must be digits, e.g. 86" >&2; exit 2; }

# CUDA toolkit.
if [[ -z "$CUDA_ROOT" ]]; then
  if [[ -x /usr/local/cuda-12.8/bin/nvcc ]]; then CUDA_ROOT=/usr/local/cuda-12.8
  elif [[ -x /usr/local/cuda/bin/nvcc ]]; then CUDA_ROOT=/usr/local/cuda
  elif command -v nvcc >/dev/null 2>&1; then CUDA_ROOT="$(dirname "$(dirname "$(readlink -f "$(command -v nvcc)")")")"
  fi
fi
# Build tools: allow a few common locations even when ~/.local/bin is off PATH.
for name in cmake ninja; do
  var="${name^^}_BIN"
  if [[ -z "${!var}" ]]; then
    if command -v "$name" >/dev/null 2>&1; then printf -v "$var" '%s' "$(command -v "$name")"
    elif [[ -x "$HOME/.local/bin/$name" ]]; then printf -v "$var" '%s' "$HOME/.local/bin/$name"
    elif [[ -x "$PROJECT/.venv/bin/$name" ]]; then printf -v "$var" '%s' "$PROJECT/.venv/bin/$name"
    fi
  fi
done
[[ -n "$CC_BIN" ]] || { command -v gcc-13 >/dev/null 2>&1 && CC_BIN="$(command -v gcc-13)" || CC_BIN="$(command -v gcc || true)"; }
[[ -n "$CXX_BIN" ]] || { command -v g++-13 >/dev/null 2>&1 && CXX_BIN="$(command -v g++-13)" || CXX_BIN="$(command -v g++ || true)"; }

missing=()
[[ -n "$CUDA_ROOT" && -x "$CUDA_ROOT/bin/nvcc" ]] || missing+=("CUDA toolkit/nvcc (e.g. /usr/local/cuda-12.8; or --cuda-root)")
[[ -n "$CMAKE_BIN" ]] || missing+=("cmake 4.x (e.g. pip install cmake, or apt install cmake)")
[[ -n "$NINJA_BIN" ]] || missing+=("ninja (e.g. pip install ninja, or use ~/.local/bin/ninja)")
[[ -n "$CC_BIN" ]] || missing+=("gcc-13 / gcc")
[[ -n "$CXX_BIN" ]] || missing+=("g++-13 / g++")

echo "audio.cpp:     $SRC (commit $commit; verified $EXPECTED_COMMIT)"
echo "build dir:     $BUILD_DIR"
echo "binary:        $BIN"
echo "CUDA:          ${CUDA_ROOT:-missing} (arch $ARCH)"
echo "compilers:     ${CC_BIN:-missing} / ${CXX_BIN:-missing}"
echo "cmake/ninja:   ${CMAKE_BIN:-missing} / ${NINJA_BIN:-missing}"
echo "model families: $MODELS"
if [[ ${#missing[@]} -gt 0 ]]; then
  echo "Missing build prerequisites:" >&2
  printf '  - %s\n' "${missing[@]}" >&2
  if [[ "$DRY_RUN" == "1" ]]; then
    echo "[dry-run] would fail without the prerequisites above; continuing to print the plan." >&2
  else
    exit 1
  fi
fi

cmake_args=(
  -S "$SRC" -B "$BUILD_DIR" -G Ninja
  -DCMAKE_BUILD_TYPE=Release
  -DENGINE_ENABLE_CUDA=ON
  -DCMAKE_CUDA_ARCHITECTURES="$ARCH"
  -DCMAKE_C_COMPILER="$CC_BIN"
  -DCMAKE_CXX_COMPILER="$CXX_BIN"
  -DCMAKE_CUDA_HOST_COMPILER="$CXX_BIN"
  -DCMAKE_MAKE_PROGRAM="$NINJA_BIN"
  -DAUDIOCPP_MODEL_SET=custom
  -DAUDIOCPP_MODELS="$MODELS"
  -DAUDIOCPP_DEPLOYMENT_BUILD=ON
  -DENGINE_BUILD_TESTS=OFF
  -DENGINE_BUILD_EXAMPLES=OFF
)
if [[ -n "$CUDA_ROOT" ]]; then
  cmake_args+=(
    -DCUDAToolkit_ROOT="$CUDA_ROOT"
    -DCMAKE_CUDA_COMPILER="$CUDA_ROOT/bin/nvcc"
  )
fi

if [[ "$DRY_RUN" == "1" ]]; then
  echo "[dry-run] ${CMAKE_BIN:-cmake} ${cmake_args[*]}"
  echo "[dry-run] ${CMAKE_BIN:-cmake} --build $BUILD_DIR --target audiocpp_server -j $JOBS"
  exit 0
fi

"$CMAKE_BIN" "${cmake_args[@]}"
"$CMAKE_BIN" --build "$BUILD_DIR" --target audiocpp_server -j "$JOBS"
if [[ ! -x "$BIN" ]]; then
  echo "ERROR: build finished but $BIN is missing/not executable" >&2
  exit 1
fi
sha256sum "$BIN"
echo "Built: $BIN"
if [[ "$TTS_ONLY" == "0" ]]; then
  weights="${SIMUL_STREAM_ASR_MODEL_PATH:-$HOME/Audio/cascade-research/weights/Confucius4-R2T2}"
  if [[ -f "$weights/model.safetensors" ]]; then
    echo "Streaming ASR weights present: $weights"
  else
    echo "NOTE: streaming ASR weights not found at $weights; place Confucius4-R2T2 there or set SIMUL_STREAM_ASR_MODEL_PATH." >&2
  fi
fi
echo "Next: ./scripts/preflight_check.sh --level cascade   (or --level all)"

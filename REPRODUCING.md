# 复现指南（REPRODUCING）

这份文档回答：**同事拿到本仓库后，能复现什么、还缺什么、怎么一步步补齐。**
完整的缺口清单与环境/许可矩阵见 [docs/deployment.md §9](docs/deployment.md#9-完全复现的边界环境模型下载库版本与外部资产)；
本文件是可直接照做的操作手册。

> 结论（2026-12-25）：**代码/测试/CI 可完全复现；单卡标准级联 + 多卡门户 P1/P2 可按本文复现，
> 但需要自备 GPU、模型、audio.cpp 与 Ollama；五种模式全量还依赖仓库外的 CosyVoice/Confucius/
> Seamless/Simul 工作区与权重（需自行准备并确认许可）；8×4090/3 卡真实多卡与历史精确数字
> 尚未验收/不能逐毫秒复现。**

## 1. 复现等级与命令

| 等级 | 目标 | 自检命令 | 说明 |
|---|---|---|---|
| A. 代码/测试/CI | 任何开发机 | `./scripts/preflight_check.sh --level code` | 无需 GPU/模型；与 GitHub Actions 相同 |
| B. 单卡级联 + P1 门户 | 24GB NVIDIA 卡 | `./scripts/preflight_check.sh --level cascade` | 需要模型、audio.cpp、Ollama |
| C. 五种模式全量 | 24GB NVIDIA 卡 + 外部工作区 | `./scripts/preflight_check.sh --level all` | ModelScope 权重用 `prepare_external.py`；Simul/代码/Python env 见 §5 与 `docs/model-sources.md` |
| D. 8×4090/3 卡多卡 | 3 张以上 24GB 卡 | `./scripts/preflight_check.sh --level multi-gpu` | P1/P2 逻辑已有模拟测试；**真实多卡未验收** |

自检脚本逐项打印 `[PASS]/[WARN]/[FAIL]/[INFO]`，退出码：0 = 无 FAIL（`--strict` 时 WARN 也算失败），
1 = 有 FAIL，2 = 参数错误。`--run-tests` 会额外跑 131 个单测；`--level code` 不依赖 GPU/模型。
脚本不会打印 token 值；不会修改系统。

## 2. 前置条件

| 项 | 要求 | 当前已验证值 |
|---|---|---|
| GPU | 24GB 显存（单卡 profile 最低）；多卡验收至少 3 张 | RTX 3090 24GB |
| 驱动 / CUDA | CUDA 12.8 工具链与匹配驱动 | 驱动 570.211.01 / CUDA 12.8 |
| OS / Python | Linux + Python >= 3.12 | Ubuntu 24.04 / Python 3.12.3 |
| 系统 PyTorch | CUDA 版，供 `.venv` 以 `--system-site-packages` 复用 | torch 2.7.1+cu128 |
| 构建工具 | GCC 13、CMake 4.x、Ninja（仅重建 audio.cpp 时需要） | gcc-13 13.3.0；`install_envs.sh` 安装 cmake 4.5.1 + ninja 1.13.2 到 `.venv` |
| Ollama | 传统路径用系统服务；门户 P2 用用户级 Ollama + 本地 GGUF | 0.11.7 |
| 磁盘 | 项目模型约 21GB；全部模式再加外部工作区约 50GB+ | — |

说明：`scripts/install_envs.sh` 会检查系统 PyTorch + CUDA 是否可用；没有 CUDA 的机器只能跑 A 级。

## 3. 步骤 A：代码、测试与 CI

```bash
git clone git@github.com:francklinson/Simul-interpreter.git
cd Simul-interpreter
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-ci.txt -r requirements-dev.txt
# 无 GPU 时用 CPU torch 即可，例如（与 CI 一致）：
# pip install --index-url https://download.pytorch.org/whl/cpu torch==2.7.1
python -m unittest discover -s tests   # 无模型时 131 tests，2 skipped
./scripts/preflight_check.sh --level code --run-tests
```

CI（GitHub Actions）会执行 ruff / mypy / 单测 / JS 语法 / Shell 语法 / 前端 stub 冒烟 /
`preflight_check.sh --level code`，无 GPU/模型依赖。

## 4. 步骤 B：单卡标准级联 + 多卡门户 P1/P2

### 4.1 安装 Python 环境与项目模型

```bash
cd ~/Audio/simul-interpreter
./scripts/install_envs.sh                 # 创建 .venv/.venv-mt；现在会安装 modelscope==1.15.0
.venv/bin/python scripts/download_models.py all
# 可选：固定上游 revision（推荐记录到聊天/发布记录）
# .venv/bin/python scripts/download_models.py all --revision <commit>
```

- `download_models.py` 会把本次下载的 repo 列表、时间与 revision 写入
  `models/download_manifest.json`；未传 `--revision` 时记录 `revision_pinned: false`（上游漂移风险）。
- `modelscope` 已加入 `install_envs.sh`；脚本若发现缺失会提示用 `.venv/bin/python` 运行。
- 模型清单/大小/哈希见 [docs/model-manifest.md](docs/model-manifest.md)；约 21GB。

### 4.2 构建 audio.cpp（TTS + 流式 ASR）

audio.cpp 是第三方仓库，**不随本仓库分发**；请自行克隆到 `~/Audio/audio.cpp` 并 checkout 已验证提交：

```bash
git clone https://gitcode.com/gh_mirrors/au/audio.cpp.git ~/Audio/audio.cpp
git -C ~/Audio/audio.cpp checkout 11937ed
./scripts/build_audiocpp.sh                # 默认 qwen3_asr,qwen3_tts,confucius4_r2t2
# 只做 TTS（不需要流式级联）：
# ./scripts/build_audiocpp.sh --tts-only
# 4090 等非 3090 卡：脚本自动探测 compute capability，也可 --arch 89
# 自定义源码/CUDA/构建目录：--src --cuda-root --build-dir（或 SIMUL_AUDIO_CPP_HOME/CUDAToolkit_ROOT）
# 先看计划不构建：
./scripts/build_audiocpp.sh --dry-run
```

脚本会检查 CUDA/nvcc、GCC 13、CMake、Ninja（优先 `.venv/bin`、`~/.local/bin`、系统），
按 `nvidia-smi` 自动设置 `CMAKE_CUDA_ARCHITECTURES`，显式传 `CMAKE_MAKE_PROGRAM` 以兼容
`~/.local/bin` 不在 PATH 的情况，输出 `~/Audio/audio.cpp/build/cuda-rel/bin/audiocpp_server`
并打印 sha256。**注意**：

- TTS 服务使用 `qwen3_asr,qwen3_tts`；流式级联（Confucius4-R2T2）必须带 `confucius4_r2t2`；
  默认构建两者都包含。
- `install_envs.sh` 已安装 cmake 4.5.1/ninja 1.13.2；若用系统工具或自定义版本，请先确认
  `cmake --version` / `ninja --version` 与脚本提示。
- 本次提交已实际验证构建：`--dry-run` 通过；在独立构建目录 `/tmp/audiocpp-build-verify`
  用 CMake 4.5.1 / Ninja / nvcc / gcc-13 完整编译 553 个目标（链接成功，exit 0），产物
  `bin/audiocpp_server`（76MB，sha256 `23ca2209…`）；用 `config/audiocpp-stream-asr.json`
  启动后 `/health` 返回 `status=ok, git=11937ed, models=1`，GPU 约 6.2GB，说明相对路径
  与 `confucius4_r2t2` 家族均工作。**未覆盖**现有
  `~/Audio/audio.cpp/build/cuda-rel/bin/audiocpp_server`（sha256 `29d66563…`，旧构建环境
  产物）；两者源码 commit 均为 `11937ed`，见 `docs/model-manifest.md`。

### 4.3 Ollama / MT

- 传统单卡：安装 Ollama 并启动系统服务，然后 `./scripts/install_ollama_mt.sh` 导入
  `simul-hy-mt2-7b-q4`。
- 多卡门户 P2：可使用用户级 Ollama；首次启动会从 `models/Hy-MT2-7B-GGUF/Hy-MT2-7B-Q4_K_M.gguf`
  自动导入到 `~/.local/share/simul-multi-gpu/ollama`。
- 不用 Ollama 的回退：`SIMUL_MT_BACKEND=transformers` + 已下载的 Hy-MT2-1.8B（质量档不同）。

### 4.4 配置与启动

```bash
# 本地免认证可跳过；远程按 docs/deployment.md 配置 Caddy/令牌
# 可选 env 文件 ~/.config/simul-interpreter.env（chmod 600）：
#   SIMUL_ACCESS_TOKEN=...
#   SIMUL_GPU_POOL=0
#   SIMUL_IDLE_TTL_SECONDS=600
#   SIMUL_SHARED_INFRA=1          # 开启 P2 共享推理层（opt-in）

# 传统单卡 profile：
./scripts/install_services.sh
./scripts/use_cascade_stack.sh --enable     # 或 use_simul_stack.sh / use_cosyvoice_stack.sh

# 多卡门户：
./scripts/use_multi_gpu_stack.sh            # 浏览器打开 http://127.0.0.1:8765
```

- **流式 ASR 配置**：`config/audiocpp-stream-asr.json` 已改为相对路径
  `../../cascade-research/weights/Confucius4-R2T2`（相对 `config/` 解析，等价于
  `~/Audio/cascade-research/...`）。换机器/自定义工作区时，可设 `SIMUL_STREAM_ASR_HOME`
  或 `SIMUL_STREAM_ASR_CONFIG` 指向自己的配置；门户 runtime 会按 `SIMUL_STREAM_ASR_MODEL_PATH`
  生成自己的配置。
- 自检：`./scripts/preflight_check.sh --level cascade`；启动后 `./scripts/acceptance_check.sh`。
- 浏览器验证：

```bash
CHROME_BIN=/opt/google/chrome/chrome .venv/bin/python scripts/frontend_portal_smoke.py
```

### 4.5 P2 共享推理层（可选）

在 env 里设 `SIMUL_SHARED_INFRA=1` 后重启门户。预算：infra 7.5GB + cascade 14 / stream 5.2 /
cosy 8.8 / simul 16GB；单卡实测 stream+cosy 同时 active（约 21.1GB）；3 卡预算可装四套
（scheduler 模拟测试）。详见 [docs/multi-gpu.md](docs/multi-gpu.md) §5.6。

## 5. 步骤 C：五种模式全量（外部工作区）

新增了外部资产准备脚本（2026-12-25）：

```bash
# 查看每个权重/代码的来源、ModelScope 可用性、固定 revision 与许可
.venv/bin/python scripts/prepare_external.py --list-sources

# 可直接从 ModelScope 下载（固定 revision + 关键文件 SHA-256 校验）：
.venv/bin/python scripts/prepare_external.py --only cosy,confucius,seamless
# 若目标机只能连 ModelScope，Simul 权重（HF-only）与全部代码仓库需离线/内部镜像：
#   打包机：./scripts/pack_external_bundle.sh    -> dist/external-bundle/
#   目标机：.venv/bin/python scripts/prepare_external.py \
#             --code-bundle /path/external-code.tar.gz --simul-bundle /path/simul-weights.tar.gz
#   或上传到内部 ModelScope 仓库后：--code-model ORG/REPO --simul-model ORG/REPO --simul-file simul-weights.tar.gz
#   若目标机能访问 hf-mirror：不需要权重网盘/离线包，直接
#   .venv/bin/python scripts/prepare_external.py --only simul --simul-hf --allow-git
#   （HF 固定 revision 3985b55b…，hf-mirror 下载后校验 36 个文件；代码从 GitHub 按 commit clone）
#   pack 产物：simul-weights.tar.gz（18G→约15G，排除 .cache）、external-code.tar.gz（141M）；
#   Simul venv 可另打包：tar --use-compress-program='pigz -p $(nproc)' -C ~/Audio/e2e-repro/simuls2st/envs -cf simul-env.tar.gz inference
#   目标机恢复 Simul：prepare_external.py --only simul --code-bundle ... --simul-bundle ...
```

固定 revision 与许可归档：`config/model_revisions.json`、`THIRD_PARTY_LICENSES.md`、`licenses/`；
完整来源/仅 ModelScope 方案见 [docs/model-sources.md](docs/model-sources.md)。

> **仅 ModelScope 的重要限制**：SimulS2ST-Omni 权重不在 ModelScope（HF-only）；audio.cpp、
> CosyVoice、seamless_communication、SimulS2ST-Omni 四个代码仓库不在 ModelScope；Python 包、
> PyTorch CUDA wheel、CUDA 工具链与系统依赖也不在 ModelScope。仅放行 ModelScope 时，模型
> 权重可固定 revision 下载，但代码/Simul 权重需离线包或内部 ModelScope 镜像，Python 环境需
> 内部 PyPI/离线 wheels/预置环境。官方 Confucius4-R2T2 `MODEL_LICENSE` 也不在 ModelScope
> （需单独带入；见 `licenses/Confucius4-R2T2.MODEL_LICENSE.MISSING.md`）。

仓库不包含以下工作区/权重的一键安装；按对应文档准备后，运行
`./scripts/preflight_check.sh --level all` 应无 FAIL：

| 模式/资产 | 外部路径 | 说明与文档 |
|---|---|---|
| CosyVoice3 方言/克隆 | `~/Audio/cascade-research/{envs/cosyvoice,repos/CosyVoice,weights/Fun-CosyVoice3-0.5B-2512}` | transformers 4.51.3；应用 `patches/cosyvoice/local.patch`；见 [docs/cosyvoice-mode.md](docs/cosyvoice-mode.md) |
| 流式级联 | `~/Audio/cascade-research/weights/Confucius4-R2T2` + 含 `confucius4_r2t2` 的 audio.cpp | 见 [docs/cascade-stream-mode.md](docs/cascade-stream-mode.md)；NetEase 许可 |
| SeamlessStreaming | `~/Audio/e2e-repro/seamless_streaming` | Python 3.9 + fairseq2 + 模型；见 [docs/e2e-reproduction-2026-12-22.md](docs/e2e-reproduction-2026-12-22.md)；CC-BY-NC-4.0 |
| SimulS2ST-Omni | `~/Audio/e2e-repro/simuls2st` | 见 [docs/simuls2st-mode.md](docs/simuls2st-mode.md)；仅中英 |
| 历史研究脚本 | `scripts/research/` | 路径可通过 `SIMUL_PROJECT_ROOT`、`SIMUL_RESEARCH_ROOT`、`SIMUL_EVAL_DATA_ROOT` 覆盖 |

上述权重/代码 **不随仓库分发**；请自行从上游获取、核对许可，并保留许可原文。外部目录
布局默认是 `~/Audio/...`；脚本/systemd 仍大量假设这一布局，换路径需同时调整 env、脚本与
`config/`（见 deployment §9.5）。

## 6. 步骤 D：多卡（3 卡 / 8×4090）

- `./scripts/preflight_check.sh --level multi-gpu` 要求检测到至少 3 张 >=23GB GPU；8 卡为完整目标。
- 允许卡：`SIMUL_GPU_POOL=0,1,2` 或 `SIMUL_GPU_POOL_FILE=...`；动态增删卡用文件（自动探测不热更新）。
- 部署：`./scripts/use_multi_gpu_stack.sh`；P1 一卡一 bundle；P2 `SIMUL_SHARED_INFRA=1` 可同卡共置。
- 真实多卡上机需额外验证：每卡实际显存峰值、动态删卡 drain、OOM/重启、压力驱逐、TTL、
  `/api/multi-gpu/status` 与管理面板、每用户配额/排队、`acceptance_check.sh`。
- **当前仓库只验证过单卡 3090；P2 3 卡全热是预算推算 + 模拟调度测试，不是真实多卡验收。**

## 7. 数据、基准与历史数字

- 基准素材在 `scripts/fixtures/benchmark/`（5 WAV + cases.json，已入库）；2026-12-21 原始
  非真人音频已丢失，现有为重建；历史 865.2/922.8ms 不能与重建用例逐毫秒对齐。
- 评测数据集在 `data/eval/`，不入库；用 `scripts/fetch_eval_data.py` 等重新下载（见 deployment §9.6）。
- 精确首音/显存/冷启动受 GPU、驱动、模型 revision、负载影响；换机后重跑基准与验收。

## 8. 本次已修掉的缺口 vs 仍存在的缺口

**已修（本轮及上一轮）**

- 新增 `scripts/prepare_external.py`：按 `config/model_revisions.json` 从 ModelScope 固定 revision
  下载 CosyVoice3/Confucius/Seamless 并校验；支持离线 `--code-bundle`/`--simul-bundle`、内部
  ModelScope `--code-model`/`--simul-model`；自动归档 code bundle 里的 `MODEL_LICENSE`。
- 新增 `scripts/pack_external_bundle.sh`：生成 `external-code.tar.gz`（约 141MB）与
  `simul-weights.tar.gz`（约 18GB），供仅 ModelScope 目标机使用；已实测 code bundle 打包/解包
  与 CosyVoice 补丁检测。
- 新增 `config/model_revisions.json`（6 项目模型 + 4 外部权重固定 revision/关键文件 sha256 +
  4 个代码 commit）、`THIRD_PARTY_LICENSES.md`、`licenses/`（23 个许可/模型卡/清单文件）与
  `docs/model-sources.md`；本地关键权重哈希与 ModelScope 固定 revision 文件哈希逐一比对通过。
- `download_models.py` 默认使用锁文件 revision，支持 `--verify`/`--dry-run`、写 manifest。
- `config/audiocpp-stream-asr.json`：个人绝对路径 → 相对路径（`../../cascade-research/...`），
  保留 `SIMUL_STREAM_ASR_CONFIG`/`SIMUL_STREAM_ASR_MODEL_PATH` 覆盖；自检会验证解析。
- `scripts/research/*.py`：去掉 `/home/zhouchenghao/...` 硬编码，改用 `SIMUL_PROJECT_ROOT` /
  `SIMUL_RESEARCH_ROOT` / `SIMUL_EVAL_DATA_ROOT`，默认 `~/Audio/...`。
- `docs/benchmarks/*.json`：历史记录中的 `/home/zhouchenghao/Audio` 归一为 `~/Audio`（原始
  记录语义不变；研究性旧报告里的本地路径保留为历史证据）。
- `scripts/install_envs.sh`：补 `modelscope==1.15.0`；`download_models.py` 增加 `--revision`
  与 `models/download_manifest.json`；自检会检查 `modelscope`、revision 状态。
- 新增 `scripts/build_audiocpp.sh`（自动架构/CUDA/GCC13/CMake 检测、TTS/全量、`--dry-run`）和
  `scripts/preflight_check.sh`（code/cascade/all/multi-gpu 四级自检）。
- 新增本 `REPRODUCING.md`；README/deployment/model-manifest/相关模式文档已交叉链接。

**仍存在（不能靠代码消掉，或需要上游/硬件）**

| 缺口 | 原因/现状 | 建议 |
|---|---|---|
| SimulS2ST-Omni 权重不在 ModelScope | HF-only（18GB）；`prepare_external.py` 已支持 `--simul-bundle`/`--simul-model` | 打包带入或上传内部 ModelScope 镜像 |
| 四个代码仓库不在 ModelScope | audio.cpp/CosyVoice/seamless_communication/SimulS2ST-Omni；`pack_external_bundle.sh` + `prepare_external.py` 已支持离线包/内部镜像 | 打包带入或内部 ModelScope 仓库；`--allow-git` 仅限能出公网的机器 |
| 外部 Python 环境 | Cosy/Seamless/Simul 独立 env 的 pip 依赖不在 ModelScope | 内部 PyPI 镜像/离线 wheelhouse/预置 venv 包；`prepare_external.py` 不创建 env |
| 官方 Confucius MODEL_LICENSE | ModelScope 仓库无该文件、GitHub raw 不可达 | 从可访问 GitHub 的机器带入 `licenses/Confucius4-R2T2.MODEL_LICENSE`；当前已记录 MISSING 说明 |
| 依赖 lockfile | 多套 venv + system-site-packages，未全量锁定（cmake/ninja/modelscope 已 pin） | 导出网关/MT/Cosy 等环境 lock；补 CUDA/torch 组合矩阵 |
| 真实 8×4090/3 卡验收 | 仅单卡 3090 + 模拟调度 | 在目标机器跑 `--level multi-gpu`、验收与压测，记录显存/OOM/动态删卡 |
| 历史基准/原始音频 | 原始非真人音频丢失；数字随硬件漂移 | 以 fixtures + 本机复测为准；保留重建说明 |
| 项目 LICENSE | 仓库无项目级 LICENSE | 由项目负责人选择并补 LICENSE；第三方已在 `licenses/` 归档 |
| 多卡/P2 限制 | 只共享 infra；ASR/Cosy/Seamless/Simul 仍每 bundle；无每模式副本 | 见 docs/multi-gpu.md §9/§10 |

## 9. 上机自检顺序

```bash
./scripts/preflight_check.sh --level code          # 先确认仓库/Python
./scripts/preflight_check.sh --level cascade       # 单卡资产与运行时
./scripts/preflight_check.sh --level all           # 五模式全量
./scripts/preflight_check.sh --level multi-gpu     # 3/8 卡目标（单卡会 FAIL）
./scripts/preflight_check.sh --level cascade --run-tests
./scripts/acceptance_check.sh                      # 服务已启动时
```

自检只做静态/轻量探测；通过后仍需跑 `acceptance_check.sh`、`frontend_smoke.py` /
`frontend_portal_smoke.py` 与真实会话验证。遇到不明确项，以
[docs/deployment.md §9](docs/deployment.md#9-完全复现的边界环境模型下载库版本与外部资产)
和 [docs/model-manifest.md](docs/model-manifest.md) 为准。

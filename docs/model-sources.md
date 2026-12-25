# 模型权重来源、版本固定与“仅 ModelScope”环境方案

本文回答两个问题：

1. 五种模式的模型权重/代码到底从哪里下载？
2. 如果目标服务器**只能连 ModelScope**，哪些能直接下、哪些必须离线带入/内部镜像？

版本锁定与许可归档见 [`config/model_revisions.json`](../config/model_revisions.json)、
[`THIRD_PARTY_LICENSES.md`](../THIRD_PARTY_LICENSES.md)、[`licenses/`](../licenses/)；
操作步骤见 [REPRODUCING.md](../REPRODUCING.md)；缺口清单见 [deployment.md §9](deployment.md)。

## 1. 权重与代码来源总表

| 组件 | 权重来源（ModelScope？） | 权重固定 revision | 代码来源（ModelScope？） | 许可 |
|---|---|---|---|---|
| **标准级联** Qwen3-ASR-0.6B/1.7B、Qwen3-TTS-0.6B/1.7B、Hy-MT2-1.8B | **ModelScope** `Qwen/*`、`Tencent-Hunyuan/*`（是） | `4ce9cc72…` / `a04930db…` / `70b27488…` / `54dfa57e…` / `9ea253f0…` | 本仓库网关/引擎代码 | Apache-2.0 |
| **Hy-MT2-7B Q4（Ollama/GGUF）** | **ModelScope** `Tencent-Hunyuan/Hy-MT2-7B-GGUF`（是） | `7019bb81…` | Ollama（另行安装） | Apache-2.0 |
| **流式级联** Confucius4-R2T2 | **ModelScope** `netease-youdao/Confucius4-R2T2`（是） | `56211a5a…` | audio.cpp（GitCode/GitHub，**否**）+ 本仓库 | 权重 **NetEase**；代码 Apache-2.0 |
| **CosyVoice 方言/克隆** Fun-CosyVoice3-0.5B-2512 | **ModelScope** `FunAudioLLM/Fun-CosyVoice3-0.5B-2512`（是） | `9f9c56f2…` | CosyVoice（GitHub，**否**）+ 本地补丁 | Apache-2.0（权重仓库仅 README，需复核） |
| **SeamlessStreaming** | **ModelScope** `facebook/seamless-streaming`（是） | `45e8cae8…` | seamless_communication（GitHub，**否**） | CC-BY-NC-4.0（非商用） |
| **SimulS2ST-Omni** | **HuggingFace** `HA-SA-ki/SimulS2ST-Omni`（**ModelScope 无，404**）；构建机可走 **hf-mirror** | HF commit `3985b55bec99d2069a6c0860cbb4311989724768`；权重 `MANIFEST.sha256` 36 文件 | SimulS2ST-Omni（GitHub，**否**） | 权重 Apache-2.0；代码 MIT |
| **audio.cpp（TTS/流式 ASR 框架）** | 无权重；由源码构建 | — | `gitcode.com/gh_mirrors/au/audio.cpp`（上游 GitHub `0xShug0/audio.cpp`，**否**）@ `11937ed` | Apache-2.0 |
| **Seamless 代码** | — | — | `facebookresearch/seamless_communication` @ `bbef466f`（**否**） | CC-BY-NC-4.0 + MIT / Seamless Licensing Agreement |
| **CosyVoice 代码** | — | — | `FunAudioLLM/CosyVoice` @ `06becc8`（**否**） | Apache-2.0 |
| **SimulS2ST 代码** | — | — | `hasaki321/SimulS2ST-Omni` @ `6b591719`（**否**） | MIT |
| **Python 依赖 / PyTorch CUDA / CUDA 工具链 / 系统包** | — | — | PyPI、download.pytorch.org、NVIDIA、apt（**均不在 ModelScope**） | 各自许可 |

说明：

- 上表“是/否”针对 **2026-12-25** 实际查询结果（ModelScope API；`HA-SA-ki/SimulS2ST-Omni` 返回
  HTTP 404）。上游后续若增加镜像，以实际查询为准。
- 研究候选 FireRedASR2-AED、Index-Translate-2B（HF）当前未使用，不在复现必需列表。
- CosyVoice 的可选 `iic/CosyVoice-ttsfrd` 在 ModelScope 上（用于文本正则化；当前 5.1GB 权重
  布局未依赖它，未纳入 `prepare_external.py`）。
- `modelscope` Python 包本身与 Python 环境仍需先安装（来自内部 PyPI 镜像/离线 wheel/系统镜像）。

## 2. 仅 ModelScope 网络时：能做什么、缺什么

**可以直接从 ModelScope 拉取（已固定 revision + 关键文件 SHA-256 校验）**

- 项目 6 个模型：Qwen3-ASR 0.6B/1.7B、Qwen3-TTS 0.6B/1.7B、Hy-MT2-1.8B、Hy-MT2-7B-GGUF。
- 外部权重 3 个：Fun-CosyVoice3-0.5B-2512、Confucius4-R2T2、facebook/seamless-streaming。
- 命令：`.venv/bin/python scripts/download_models.py all --verify`；
  `.venv/bin/python scripts/prepare_external.py --only cosy,confucius,seamless`（或 `--only all --skip-simul`）。

**ModelScope 不提供、必须离线带入或内部镜像**

1. **SimulS2ST-Omni 权重**（HF-only，源目录约 18GB；排除 `.cache` 后压缩约 15GB）：
   - **首选（目标能访问 hf-mirror）**：`--simul-hf` 从 `https://hf-mirror.com` 按固定 HF
     commit `3985b55b…` 下载并校验 36 个文件；不需要网盘。构建机已验证 hf-mirror API 与小文件
     按该 revision 下载；HF 直连在构建机不可达。
   - 或 `pack_external_bundle.sh` 打成 `simul-weights.tar.gz`，目标机 `--simul-bundle`；
   - 或上传到内部 ModelScope 模型仓库，目标机 `--simul-model ORG/REPO [--simul-file ...]`。
   源目录：`~/Audio/e2e-repro/simuls2st/cache/weights`，必须带 `MANIFEST.sha256`。
2. **四个代码仓库**（audio.cpp、CosyVoice、seamless_communication、SimulS2ST-Omni）：
   `pack_external_bundle.sh --code-only` 生成 `external-code.tar.gz`（约 141MB，含 MANIFEST 与
   CosyVoice 补丁后的工作树）；目标机 `--code-bundle`，或上传内部 ModelScope 仓库后用 `--code-model`。
   - `--allow-git` 可让脚本直接 clone GitHub/GitCode，但仅适用于能出公网的机器。
3. **Python 环境/依赖**：Simul 的 `envs/inference` 仅 515MB（打包约 138MB），但它是
   `--system-site-packages` venv（pyvenv.cfg 指向 `/usr/bin/python3.12` 与源机路径），跨用户/
   路径需修 pyvenv.cfg 或用内部 PyPI 重建；CosyVoice（transformers 4.51.3）、Seamless（Python 3.9 + fairseq2）、
   Simul（独立 env）、项目 `.venv` 的 PyPI/PyTorch/CUDA 依赖都不在 ModelScope。仅放行 ModelScope
   时无法从零 `pip install`；需要：
   - 内部 PyPI 镜像/离线 wheelhouse，或
   - 在能联网的机器做好 venv 后打包带入（注意路径/可移植性），或
   - 使用包含驱动/CUDA/Python 依赖的基础镜像。
   `scripts/install_envs.sh`、`prepare_external.py` 只处理代码/模型/构建工具，不替代这些依赖。
4. **官方 Confucius4-R2T2 `MODEL_LICENSE`**：ModelScope 仓库不含该文件（只有 README 链接到
   GitHub raw）；仅 ModelScope 网络无法取到官方原文。需从可访问 GitHub 的机器把
   `MODEL_LICENSE` 放到 `licenses/Confucius4-R2T2.MODEL_LICENSE`（`prepare_external.py` 可从
   code bundle/内部 ModelScope 快照中自动归档）；见
   [`licenses/Confucius4-R2T2.MODEL_LICENSE.MISSING.md`](../licenses/Confucius4-R2T2.MODEL_LICENSE.MISSING.md)。

## 3. 推荐流程（线上打包 → 仅 ModelScope 目标机）

**在能访问 GitHub/HF/ModelScope 的机器（打包机）**

```bash
cd ~/Audio/simul-interpreter
# 1) 打包代码 + Simul 权重（代码约 141MB；Simul 权重约 18GB，耗时取决于磁盘/CPU）
./scripts/pack_external_bundle.sh                  # -> dist/external-bundle/
# 2) 下载官方 Confucius MODEL_LICENSE 放入 licenses/Confucius4-R2T2.MODEL_LICENSE，
#    然后重新 pack（或单独拷贝该文件到目标机 licenses/）
# 3) 准备 Python 离线环境/内部 PyPI 镜像（不在 ModelScope；按团队基础设施处理）
```

**上传到内部 ModelScope（可选，替代文件拷贝）**

在你们可用的 ModelScope 命名空间创建一个模型仓库（例如 `ORG/simul-external`），上传：

- `external-code.tar.gz`
- `simul-weights.tar.gz`
- `Confucius4-R2T2.MODEL_LICENSE`（可选但强烈建议）

目标机只需要能访问 ModelScope 与你们的内部 PyPI/文件通道。

**在仅 ModelScope 的目标机**

```bash
# 前提：Python 3.12 + CUDA PyTorch 已就绪；内部 PyPI/离线 wheel 可安装 requirements
./scripts/install_envs.sh                     # 含 modelscope、cmake、ninja
.venv/bin/python scripts/download_models.py all --verify
# 方式 A：内部 ModelScope 仓库（--code-model/--simul-model）
.venv/bin/python scripts/prepare_external.py \
  --code-model ORG/simul-external \
  --simul-model ORG/simul-external --simul-file simul-weights.tar.gz
# 方式 B：目标能访问 hf-mirror（不需要 Simul 权重网盘）
# .venv/bin/python scripts/prepare_external.py --only simul --simul-hf --allow-git
# 方式 C：文件带入
# .venv/bin/python scripts/prepare_external.py \
#   --code-bundle /path/external-code.tar.gz --simul-bundle /path/simul-weights.tar.gz
./scripts/build_audiocpp.sh
# 另外预置 Cosy/Seamless/Simul 外部 env（离线 venv 包/内部镜像；本脚本不创建）
./scripts/preflight_check.sh --level all
./scripts/acceptance_check.sh
```

- `prepare_external.py` 会验证关键文件 SHA-256；已有的正确资产会跳过；`--force` 重下，
  `--dry-run` 只打印计划，`--only cosy,confucius,seamless` 可只准备可在 ModelScope 下载的部分。
- 若内部 ModelScope 仓库中的代码包命名不同，用 `--code-file` 指定（默认 `external-code.tar.gz`）。
- `prepare_external.py --list-sources` 可随时打印来源与 ModelScope 可用性。

## 4. 版本固定与校验

- `config/model_revisions.json` 记录：ModelScope repo、`master` commit SHA、关键文件 SHA-256、
  许可/归档路径、外部代码 commit、ModelScope 可用性。2026-12-25 核对时本地全部关键文件与
  固定 revision 的上游文件哈希一致。
- `download_models.py` 默认使用锁文件里的 revision；`--verify` 校验关键文件；`--revision`
  可显式覆盖；写 `models/download_manifest.json`。
- `prepare_external.py` 对 ModelScope 模型默认按锁文件 revision 下载并校验 key files；
  Simul 用 bundle/内部镜像，并按 `MANIFEST.sha256` 全量校验（36 个文件）。
- 本会话验证范围：ModelScope API 的 revision/文件哈希与本地逐一比对通过；`revision=<sha>` 的
  文件 API 可访问；**未在全新机器上实际重下 21GB+18GB 权重做端到端下载计时**；首次在目标机
  执行 `download_models.py --verify` / `prepare_external.py` 时请观察下载与校验日志。
- 当前仍缺：ModelScope/PyPI 上游未来的不可变性依赖 commit pin（已 pin），但 Python 依赖无
  lockfile；Confucius 官方许可原文待补；项目自身 LICENSE 待定。

## 5. 许可提醒

- SeamlessStreaming：**CC-BY-NC-4.0，非商用**；上线/对外前必须评估。
- Confucius4-R2T2：权重为 **NetEase Model Use License Agreement**（非 Apache；商用门槛/限制见
  官方原文）；代码 Apache-2.0。补齐官方原文前不要对外分发权重。
- CosyVoice3：代码 Apache-2.0；权重仓库无独立 LICENSE，按上游模型卡复核。
- Qwen3：模型仓库仅 README 声明 `apache-2.0`；Hy-MT2：`LICENSE.txt` Apache-2.0。
- SimulS2ST-Omni：代码 MIT、权重 Apache-2.0（README/License 节）。
- 详见 [`THIRD_PARTY_LICENSES.md`](../THIRD_PARTY_LICENSES.md) 与 [`licenses/`](../licenses/)。

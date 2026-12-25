# 模型、许可与路径清单（2026-12-25）

本清单记录当前工作区实际使用的模型/权重/二进制、来源、本地路径、体积、许可证据和
sha256，以及本轮清理结果。**不是法律意见**；对外分发或商用前请按各上游许可原文复核。
权重不纳入 Git；路径中的 `~` 指 `/home/zhouchenghao`（本机）。**固定 revision、关键文件
sha256、ModelScope 可用性与外部代码 commit 现在统一记录在
[`config/model_revisions.json`](../config/model_revisions.json)**；许可/模型卡归档在
[`licenses/`](../licenses/) 与 [`THIRD_PARTY_LICENSES.md`](../THIRD_PARTY_LICENSES.md)；
权重来源与“仅 ModelScope”方案见 [`docs/model-sources.md`](model-sources.md)。

## 1. 各 profile 实际加载的组件

| Profile / 模式 | ASR / 翻译 / TTS | 说明 |
|---|---|---|
| `cascade`（级联 + Seamless） | Qwen3-ASR-1.7B；Hy-MT2-7B Q4（Ollama）；audio.cpp Qwen3-TTS 0.6B；可选 SeamlessStreaming | 标准级联；Python Qwen3-TTS 与 Hy-MT2-1.8B 为回退 |
| `cosyvoice`（方言/音色克隆） | Qwen3-ASR-0.6B（engine 默认，unit 未设 `SIMUL_ASR_MODEL`）；Hy-MT2-7B Q4；CosyVoice3 0.5B | 不加载 Seamless/audio.cpp |
| `cascade-stream`（流式同传） | Confucius4-R2T2（audio.cpp，8094）；Hy-MT2-7B Q4；audio.cpp Qwen3-TTS 0.6B | 实验模式；权重为 NetEase 许可 |
| `simul`（SimulS2ST-Omni） | 外部 `~/Audio/e2e-repro/simuls2st`（独立环境/权重） | 仅中英；非当前默认 |
| 回退/质量对照 | Qwen3-ASR-1.7B/0.6B、Qwen3-TTS-1.7B、Hy-MT2-1.8B | 通过 env/config 切换；见 `config/audiocpp-server.1.7b.json` |

当前运行 profile：`cascade-stream`（无认证，临时 token 已删除）。

## 2. 仓库内模型（`~/Audio/simul-interpreter/models`，约 21GB）

| 模型 | 本地路径 | 上游 / 下载来源 | 体积 | 许可证据 | 主权重 sha256 |
|---|---|---|---:|---|---|
| Qwen3-ASR-0.6B | `models/Qwen3-ASR-0.6B` | ModelScope `Qwen/Qwen3-ASR-0.6B`（`scripts/download_models.py`） | 1.8G | README frontmatter `license: apache-2.0` | `model.safetensors` = `79d6cbd4…0323ea` |
| Qwen3-ASR-1.7B | `models/Qwen3-ASR-1.7B` | ModelScope `Qwen/Qwen3-ASR-1.7B` | 4.4G | README `apache-2.0` | `model-00001` = `a4cd1f1a…8608d6`；`model-00002` = `6e0b9d9e…929ccfc` |
| Qwen3-TTS-12Hz-0.6B-CustomVoice | `models/Qwen3-TTS-12Hz-0.6B-CustomVoice` | ModelScope `Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice` | 2.4G | README `apache-2.0` | `model.safetensors` = `bc3c7e78…0fa2adb` |
| Qwen3-TTS-12Hz-1.7B-CustomVoice | `models/Qwen3-TTS-12Hz-1.7B-CustomVoice` | ModelScope `Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice` | 4.3G | README `apache-2.0` | `model.safetensors` = `38b1d597…2f5137` |
| Hy-MT2-1.8B | `models/Hy-MT2-1.8B` | ModelScope `Tencent-Hunyuan/Hy-MT2-1.8B` | 3.9G | `LICENSE.txt`：Apache-2.0 | `model.safetensors` = `29e9117a…4762e5` |
| Hy-MT2-7B-GGUF | `models/Hy-MT2-7B-GGUF` | ModelScope `Tencent-Hunyuan/Hy-MT2-7B-GGUF`（Q4_K_M） | 4.4G | `LICENSE.txt`：Apache-2.0 | `Hy-MT2-7B-Q4_K_M.gguf` = `9f962565…9f77b` |

- 配置中的 `transformers_version`：Qwen3-ASR 为 4.57.6；Qwen3-TTS 为 4.57.3；
  Hy-MT2-1.8B 为 4.57.6；实际网关环境 torch 2.7.1+cu128 / transformers 4.57.6。
- **Ollama 常驻模型**：`simul-hy-mt2-7b-q4`（ID `feb96b79eeae`，4.6GB，
  `~/.ollama/models`）。`ollama show --modelfile` 的 FROM blob 为
  `sha256-9f962565…9f77b`，与上表 GGUF 的 sha256 一致；许可沿用 Hy-MT2-7B-GGUF
  Apache-2.0。`models/Hy-MT2-7B-GGUF` 是本地 GGUF 源文件，Ollama 另有一份副本。
- 权重为 2026-12-17/21 下载；2026-12-25 核对本地关键文件 sha256 与 ModelScope 固定 revision
  （见 `config/model_revisions.json`）**全部一致**；`download_models.py` 现默认按锁文件 revision
  下载并支持 `--verify`。

## 3. 研究/可选权重（`~/Audio/cascade-research/weights`，清理后约 18GB）

| 模型 | 本地路径 | 来源 | 体积 | 许可证据 | 使用状态 / sha256 |
|---|---|---|---:|---|---|
| Confucius4-R2T2 | `weights/Confucius4-R2T2` | ModelScope `netease-youdao/Confucius4-R2T2@master`（下载日志 2026-12-24）；base `Qwen/Qwen3-ASR-1.7B` | 3.9G | README frontmatter `license: other`、`license_name: netease-model-use-license-agreement`、`license_link`；代码 Apache-2.0 | **cascade-stream 使用**；`model.safetensors` = `cc4d5324…4610dc`。**非 Apache，需复核 MODEL_LICENSE** |
| Fun-CosyVoice3-0.5B-2512 | `weights/Fun-CosyVoice3-0.5B-2512` | ModelScope/HF `FunAudioLLM/Fun-CosyVoice3-0.5B-2512`；CosyVoice 仓库 `06becc8` | 5.1G（清理后） | 代码仓库 LICENSE Apache-2.0；研究记录标为 Apache-2.0；权重目录**无独立 LICENSE 文件**，按上游模型卡复核 | **cosyvoice 使用**；`llm.pt`=`69f43bd5…f5a24970`、`flow.pt`=`a6fab32a…b608e4b`、`hift.pt`=`b279d764…b87a65`、`speech_tokenizer_v3.onnx`=`23236a74…b9208d`、`campplus.onnx`=`a6ac6a63…f4d73` |
| FireRedASR2-AED | `weights/FireRedASR2-AED` | HF `FireRedTeam/FireRedASR2-AED` | 4.5G | README `Apache License 2.0` | 研究候选，**当前未使用**（可清理候选） |
| Index-Translate-2B | `weights/Index-Translate-2B` | HF `IndexTeam/Index-Translate-2B` | 4.3G | README `apache-2.0` | 研究候选，**当前未使用**（可清理候选） |

- 本地 CosyVoice 补丁保存于 [patches/cosyvoice/local.patch](../patches/cosyvoice/local.patch)
  （`frontend.py` 的 `COSYVOICE_DISABLE_WETEXT`、`llm.py` 的 float32 Qwen2Encoder）；
  研究 checkout 上游提交 `06becc8476ae40d1cb9afe8143e7311e650a301c`。
- CosyVoice 运行环境：Python 3.12 + 固定 `transformers==4.51.3`、`wetext==0.0.4`、
  `soundfile==0.12.1`、`pykakasi==2.3.0`，torch 来自用户站点 2.7.1；5.x 会输出乱码。
- `~/Audio/cascade-research/config/audiocpp-confucius.json` 为研究时配置；生产配置是
  仓库内 `config/audiocpp-stream-asr.json`（权重已改为相对路径 `../../cascade-research/...`，见 §6）。

## 4. 原生二进制

| 组件 | 路径 / 来源 | 版本 | 许可 | 备注 |
|---|---|---|---|---|
| audio.cpp | `~/Audio/audio.cpp`（git `https://gitcode.com/gh_mirrors/au/audio.cpp.git`） | commit `11937ed2273f39de948d4b2b4ab5a1d63a1eb5ab`（2026-12-16）；本地 checkout 干净 | Apache-2.0（Copyright 2026 ShugoAI LLC） | `build/cuda-rel/bin/audiocpp_server` 76M，sha256 `29d66563…0d4ea3`；含 `confucius4_r2t2` 家族。旧二进制 `audiocpp_server.bak-11937ed` 76M，sha256 `7289c768…8ea0`，保留作回退 |
| Caddy | `~/.local/bin/caddy` | v2.11.9 | Apache-2.0（上游） | 仅远程验收实验用，已验证后停止；示例见 `deploy/Caddyfile*.example` |

## 5. 外部 profile 工作区（不随仓库分发）

| 工作区 | 体积 | 来源/版本 | 许可 | 说明 |
|---|---:|---|---|---|
| `~/Audio/e2e-repro/seamless_streaming` | 15G（`modelscope_weights` 7.5G） | `facebookresearch/seamless_communication` commit `bbef466f…`；本地 `code/LICENSE` 为 **CC-BY-NC 4.0** | 代码 CC-BY-NC 4.0；权重/模型许可按上游（研究用途） | SeamlessStreaming 模式；**非商用**，上线前必须复核 |
| `~/Audio/e2e-repro/simuls2st` | 19G（`cache` 18G） | 来源 README 标 `SimulS2ST-Omni Authors`；代码 MIT、权重 Apache-2.0（README License 节） | 代码 MIT；权重 Apache-2.0 | SimulS2ST 模式；仅中英 |
| `~/Audio/e2e-repro/s3-s2st` 等 | 40G+ | 研究候选 | 见各自上游 | 非当前 profile；可清理候选 |

> 上表外部工作区只做了本地 README/LICENSE 检查，未逐文件核对权重来源与哈希。

## 6. 可复现性缺口与建议

> 部署视角的完整复现边界（环境/下载/库版本/许可/自检）见
> [deployment.md §9](deployment.md#9-完全复现的边界环境模型下载库版本与外部资产)。

1. `scripts/download_models.py` 现已支持 `--revision <commit>` 并写
   `models/download_manifest.json`（记录 repo/revision/时间）；**上游 commit 仍待确认**，
   未指定时 manifest 标记 `revision_pinned: false`；文件级 sha256 自动校验仍待补。
   操作手册见 [REPRODUCING.md](../REPRODUCING.md)。
2. `scripts/install_envs.sh` 现安装 `modelscope==1.15.0`；`.venv-mt` 仍依赖系统
   site-packages；依赖版本未完全固定（无 lockfile）。CosyVoice 环境用 4.51.3、网关用
   4.57.6，须用独立环境。
3. Hy-MT2 加载使用 `trust_remote_code=True`（模型卡要求），应对模型代码来源做审查
   并固定 revision；上游 `Hy-MT2` 仓库的远程代码是主要供应链面。
4. **已修**：`config/audiocpp-stream-asr.json` 的 `path` 改为相对路径
   `../../cascade-research/weights/Confucius4-R2T2`（相对 `config/` 解析）；仍可用
   `SIMUL_STREAM_ASR_CONFIG`/`SIMUL_STREAM_ASR_HOME`/`SIMUL_STREAM_ASR_MODEL_PATH`
   覆盖；`scripts/research/*.py` 的绝对路径也改为 env/默认；`scripts/preflight_check.sh`
   会验证该路径可解析。历史研究报告中保留的 `/home/zhouchenghao` 仅作记录。
5. 研究权重 `Confucius4-R2T2` 的 `MODEL_LICENSE` 未随权重目录落盘（README 指向 GitHub
   URL）；对外提供前请下载并归档许可原文。CosyVoice 权重目录亦无独立 LICENSE。
6. **已补**：2026-12-25 通过 ModelScope API 获取各 repo 的 master commit SHA 与关键文件
   sha256，并与本地文件逐一比对通过（见 `config/model_revisions.json`）；
   `scripts/prepare_external.py` 可按固定 revision 下载外部模型并校验。
7. 许可归档：`licenses/` 已归档 23 个上游许可/模型卡/清单文件（见 `THIRD_PARTY_LICENSES.md`）；
   **仍缺**官方 Confucius4-R2T2 `MODEL_LICENSE`（不在 ModelScope、GitHub raw 不可达；记录在
   `licenses/Confucius4-R2T2.MODEL_LICENSE.MISSING.md`）以及项目自身 LICENSE（待负责人选择）。
8. audio.cpp 构建命令已沉淀为 `scripts/build_audiocpp.sh`（自动架构/CUDA/GCC13 检测，
   默认含 `confucius4_r2t2`，支持 `--tts-only`/`--dry-run`）；源码 commit `11937ed` 与
   二进制 sha256 见上表。本次在独立目录 `/tmp/audiocpp-build-verify` 实际完成 553 目标
   完整构建（exit 0，产物 sha256 `23ca2209…`，`/health` 加载 `confucius4_r2t2` 成功，
   GPU 约 6.2GB），**未覆盖**现有二进制 `29d66563…`。两者 commit 均为 `11937ed`；差异
   来自构建工具链/环境，故换工具链后请重新记录产物 sha256。

## 7. 本轮清理记录（2026-12-25）

- 删除 CosyVoice 遗留的 3 个未完成下载文件（`*.incomplete`，共约 1.7GB）：
  `flow.decoder.estimator.fp32.onnx.incomplete`、`llm.rl.pt.incomplete`、
  `speech_tokenizer_v3.batch.onnx.incomplete`；`cosyvoice3.yaml` 未引用，删除后模型
  仍可用（此前服务已多次正常加载）。CosyVoice 目录 6.8G → 5.1G，研究权重约 19.5G → 18G（清理后重新统计）。
- 删除本轮测试产物：`/tmp/chrome-cdp-*`、`/tmp/cdp_*`、`/tmp/simul-*` 测试 cookie/
  profile/acceptance 临时文件、旧 `/tmp/simul-cosyvoice-prompts`（旧版共享缓存）、
  `~/Audio/cascade-research/caddy-test`；Caddy 配置沉淀为仓库
  [deploy/Caddyfile.local-8443.example](../deploy/Caddyfile.local-8443.example)。
- 删除临时 `~/.config/simul-interpreter.env`；当前无认证、`cascade-stream` profile。
- 复测音频已沉淀到仓库 [scripts/fixtures/benchmark](../scripts/fixtures/benchmark/README.md)
  （约 676K），`/tmp/stream_zh.wav` 等临时测试音频已删除。
- 保留：研究日志 `~/Audio/cascade-research/logs`、`audio.cpp` 旧二进制备份、
  FireRed/Index 研究权重（共约 8.8G，未使用，可清理）。`/tmp` 下约 2.8G 的 pip/torch
  wheel 缓存不是本项目产物，未动。
- 磁盘：`/home` 1.9T 总量、约 672G 已用、1.1T 可用（清理前统计）。

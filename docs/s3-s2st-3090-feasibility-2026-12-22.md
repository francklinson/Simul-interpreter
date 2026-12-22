# S3-S2ST 4B streaming 在 RTX 3090 24GB 上的可行性实测

日期：2026-12-22
结论：**当前官方代码/权重配置在 RTX 3090 24GB 上跑不起来，瓶颈是显存，不是下载或依赖。**
实测环境：RTX 3090 24GB（驱动 570.211.01，`nvidia-smi` 报告可用 23.54 GiB；
桌面/浏览器常驻约 1.6 GiB）；host Python 3.12.3、torch 2.7.1+cu128。

## 已完成的工作

- 源码：GitHub `QwenAudio/S3-S2ST`（实际指向 `zhaoyx239/S3-S2ST`），
  sparse checkout 了推理所需目录，提交 `ac885a8`。
- 权重：ModelScope `zhaoyx239/S3-S2ST-4B-Streaming`，19.33GB；
  `tools/download_model.py --mode streaming` 校验 31 个文件后安装到
  `repo/models/streaming`。流式 + 离线推荐权重均约 19.33GB。
- 运行时：GitHub release `runtime-v1` 的 custom vLLM wheel
  `0.11.1+s3.1.cu128`、FlashInfer 0.4.0、apache-tvm-ffi 0.1.0b15；
  venv 为 `envs/inference`（Python 3.12）。
- 输入：`/tmp/nice_to_meet_you_16k.wav`，16k mono，中文“很高兴认识你”，
  走 `zh2en`，`--preset fixed-0.5 --no-warmup`。

## 为启动推理不得不做的本地适配

这些不是模型算法改动；说明官方 runtime 对 3090/本机 host 环境并非开箱即用：

1. `tools/infer_local.py`：复制 `tools/infer.py`，加入 `--allow-busy`（桌面占用
   1.5GiB 时跳过“GPU 必须空闲”检查）和 thinker/talker 显存比例覆盖参数。
2. `STREAMING_FEATURE_EXTRACTOR=models/streaming`：代码默认读取
   `models/offline` 的 WhisperFeatureExtractor，但本地只装 streaming 权重；
   streaming 权重自带 `preprocessor_config.json`，显式指定即可。
3. `xgrammar` 必须用 `0.1.24`；最新 `0.2.9` 与 Apache TVM FFI `0.1.0b15`
   的 `load_lib_module` 不兼容，import 即失败。
4. 额外安装 `openai-whisper`（vLLM Whisper frontend）、`audiolab`（FunASR
   load_utils）、`torch-complex`（CosyVoice/FunASR）；官方
   `inference-runtime.txt` 未覆盖这些包。
5. `VLLM_ATTENTION_BACKEND=FLASHINFER`。vLLM 的 `fa_utils` 在缺少
   `flash_attn` 时 import 崩溃；补了 fallback 后又发现 vLLM 的
   FlashAttention import 路径需要 callable，最终用 FlashInfer 后端绕过。
6. S3 flow-matching 的 DiT 直接 `from flash_attn import ...`；官方
   `inference-runtime.txt` 也没有 flash-attn。尝试从源码构建 flash-attn
   2.8.3，但构建时间过长；最终临时把 `FlashAttnProcessor` 换成了已有的
   SDPA `AttnProcessor` 做可行性测试。**该替换不是官方实现，会影响性能和
   可能的质量；仅用于确认显存上限。**
7. FlashInfer JIT 需要 `nvcc` 和 `ninja` 在 PATH 中：
   `PATH=envs/inference/bin:/usr/local/cuda/bin:$PATH`、`CUDA_HOME=/usr/local/cuda`、
   `TORCH_CUDA_ARCH_LIST=8.6`。
8. 为了给 4B 模型腾出空间，必须把 vLLM 显存比例从默认值调高：
   `--thinker-gpu-memory-utilization 0.55 --talker-gpu-memory-utilization 0.08`。

## 显存实测

vLLM 加载的权重是 10.60 GiB（Thinker/audio encoder/adaptor），
plus 1.14 GiB Talker（共享单 Thinker 路径）；流式还另外带 flow-matching
(7.59GB 权重文件)、vocoder (0.65GB)、audio encoder 等组件。
当前输入 GPU 可用总显存 23.54 GiB，桌面/浏览器常驻约 1.6 GiB。

| 配置 (thinker / talker) | 结果 |
|---|---|
| 默认 `0.35 / 0.15` | Thinker 请求 8.24 GiB，非 KV 需 11.76 GiB，**KV 可用 -3.52 GiB**，引擎直接失败 |
| `0.50 / 0.10` | 请求 11.77 GiB，非 KV 11.87 GiB，**KV 可用 -0.10 GiB**，引擎失败 |
| `0.55 / 0.08` | Thinker 成功，KV 0.87–1.17 GiB；Talker 成功，KV 0.40–0.49 GiB；但加载 flow-matching 时 **CUDA OOM** |

OOM 原始证据（`repo/runs/quick12/inference.log:1054`）：

```text
torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 20.00 MiB.
GPU 0 has a total capacity of 23.54 GiB of which 77.94 MiB is free.
... this process has 7.33 GiB memory in use.
Process 140177 has 11.96 GiB memory in use.
Process 143761 has 2.47 GiB memory in use.
```

即：即使把 vLLM 的 thinker 推到 `0.55`、talker 压到 `0.08`，在
vLLM + talker 已占约 14.4 GiB、剩余约 4 GiB 时，flow-matching 进程已
加载 7.33 GiB，仅差 20 MiB 也分配不出来；总需求超过 24GB，且没有给
KV cache / activations 留出稳定余量。

## 解释

- 4B 权重 + flow-matching + vocoder + audio encoder 的总文件量约 19.33GB；
  这不是“4B 模型 8GB”能概括的，Streaming 渲染链路还需要单独的大模型。
- vLLM 默认的 `gpu_memory_utilization=0.35` 明显按更大显存卡设置；
  在 24GB 上，0.35 连 4B 权重本身（10.6 GiB）都放不下，因此默认配置必然失败。
- 提高比例只是把 KV cache 的空间借给模型权重；一旦 flow-matching 进来，
  显存仍然耗尽。
- 官方文档没有宣称 3090 24GB 支持；S3-S2ST 论文的推理环境需求也不应
  按 `4B` 参数量低估。

## 结论与建议

1. **不要把 S3-S2ST 4B streaming 作为 RTX 3090 24GB 的本机路线。**
   需要至少 40GB 级（更稳妥 48–80GB）显存，或官方不支持/未验证的
   CPU offload、量化、分阶段加载；这些都会破坏实时性并增加工程风险。
2. 如果 S3-S2ST 的质量很关键，应在 A100/H100 或更大显存机器上验证；
   3090 上最多只能做离线/极限降配探索，不适合作为生产候选。
3. 在 3090 24GB 上，下一步应优先验证：
   - **SimulS2ST-Omni 3B**：3B、Apache-2.0 权重、流式；体量显著小于 S3，
     但仍需实测 24GB 余量；
   - **X-Translator**：级联、论文明确单卡 3090、18 输入/21 输出、说话人感知；
     不是端到端，但符合多语言/方言方向；
   - **UniSS 1.5B**：仅离线 expressive/音色保持，作对照。
4. 追加提醒：S3-S2ST 的需求本身没有解决多语言或中文方言；即使有 40GB
   显卡，它仍只覆盖中文↔英文。

## 可复现命令（本机环境）

```bash
cd ~/Audio/e2e-repro/s3-s2st/repo
source env.sh
export STREAMING_FEATURE_EXTRACTOR="$PWD/models/streaming"
export VLLM_ATTENTION_BACKEND=FLASHINFER
export PATH="$PWD/envs/inference/bin:/usr/local/cuda/bin:$PATH"
export CUDA_HOME=/usr/local/cuda
export TORCH_CUDA_ARCH_LIST=8.6
envs/inference/bin/python tools/infer_local.py \
  --mode streaming --preset fixed-0.5 \
  --input data/quick/input.jsonl --no-warmup \
  --output runs/quick12 --gpu 0 --allow-busy \
  --thinker-gpu-memory-utilization 0.55 \
  --talker-gpu-memory-utilization 0.08
```

运行于 24GB 时会在 flow-matching 加载阶段 OOM。

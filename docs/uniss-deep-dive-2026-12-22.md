# UniSS 深度调研：单阶段 Expressive S2ST（中文 ↔ 英文）

日期：2026-12-22  
范围：论文、官方仓库源码、Hugging Face 模型卡/文件清单/子模块配置与许可；**未下载 7.11GB 权重、未启动 GPU 推理**。  
本地源码：`/home/zhouchenghao/Audio/e2e-repro/uniss/repo`（`cmots/UniSS`，commit `5fbaca9`，2026-05-30）。  
证据标记：**【代码】**=本机阅读仓库/模型卡文件核实；**【论文】**=作者论文/README/模型卡声明；**【推断】**=尚未在本机实测。

## 一句话结论

UniSS 是 **面向离线短语音（建议 <30s、VAD 8–16s 分块）的中英双向 expressive S2ST**：用单个 Qwen2.5-1.5B-Instruct 自回归模型统一建模文本与语音 token，靠源语音的 32 个 BiCodec global token 保留音色/情感/韵律，靠 CoT 提示（ASR→MT→语音）提升翻译质量。**它没有流式推理、没有流式服务端、也没有增量编码/解码**，因此不适合作为实时同传替代；但它的 7.11GB 总权重在 RTX 3090 24GB 上**大概率可行（离线，待实测）**，是四个候选中 3090 显存最友好、同时唯一主打“音色 + 情感 + 时长保持”的模型。许可比初查复杂：模型卡标 CC-BY-4.0，但内置 GLM-4 voice tokenizer 是带商用登记义务的自定义许可，BiCodec 组件的许可标注与上游 Spark-TTS 权重存在不一致，代码仓库没有 LICENSE。0.5B 版本论文有、README 说有，**截至 2026-12-22 未在 HF 找到公开权重**。

## 1. 基本信息与来源

| 项目 | 内容 | 来源 |
|---|---|---|
| 论文 | arXiv:2509.21144 v1（2025-09-25），Sound/cs.SD；README 与模型卡称 ICLR 2026 接收 | <https://arxiv.org/abs/2509.21144>；`repo/README.md:24` |
| 代码 | `cmots/UniSS`，GitHub master，commit `5fbaca9`；51 stars、6 forks、4 open issues；**无 LICENSE 文件** | <https://github.com/cmots/UniSS>；GitHub API |
| 权重 | `cmots/UniSS`，28 个文件，共 **7.11GB**（7,109,860,297 B），非 gated，许可标签 `cc-by-4.0`，最后更新 2026-05-30 | <https://huggingface.co/cmots/UniSS>；HF API |
| 数据 | `cmots/UniST`，44.8k 小时（19.8k 高质量），许可 `cc-by-nc-4.0`；2026-05-30 发布 | <https://huggingface.co/datasets/cmots/UniST> |
| Demo | <https://cmots.github.io/uniss-demo> | 论文/README |

模型卡 `language: [en, zh]`、`base_model` 同时列出 Qwen2.5-1.5B-Instruct、Spark-TTS-0.5B、glm-4-voice-tokenizer；论文 v1 摘要和正文都没有“streaming / simultaneous”声明。

## 2. 架构：单阶段 AR LM + 三套语音 token

【代码+论文】主模型是标准 `Qwen2ForCausalLM`（`config.json`：hidden 1536、28 层、2 个 KV head、`max_position_embeddings=32768`、bf16），**vocab 扩到 180,407** 以容纳语音/控制特殊 token；**没有 flow matching、没有额外 NAR/diffusion 声学模型**（对比 S3-S2ST 的 Talker+Flow Matching、SimulS2ST-Omni 的 OmniTalker+VoiceBox/Vocos）。

语音表示采用三套 token（`repo/uniss/cli/prompt.py:29-67`、论文 §3.1）：

1. **BiCodec global token（32 个，定长）**：从源语音 6s 参考片段经 speaker encoder 提取，论文称编码 **timbre、emotion、prosody**；在 prompt 中作为 `<|start_global_token|>...<|end_global_token|>`，解码时再作为条件送回 BiCodec decoder。
2. **GLM-4 linguistic token（12.5 token/s）**：GLM-4-Voice tokenizer 的 Whisper-VQ encoder，对内容理解更鲁棒，作为源语音的“听”序列；`glm4/README` 与 `uniss/speech_tokenizer/glm4/utils.py:45-65` 可核实 12.5/s 及内部按 30s 切段。
3. **BiCodec semantic token（50 token/s）**：目标语音的直接生成表示；`bicodec/config.yaml` 的 `latent_hop_length=320`（16k/320=50Hz），`vllm_example.py:246` 的 `max_tokens=1500` 注释“约少于 30 秒”与此一致；解码端为 BiCodec 的 Vocos 类 `WaveGenerator`，条件为源 speaker vector。

推理流程（`repo/infer.py`）：

1. 读音频、重采样 16k；`use_vad=True` 时用 Silero VAD + 合并规则切成 **目标 8–16s、回退 5–30s** 的块（`repo/utils/split_wav.py:22-24`）。
2. 每块分别跑 GLM-4 tokenizer + BiCodec encoder，拼成 prompt（`infer.py:73-84`）。
3. `model.generate(max_new_tokens=1500, temperature=0.7, top_p=0.8, repetition_penalty=1.1)`（`infer.py:87-93`）。
4. 解析输出文本/语义 token，BiCodec 解码成 16k 波形（`infer.py:95-99`）。
5. 把源语音相应时间段置零，再把目标音频按块起点贴回原时间轴（`infer.py:58-67,102-115`）。vLLM 路径还做了裁剪/补齐到原时长（`vllm_example.py:69-228`）。

**两种推理模式**（`prompt.py:7-15,50-67`）：
- **Quality**：`listen → translate → speak`，先输出源转写 + 目标翻译文本，再输出目标 semantic token；论文称翻译质量最高。
- **Performance**：跳过源转写，直接输出目标文本 + semantic token；论文报告仅 **1.07×** 加速、平均 Speech-BLEU 降 1.84。
- **S2ST/fast_mode**（直接语音→语音）在 `TASK_TOKEN_MAP` 和 `process_input` 中有分支，但默认 `infer.py`/`vllm_example.py` 未使用，作者注释明确说权重是为 Quality/Performance（及 TTS 质量）优化；`TTS`/`TTS-cross` 的 prompt 分支在 `process_input` 中未实现（被注释掉）。速度控制 `speed` 目前被 `assert speed == 1.0` 锁死。

## 3. 是否有流式/低延迟模式？

**结论：没有原生流式能力；代码中不存在 streaming server、WebSocket、增量状态或 overlap 机制。** 【代码】全仓库检索 `stream/websocket/server/realtime/incremental` 无相关实现；`vllm_example.py` 也是“整批音频→VAD 分块→批量 vLLM 生成→后处理拼接”的离线批处理脚本。作者在 issue #2 明确回答：**当前版本不原生支持很长音频，建议 <30s；更长音频用 VAD + speaker diarization 切片**（<https://github.com/cmots/UniSS/issues/2>）。

即使改造成“块级准流式”，也有多层结构性阻塞：

1. **输入侧**：必须等 VAD 确认一段完整语音（默认 8–16s）才能编码；GLM-4 tokenizer 内部按 30s 切段，不暴露可增量复用的 encoder 状态；BiCodec 同样整块编码。
2. **CoT 结构**：Quality 要先生成全部转写、再生成全部翻译文本，然后才进入 semantic token；Performance 也要先生成完整翻译文本，再生成语音。**目标语音 token 的生成被排在完整文本翻译之后**，不是边译边出声；这决定性地限制了首包延迟与同传语义。
3. **解码侧**：一次 `generate` 生成最多 1500 token，之后整段 `decode_tokens_to_audio`；没有流式 vocoder/增量解码路径。
4. **调度侧**：没有 read/write 策略、没有部分结果、没有 barge-in、没有重叠窗口；`infer.py` 顺序处理块并在最后一次性写 wav。

因此：**可用于“离线/准实时（块级延迟）”，不能当作 SeamlessStreaming/S3/Simul 的实时同传替代。** 若强行做块级封装，延迟约为“块时长（8–16s，若降到 2–4s 则质量未知）+ 编码 + LLM 生成 + 解码”，且输出不早于完整 chunk 的翻译文本生成完毕；是否满足某个非严格播报场景需另做延迟/质量实测。【推断】

补充：论文 Table 3 在单张 H800 上用 Transformers 非批处理测 400 条 CVSS-T，AR LM 总耗时 **1521.52s ≈ 3.8s/条**（Quality；不含 tokenizer/vocoder），Performance 1426.54s（1.07×），说明它本身不是按低延迟设计的系统。【论文】这不等于 3090 上的端到端 RTF，但足以说明实时性不是其强项。

## 4. 语言、方言与表达性保持

- **语言**：仅 **英语 ↔ 中文**（`en`/`zh`）；README 第 36–37 行、模型卡、论文 Limitations 均确认。**无日语、无中文方言、无多语种/代码切换训练声明**；论文称多语言是未来工作。VAD 也不做语种/方言识别。
- **音色/情感保持机制**：不是后接 TTS 的 speaker prompt，而是**把源语音的 32 个 BiCodec global token 同时放入输入 prompt 与解码条件**；论文把它描述为编码 timbre、emotion、prosody。目标语义 token 由 LLM 在源 speaker/linguistic 条件下生成，BiCodec decoder 用源 speaker 条件重建波形（`bicodec.py:136-174`）。没有显式的 emotion label 或情感分类器。
- **时长一致性**：训练数据按源/目标时长比筛选（UniST 最终阶段 [0.7,1.5]，见论文 §3.3），prompt 固定 `<|speed_9|>`（1.0），输出按源块时间戳回贴并裁剪/补齐到原时长；因此 SLC 指标接近满分。**不是任意语速控制**（`speed` 被 assert 1.0）。
- **多说话人**：VAD 不做 diarization；同一 chunk 内若多人说话，speaker token 会混合；作者建议外接 diarization。
- **作者自报效果**【论文，未独立复现】：
  - CVSS-T：Quality Speech-BLEU **32.20 || 24.28**（EN-ZH || ZH-EN），Performance 30.28 || 23.61；Quality UTMOS 3.76 || 3.86；SLC-0.2 0.98 || 0.87，SLC-0.4 0.99 || 0.97；A.PCP 2.71 || 2.74。
  - 主观 MOS（6 名双语评测者，ESD/CREMA-D 各 300 条情感样本）：情感相似 **4.51**、说话人相似 **4.42**、自然度 **4.45**，均高于 SeamlessExpressive（3.56/2.94/3.10）与 3-Stage 级联（4.48/4.33/4.31），接近 Seed Live（4.56/4.19/4.69）。
  - FLEURS：Quality Speech-BLEU **36.16 || 23.06**（均值约 29.6；可与 S3-S2ST 论文转述的 UniSS FLEURS 29.91/0.825 互相印证），UTMOS 3.41 || 4.16。
  - 注意两点：这些是作者评测，非本机同数据对照；issue #4 显示社区复现 AutoPCP 存在差异，作者回复称评测配置为 Stopes AutoPCP_multilingual_v2、`wav2vec2-large-xlsr-53`、pick_layer=9、symmetrize=true，未做额外后处理，差异可能来自推理结果。

## 5. 模型组件与 RTX 3090 24GB 显存可行性

### 5.1 权重构成【代码/HF 文件清单】

| 组件 | 文件/大小 | 作用 |
|---|---:|---|
| 主 LLM | `model.safetensors` **3.729GB** | Qwen2.5-1.5B-Instruct + 扩展 vocab 180,407，bf16 |
| GLM-4 speech tokenizer | `glm4_tokenizer/model.safetensors` **1.458GB** | Whisper-VQ encoder，源语音 → 12.5Hz linguistic token |
| BiCodec wav2vec2 | `bicodec/wav2vec2-large-xlsr-53/pytorch_model.bin` **1.270GB** | 语义特征抽取（hidden states 11/14/16 平均） |
| BiCodec | `bicodec/BiCodec/model.safetensors` **0.626GB** | speaker/semantic encoder + FSQ/VQ + Vocos 类解码器 |
| tokenizer/config 等 | 约 0.03GB | — |
| **合计** | **7.11GB** | 全部可单卡加载 |

### 5.2 3090 可行性判断

- **权重 7.11GB**，30s 以内的短块在 3090 24GB（本机 23.54GiB，桌面常驻约 1.6GiB）上加载后仍有大量余量。考虑到 30s 音频的 Whisper/BiCodec encoder 激活、1500 token 的 KV cache 与 Vocos 解码峰值，**估算峰值约 10–15GB**【推断，未实测】，应明显低于 24GB；无需量化，也可考虑把 wav2vec2/speaker 相关模块放 CPU 以进一步降显存。
- 若使用官方 `vllm_example.py`，其默认 `gpu_memory_utilization=0.8`（`vllm_example.py:236`）会在 24GB 上预留约 19GB 给 LLM；实际应下调（例如 0.3–0.45），并把 3.4GB 的 GLM-4/BiCodec tokenizer 与 vLLM 同进程显存算进去。**Transformers 路径（`infer.py`）更简单，作为首测路径更稳。**
- 对比：S3-S2ST 4B streaming 在本机 3090 实测 OOM（KV 为负、flow matching 加载阶段 OOM，见 `s3-s2st-3090-feasibility.md`）；SimulS2ST-Omni 3B 权重 18.85GB、24GB 偏紧；UniSS 是三者中显存最友好的。
- **未实测项**：本机未下载权重、未跑 GPU（任务约束）；长块（25–30s）峰值、首包延迟、RTF、与级联的同机质量对照均需后续验证。按现有证据，**3090 离线跑通置信度高**。

## 6. 运行环境与依赖

- 官方环境【README/requirements】：Conda **Python 3.10.16**；`torch==2.6.0`、`torchaudio==2.6.0`、`transformers==4.53.1`、`numpy==2.2.6`、`einops==0.8.1`、`einx==0.3.0`、`six==1.17.0`、`soundfile==0.12.1`、`librosa==0.11.0`、`omegaconf==2.3.0`。
- **requirements.txt 不完整**【代码核实】：`infer.py`/`split_wav.py` 需要 `silero-vad`，`download_weight.py` 需要 `huggingface_hub`，`vllm_example.py` 需要 `vllm==0.8.0`（README 另行说明），GLM-4 tokenizer 还使用 `tqdm`/`safetensors`。`vllm` 与 torch 2.6 的版本兼容性需实际验证。
- **无自定义 CUDA kernel、无 ONNX、无 flash-attn 强制依赖**；`perceiver_encoder.py:291` 的 `use_flash_attn` 默认 `False`。但仓库内嵌了定制版 Whisper-VQ（`modeling_whisper.py` 127KB、`generation_whisper.py` 94KB）和 BiCodec/GLM-4 拷贝代码，对 transformers 版本敏感，建议严格按 pin 建独立环境；`glm4/utils.py` 中多处硬编码 `.cuda()`。
- 文档不一致：README 注释掉的徽章写 “Python 3.10+、PyTorch 2.7+”，requirements 却固定 torch 2.6.0；本机 host Python 3.12.3，需另建 Python 3.10 环境（conda/uv）。
- CUDA：torch 2.6.0 官方 wheel 为 cu124，RTX 3090（sm_86、支持 bf16）可用；未要求特定 CUDA 12.8/custom vLLM（这点比 S3-S2ST 轻量得多）。

## 7. 许可与发布状态（重点风险）

| 对象 | 标注许可 | 核实情况 |
|---|---|---|
| 主模型权重 | **CC-BY-4.0**（模型卡顶层 `license` 标签） | 非 gated；但顶层标签不能覆盖包内单独许可文件 |
| BiCodec 组件 | UniSS 仓库内 `bicodec/README.md` 标 **apache-2.0** | 上游 `SparkAudio/Spark-TTS-0.5B` 当前权重卡为 **cc-by-nc-sa-4.0**，代码仓库 `SparkAudio/Spark-TTS` 为 Apache-2.0；UniSS 是否重训/是否获得变更授权未说明，**存在许可不一致** |
| GLM-4 speech tokenizer | 包内 `glm4_tokenizer/LICENSE` 为 **glm-4-voice License** | 学术研究免费；**商业用途需在 open.bigmodel.cn 登记**；分发/服务需附协议副本并标注 “Built with glm-4”；若用于训练/微调其他模型，衍生模型名称须以 “glm-4” 开头；不可转授、可撤销。与“整体 CC-BY-4.0”不一致 |
| wav2vec2-large-xlsr-53 | Apache-2.0 | 上游 HF 卡确认 |
| Qwen2.5-1.5B-Instruct | Apache-2.0 | 上游 HF 卡确认 |
| **代码仓库** | **无 LICENSE** | GitHub API `license: None`；README 中 Apache-2.0 徽章被注释掉；代码含 Spark-TTS/GLM-4 拷贝组件。**无明确授权 = 默认保留所有权利**，不能假定与权重同许可 |
| UniST 数据集 | CC-BY-NC-4.0 | 非商用；训练数据，2026-05-30 才发布 |
| 论文 | arXiv perpetual non-exclusive license | 非 CC-BY |

**结论**：内部研究/学术评估通常可用；但若用于商业产品或对外服务，需先做法务审查：至少确认 (1) GLM-4 tokenizer 的商用登记与署名/命名义务；(2) BiCodec 权重到底是 Apache-2.0 还是 CC-BY-NC-SA-4.0、UniSS 是否有权按 CC-BY-4.0 再分发；(3) 无 code LICENSE 的仓库代码能否内部使用/二次开发。**不要仅凭模型卡的 CC-BY-4.0 放行。**

**0.5B 发布状态**：论文 §5.5 与 Table 3 训练了 `UniSS-Small`（基于 Qwen2.5-0.5B-Instruct）：Quality Speech-BLEU 28.17、Performance 25.68，1.14×/1.25× 加速；README 第 19 行称“提供更小的 0.5B 版本”。但截至 2026-12-22，HF `cmots` 组织下只有 `cmots/UniSS` 一个模型；HF 全站搜索 `UniSS` 仅见 1.5B 及社区 GGUF 量化（`mradermacher/UniSS-GGUF`、`tinyopsec/UniSS-GGUF`，仅量化主 LLM，tokenizer 仍需原仓库，未验证）；**0.5B 权重未公开，需向作者询问/关注后续更新**。训练代码未发布（issue #2 作者称优先开源数据，训练框架与通用 LLM 一致，未来可能放脚本）；评估代码也未在仓库中。

## 8. 与 S3-S2ST / SimulS2ST-Omni / 现有级联的对比

| 维度 | **UniSS 1.5B** | S3-S2ST 4B | SimulS2ST-Omni 3B | 现有级联（Qwen3-ASR + Hy-MT2 + Qwen3-TTS） |
|---|---|---|---|---|
| 架构 | 单阶段 Qwen2.5-1.5B + BiCodec/GLM-4 tokenizer，无 flow/NAR | 4B + Talker + Flow Matching + custom vLLM | Qwen2.5-Omni-3B Thinker + OmniTalker + VoiceBox/Vocos | ASR+MT+TTS 三段级联 |
| 语言 | 中/英 | 中/英 | 中/英 | 多语言 + 22 种中文方言（现有能力） |
| 流式 | **否**（VAD 8–16s 整块、离线脚本） | 是（640ms 网格、可调提交） | 是，长音频/WebSocket demo | 是（分段提交即可） |
| 音色/情感/时长 | **强**：源 BiCodec global token 条件 + 1:1 时长训练；MOS 4.51/4.42 | 有语音生成，表达性保持需实测 | 有 OmniTalker/VoiceBox，需实测 | 取决于 TTS：可加 speaker prompt，情感无显式控制；时长可控性较弱 |
| 权重/显存 | **7.11GB**，3090 可行（估算峰值 10–15GB，待实测） | 19.33GB，3090 实测 OOM，需 40GB+ | 18.85GB，3090 偏紧/待测 | 已有环境，取决于后端 |
| 3090 结论 | **离线可行（高置信，未实测）** | **不可行（已实测）** | 下一优先验证 | 已可用 |
| 许可 | 复杂：CC-BY-4.0 + GLM-4 自定义 + BiCodec 许可不一致 + 代码无 LICENSE | 代码 MIT、offline 权重 MIT；streaming 权重许可未明 | 代码 MIT、权重 Apache-2.0（最干净） | 自有/第三方组合 |
| 质量证据 | 论文自报 CVSS-T Q 32.20||24.28；FLEURS 36.16||23.06；主观表达性 MOS 最高 | 其论文自报流式 FLEURS 综合最佳；离线 FLEURS 4B 34.59/0.902 高于 UniSS 29.91/0.825（转述，口径需统一） | 流式 FLEURS 低于 S3，高于 Seamless；需同机复测 | 多语言覆盖最全；中英表达性/音色保持不如 UniSS 专用设计 |

**质量对比的边界**：S3-S2ST 论文的 31.14/0.857 SIM 0.610 等是 streaming FLEURS 设置；UniSS 的 32.20/24.28 是 offline CVSS-T；两者不同数据集/指标口径，不能直接排名。可确认的是：S3 离线 BLEU/COMET 更高，而 UniSS 的差异化优势是**音色相似、情感相似、时长一致性**和**单模型低显存**。任何最终选型都应在同一批中英音频上同机对比（BLEU/COMET/ASR-BLEU/UTMOS/SIM + 主观听感 + 延迟/显存）。

### 什么时候值得用 UniSS

**适合：**
1. **离线中英配音/本地化**：5–30s 短视频、广告、课程、访谈片段，需要保留原说话人音色、情绪与节奏（SLC 接近 1:1，便于对齐画面/字幕时间轴）。这是 UniSS 相对通用级联最清晰的增量价值。
2. **3090 24GB 上的中英 expressive 对照/演示**：7.11GB 权重，单卡可跑；可作为“单阶段 expressive S2ST vs 级联 TTS 声音克隆”的研究基线。
3. **架构参考**：跨模态 CoT（ASR→MT→speech）+ 源 speaker token 复用 + 单 LLM 统一语义/声学 token，是比 S3 更轻的 expressive S2ST 设计样本。
4. **批量离线吞吐**：用 vLLM 批量处理一批短片，追求表达性而非实时性时可接受。

**不适合：**
- 实时同传/低延迟对话（无流式、CoT 先文后声、块级等待）；
- 日语、中文方言、多语种、代码切换；
- 长时间、多说话人、无外接 diarization 的整段会议；
- 对许可极敏感、需要明确商用授权的场景（先解决第 7 节问题）。

**与现有级联的关系**：级联仍是多语言/方言与实时场景的唯一完整方案；UniSS 不应替换级联，而应作为**离线中英“表达性/音色/时长保持”专用分支**按需启用（例如用户明确要保留原声情绪、且素材为中英短片时）。若只是要音色，级联 + 支持 speaker prompt 的 TTS 已能覆盖一部分需求；UniSS 的优势在情感与时长一致性以及单模型简洁性，但需在同机同数据上验证是否真的超过级联。

**与 S3/Simul 的决策**：S3-S2ST 4B 在 3090 不可行，不继续投入；若主目标是中英实时流式，下一优先是 **SimulS2ST-Omni 3B**（Apache-2.0 权重最干净、3B 体量，需实测 24GB 余量）；UniSS 与它们不是同一赛道，适合作为离线 expressive 补充，而不是实时路线的替代。

## 9. 主要缺口与风险

1. **无流式/无服务端**：无增量编码、无 overlap、CoT 先文后声；不能宣称实时。块级封装需重新定义延迟 SLA。
2. **语言覆盖窄**：仅中英，无方言/日语；VAD 不 diarize，多说话人需外接。
3. **长度限制**：作者建议 <30s；`max_new_tokens=1500` 约 30s；GLM-4 tokenizer 内部按 30s 分段但主 LLM 不保证跨段一致性。
4. **许可复杂**：代码无 LICENSE、GLM-4 自定义许可、BiCodec 上游 NC 许可不一致、UniST 为 NC；商用前必须法务确认。
5. **0.5B 未发布**：README 承诺与论文结果存在，但无公开权重；无法用于低资源部署。
6. **可复现性**：无训练/评估代码，无单元测试；评测为作者自报，AutoPCP 社区复现有差异；依赖 pin 旧（torch 2.6/transformers 4.53）且 requirements 缺 silero-vad/vllm/hf_hub。
7. **未实测**：3090 峰值显存/延迟/端到端 RTF、长块质量、与级联/Simul 的同机对比均未做；本报告显存数字为基于文件大小与结构的估算。
8. **工程细节**：`infer.py` 路径/语言/模式硬编码；输出拼接在目标长于块时可能覆盖后续区间；vLLM 示例与 Transformers 示例的拼接策略不同；S2ST/fast 模式未在官方脚本中验证。

## 10. 建议的下一步（若决定推进）

1. **先做许可判定**：内部研究 vs 商用；若商用，联系作者确认 BiCodec 权重许可与 0.5B 计划，同时评估 GLM-4 tokenizer 登记义务；未澄清前只做内部研究评估。
2. **在 3090 上做离线验证**（需另行批准下载 7.11GB）：建 Python 3.10 环境 → 跑 3–5 条中英 8–16s 片段 → 记录峰值显存、单条耗时（含 tokenizer/vocoder）、输出质量；测试 30s 块峰值。
3. **同机对照**：同一批片段跑现有级联（含 speaker prompt 的 Qwen3-TTS）与 UniSS，比较音色/情感/时长/自然度及 BLEU/COMET；只有 UniSS 在表达性上显著胜出且许可可接受，才值得接入为离线分支。
4. **实时路线不押 UniSS**：优先验证 SimulS2ST-Omni 3B 的 3090 可行性；S3-S2ST 4B 需 40GB+。
5. **观察 0.5B**：若发布，单模型显存可再降（~3–4GB 量级），3090 余量更大，但语言/流式/许可问题依旧。

## 11. 来源与本地路径

- 论文：<https://arxiv.org/abs/2509.21144>；HTML 全文：<https://arxiv.org/html/2509.21144v1>；本地提取文本：`/home/zhouchenghao/Audio/e2e-repro/uniss/paper.txt`
- 代码：<https://github.com/cmots/UniSS>；本地：`/home/zhouchenghao/Audio/e2e-repro/uniss/repo`
  - 推理入口：`repo/infer.py:19-22`（模式）、`:25-28`（加载）、`:73-99`（逐块推理/生成）、`:102-115`（回贴）
  - 批处理/vLLM：`repo/vllm_example.py:236`（显存比例）、`:243-249`（采样/max_tokens 1500）、`:263-311`（VAD 分块）
  - Prompt/任务：`repo/uniss/cli/prompt.py:7-15`、`:29-67`、`:76-123`
  - VAD 切块：`repo/utils/split_wav.py:22-24`
  - BiCodec/BiCodec 配置：`repo/uniss/speech_tokenizer/bicodec/`；`repo/uniss/speech_tokenizer/bicodec/config.yaml`
  - GLM-4 30s 分段：`repo/uniss/speech_tokenizer/glm4/utils.py:45-65`
  - 依赖：`repo/requirements.txt`；`repo/README.md:39-90`
  - 模型卡/文件树：`/home/zhouchenghao/Audio/e2e-repro/uniss/hf_api.json`、`hf_tree.json`、`hf_small/`
- 权重：<https://huggingface.co/cmots/UniSS>；数据：<https://huggingface.co/datasets/cmots/UniST>；Demo：<https://cmots.github.io/uniss-demo>
- 作者 issue（长音频/训练代码）：<https://github.com/cmots/UniSS/issues/2>；AutoPCP 复现：<https://github.com/cmots/UniSS/issues/4>
- 相关本地报告：`/home/zhouchenghao/Audio/e2e-repro/candidate-research/s3-s2st-3090-feasibility.md`、`README.md`
- 社区 GGUF（未验证）：<https://huggingface.co/mradermacher/UniSS-GGUF>、<https://huggingface.co/tinyopsec/UniSS-GGUF>

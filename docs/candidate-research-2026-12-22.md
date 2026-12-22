# SimulS2ST-Omni / UniSS / S3-S2ST / X-Translator 初研

日期：2026-12-22/23
范围：公开资料和官方仓库初查 + S3-S2ST/SimulS2ST-Omni 3090 实测 +
X-Translator/UniSS 代码深研。
目标：判断这些候选能否替代或补强现有级联 + SeamlessStreaming，重点看
多语言、中文方言、流式、3090 24GB、许可和复现成本。

## 一句话结论

- **四个候选中没有一个是“多语言 + 多中文方言”的端到端替代品**：
  SimulS2ST-Omni、UniSS、S3-S2ST 都只覆盖中文/英文；X-Translator 是模块化级联，
  不是端到端模型，且没有许可文件和评估代码。
- **中文↔英文流式 E2E 质量**：S3-S2ST 4B 最强；SimulS2ST-Omni 3B 次之；
  UniSS 是离线/表情/音色保持；X-Translator 用 8B 翻译后端的级联，质量低于 S3-S2ST。
- **3090 24GB 实测**：S3-S2ST 4B streaming **不可行**。默认 `0.35` 设置下
  KV cache 为负；调到 `0.55/0.08` 后 vLLM 可启动，但加载 flow-matching
  时 CUDA OOM。需要 40GB+ 显存。详见
  [S3-S2ST 3090 可行性报告](s3-s2st-3090-feasibility.md)。
- **3090 24GB 实测**：SimulS2ST-Omni 3B **可行**：zh→en 与 en→zh 流式
  S2ST 均成功；峰值显存 14.94GB，首音 2.18s / 2.00s（L=2），
  无需源码补丁/量化/flash-attn。详见
  [SimulS2ST-Omni 3090 可行性报告](simuls2st-3090-feasibility.md)。
- **日语和中文方言**：这四个 E2E 模型都没有解决；X-Translator 级联通过 ASR/MT/TTS
  供应商可覆盖更多语言，但本质上仍是现有级联路线。
- **许可最干净**：SimulS2ST-Omni（代码 MIT、权重 Apache-2.0）。S3-S2ST 代码 MIT、
  offline 权重 MIT，streaming 权重没有单独许可标签；UniSS 顶层 CC-BY-4.0，但内置
  GLM-4 tokenizer 与 BiCodec 组件另有许可/不一致，代码仓库无 LICENSE；
  X-Translator README 声明代码 MIT，但仓库没有 LICENSE 文件，评估代码未发布。

## 候选矩阵

| 候选 | 类型 | 语言 | 流式 | 公开权重 | 许可 | 本机可行性初判 |
|---|---|---|---|---|---|---|
| SimulS2ST-Omni | 端到端 S2ST；Qwen2.5-Omni-3B Thinker + OmniTalker + VoiceBox/Vocos | 中/英 | 是，支持长音频 | HF 约 18.85GB，非 gated | 代码 MIT；权重 Apache-2.0 | **3090 实测可行**：峰值 14.94GB；zh/en 双向首音约 2.0–2.2s；有 WebSocket demo/Chrome 扩展 |
| UniSS | 端到端单阶段 expressive S2ST；Qwen2.5-1.5B | 中/英 | 否（离线按 VAD 分段逐块生成） | HF 约 7.11GB，非 gated | 模型 CC-BY-4.0；代码仓库无 LICENSE | 显存最友好，但无实时流式；0.5B 版本未找到公开 HF 仓库 |
| S3-S2ST | 端到端流式 S2ST；4B（Qwen3.5 文本 backbone + Talker/Flow Matching） | 中/英 | 是；640ms 输入网格、可调提交阈值 | HF 约 19.33GB，非 gated；另有 ModelScope | 代码 MIT；offline 权重 MIT；streaming 权重许可未显式标注；论文 CC-BY-NC-SA 4.0 | **实测 24GB 不可行**：默认设置 KV 为负；极限调参后 flow-matching 仍 OOM；需 40GB+ |
| X-Translator | **模块化级联系统**，不是新端到端模型；流式 ASR + MT + 带说话人 prompt 的 TTS | 18 输入/21 输出（含中英，按论文评测集） | 是，级联 | 无自有模型权重；依赖 ASR/MT/TTS 后端 | README 声明代码 MIT，但仓库无 LICENSE 文件；论文 CC-BY-NC-SA 4.0；评估代码未发布 | 官方评测栈权重约 21.6GB，单卡 3090 不可行；复用现有 Hy-MT2/Qwen3-ASR 后约 10–15GB，可行但仍是级联 |

## 关键来源

- SimulS2ST-Omni:
  - 论文 <https://arxiv.org/abs/2607.19810>
  - 代码 <https://github.com/hasaki321/SimulS2ST-Omni>
  - 权重 <https://huggingface.co/HA-SA-ki/SimulS2ST-Omni>
  - 官方 README 自述：只做 Chinese-English；论文 Limitations 明确未来才扩展多语言。
- UniSS:
  - 论文 <https://arxiv.org/abs/2509.21144>
  - 代码 <https://github.com/cmots/UniSS>
  - 权重 <https://huggingface.co/cmots/UniSS>
  - 官方 README 写“Supported Languages: English and Chinese”；`infer.py` 是整文件 VAD
    切块后逐块生成，没有流式 agent/server。
- S3-S2ST:
  - 论文 <https://arxiv.org/abs/2610.36777>
  - 代码 <https://github.com/QwenAudio/S3-S2ST>（GitHub 当前转为
    `zhaoyx239/S3-S2ST`）
  - 权重 <https://huggingface.co/collections/zhaoyx39/s3-s2st-6b03d6c2620ccacbd3727d28>
  - 官方 README 只支持 `zh2en` / `en2zh`；inference 需要 NVIDIA PyTorch 25.03
    容器、Python 3.12、CUDA 12.8、S3-S2ST 自定义 vLLM wheel。
- X-Translator:
  - 论文 <https://arxiv.org/abs/2607.17544>
  - 代码 <https://github.com/zhaoyx239/X-Translator>
  - 论文摘要明确写“low-cost modular cascaded S2ST system”；代码仓库无 LICENSE；
    README 的 TODO 中评估代码仍未发布。
  - README 支持 provider：ASR `qwen3`/`sensevoice`/`paraformer`/`zipformer`；
    MT `lmt`/`hunyuan`；TTS `xvoice`/`index`/`omni`。

## 质量对照（来自 S3-S2ST 论文，非我们本机复测）

S3-S2ST 论文的 FLEURS streaming 表：

| 系统 | BLEU | COMET | ASR-BLEU | ASR-COMET | SIM |
|---|---:|---:|---:|---:|---:|
| SeamlessStreaming 2.5B | 23.44 | 0.739 | 22.17 | 0.647 | 0.034 |
| X-Translator 8B（级联） | 28.60 | 0.752 | 25.28 | 0.701 | 0.673 |
| SimulS2ST-Omni (m2) 3B | 26.68 | 0.748 | 21.45 | 0.625 | 0.595 |
| S3-S2ST 4B (fixed) | 31.14 | 0.857 | 26.55 | 0.785 | 0.610 |
| Hy-SimulMT 30B/3B（不在本次清单） | 32.51 | 0.866 | 28.36 | 0.809 | 0.400 |

解读：

- 四家中 S3-S2ST 4B 的流式中英翻译质量最高。
- SimulS2ST-Omni 3B 高于 Seamless，但低于 S3。
- X-Translator 有 8B 翻译后端，BLEU/COMET 低于 S3，但 SIM 最高，语言覆盖面也更广。
- UniSS 是离线模型；S3-S2ST 论文的 offline 表里 S3 4B 在 FLEURS 上也高于
  UniSS 1.5B（34.59/0.902 vs 29.91/0.825），UniSS 的卖点是 expressive/voice/emotion。
- S3-S2ST 论文中的 9-pair 是内部评测集，不可公开复现；FLEURS 是公开可复现部分。
- 这些结果来自 S3-S2ST 作者自己的评测，不能替代我们同机同数据的对照。

## 对当前需求的判断

1. **多语言 + 多中文方言**
   - 三家 E2E（SimulS2ST/UniSS/S3）只覆盖中英，不覆盖日语、其他多国语言或中文方言。
   - X-Translator 是级联，论文评测 18 输入/21 输出；可通过 ASR provider 接入
     Qwen3-ASR 等现有能力，但它是级联，不是新模型；且中文方言只能间接继承，
     没有新增能力。README 声称代码 MIT，但仓库没有 LICENSE 文件。
   - 如果目标是保留“多语言 + 22 种中文方言”，现有 Qwen3-ASR + Hy-MT2 + Qwen3-TTS
     级联仍是唯一完整方案；这四个不能整体替换它。

2. **中文↔英文流式质量**
   - S3-S2ST 4B 的公开质量最高，但在 3090 24GB 上实测 OOM；若只看 3090，
     应把它列为“需 40GB+ 显卡”的候选，而不是本机方案。
   - **3090 上唯一跑通的是 SimulS2ST-Omni 3B**：Apache-2.0 权重、流式、
     双向首音约 2.0–2.2s、峰值 14.94GB，许可证最干净。应先做同机质量对照。
   - UniSS 是离线方案，适合音色/表情/时长保持，不是实时流式。
   - X-Translator 更适合作为现有级联的“分段提交 + 说话人 prompt + 多语言 TTS”架构参考。

3. **日语**
   - 四家 E2E 都不支持日语；现有级联是当前唯一可用路线。
   - 之前 SeamlessStreaming 的日语目标已证明不可用（`<unk>`/重复），不在这四家的
     修复范围内。

## 深研补充（X-Translator / UniSS）

### X-Translator：增量是运行时策略，不是模型

详见 [X-Translator 深度调研](x-translator-deep-dive.md)。关键事实：

- 数据流是 Qwen3-ASR-1.7B + LMT-60-8B（或 Hunyuan-MT-7B）+ X-Voice-0.4B 的级联；
  真正新增的是 **CAM++ 在线说话人跟踪 + 每个说话人固定 6 秒 prompt +
  标点/静音/说话人边界分段提交**。
- **它会克隆源说话人的声音，不是选择固定预置音色**；代码没有 fixed/rolling 模式开关，
  段级时间跨度是按字符数估算的，不是 ASR 时间戳。
- 论文 18 入/21 出，但前端只有 16 个输出语言选项且没有源语言选择；`tr/da/fi/ms/nb/sv`
  在 21 个目标语中缺失/未接线；中文方言没有专门支持，只能经 Qwen3-ASR 间接继承。
- **官方评测栈权重约 21.6GB**，默认脚本还把 LMT 与 Qwen3-ASR 放在同一张 GPU 上
  （util 0.85+0.6>1），单卡 3090 24GB 不可行。复用现有 Qwen3-ASR + Hy-MT2 Q4 +
  X-Voice 后权重约 10–15GB，才可能在 24GB 上跑；但 TTS 是整段非流式，论文自报
  Start 2.6–4.1s，比现有级联 0.87s 慢。
- 许可：README 声明代码 MIT，但**无 LICENSE 文件**；论文 CC-BY-NC-SA 4.0；X-Voice
  权重 CC-BY-NC-4.0；评估代码未发布；`server/README.md` 不存在。
- 结论：**不建议整体替代现有级联**。最值得借鉴/验证的是说话人 prompt 管理（多说话人
  音色保持），其次是分段提交策略；多语言/方言和实时体验没有超过现有级联。

### UniSS：离线 expressive 专用分支，不是实时方案

详见 [UniSS 深度调研](uniss-deep-dive.md)。关键事实：

- `infer.py` 用 Silero VAD 把音频切成 8–16s 块，逐块“先文本 CoT、再 semantic token、
  再 BiCodec 解码、按时间戳回贴”，**没有 streaming server/增量编码**；属于离线/块级
  准流式，不能作为实时同传方案。
- 只支持中/英；无日语、无中文方言。强项是源语音 BiCodec global token 作为 prompt
  与解码条件，保留 timbre/emotion/duration；论文自报 CVSS-T expressive 指标与主观
  MOS 最高，但数据集/口径和 S3 不同，不能直接排名。
- 权重 7.11GB，估算峰值 10–15GB，**3090 24GB 离线可行性高**；无自定义 CUDA/flash-attn
  强制依赖。代码/依赖存在缺口（缺 silero-vad、huggingface_hub、vllm 等）。
- 许可风险：模型卡顶层 CC-BY-4.0，但 GLM-4 speech tokenizer 是自定义许可（商用需登记、
  署名、衍生命名限制）；BiCodec 组件标 Apache-2.0 与上游 Spark-TTS 权重
  CC-BY-NC-SA-4.0 存在不一致；代码仓库无 LICENSE；0.5B 权重未公开。
- 结论：作为**离线中英“音色/情感/时长保持”专用分支**有价值；不适合替代实时/多语言
  级联。内部研究可用，商用前必须法务确认。

## 建议的下一步验证顺序

1. **S3-S2ST 4B streaming**：已在 3090 24GB 上实测失败（详见专文）；3090 路线
   不应继续围绕 S3 调参，若必须验证 S3 需 40GB+ 显卡。
2. **SimulS2ST-Omni 3B**：已在 3090 24GB 上实测跑通，峰值 14.94GB、双向首音
   约 2.0–2.2s；成为当前 3090 上唯一跑通的中英流式 E2E 候选。下一步应在同机同数据
   上做与 Seamless/级联的质量-延迟对照。
3. **UniSS 1.5B**：作为离线 expressive/音色/时长保持对照；不纳入实时路径。
4. **X-Translator**：只借鉴/验证说话人 prompt 与分段提交；不复现 LMT-8B 评测栈，
   也不作为端到端替代；先确认 LICENSE 文件、server README、评估代码。

## 还没确认的点

- S3 streaming 权重是否有明确许可（HF streaming 模型卡没有 license 标签）。
- SimulS2ST-Omni 的长音频、多轮会话、L=1、多说话人效果，以及与现有级联同卡共存的
  显存/延迟；当前只做了 2 个短样本的可行性测试。
- UniSS 的 GLM-4 tokenizer/BiCodec 商用许可归属与代码使用许可（需作者/法务确认）。
- X-Translator：LICENSE 文件、`server/README.md`、评估代码发布时间、缺失的 TTS 适配器，
  以及论文 18/21 语言与开源后端实际交集（tr/ms/nb）。
- 四家的日语/中文方言能力：目前均无专门支持（X 仅经 Qwen3-ASR 间接继承中文方言）。

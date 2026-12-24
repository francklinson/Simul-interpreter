# 级联方案升级：P0/P1 执行结果（2026-12-24）

> 2026-12-24 晚更新：P0 里的 CosyVoice3 方言/音色克隆已落成可选模式
> `cascade-light`（`cosyvoice` profile），见 [CosyVoice3 模式](cosyvoice-mode.md)；
> P1 的流式级联也已落成可选 `cascade-stream` 模式，见
> [流式级联模式](cascade-stream-mode.md)。本文保留当天的可行性实验数据；实现细节、
> 端到端验证和限制以新模式文档为准。

依据 [级联方案升级调研](cascade-upgrade-research-2026-12-23.md) 的 P0/P1 计划，
在 RTX 3090 24GB 上完成了组件隔离实验、流式原型和快速收益验证。所有实验都
**没有改动生产默认模型/服务配置**；仅落地了经过单测的 TTS 文本规范化扩展。
原始 JSON 在 [docs/benchmarks/cascade-2026-12-24](benchmarks/cascade-2026-12-24/)，
复现脚本在 [scripts/research](../scripts/research/README.md)。

> 样本量说明：CosyVoice / FireRed 每个方向 1 句或 50 句，MT 每方向 50 句，
> VAD 16 条短音频，流式原型 1 条 7.44s 音频，模式对比 2 条音频。结论用于
> 筛选方向，不代替大规模 MOS/生产验收。

## 结论速览

| 组件 | 结论 | 是否切换默认 |
|---|---|---|
| TTS（CosyVoice3 0.5B） | 方言输出和音色克隆可行，但首音 0.95–1.54s、无葡语、需固定旧版 transformers | **否**；保留 Qwen3-TTS 0.6B，CosyVoice 作为方言/克隆可选路径 |
| MT（Index-Translate 2B） | FLORES 12 方向宏平均 chrF 48.68 vs Hy-MT2 48.81（持平）；术语遵循 51.5% vs 84.7%；显存更低 | **否**；保留 Hy-MT2-7B Q4，Index 留作 150 语种扩展候选 |
| ASR（FireRedASR2-AED） | 更快、更小，但 FLEURS 中文/英文/粤语 CER/WER 均差于 Qwen3-ASR；且只支持中英 | **否**；保留 Qwen3-ASR-1.7B |
| 流式 | Qwen3-ASR 在 audio.cpp 的 streaming 是 **buffered**，无法提前出字；改用 Confucius4-R2T2 后首音 2.88s（语音结束前 4.56s） | 原型通过，**未接生产**；需先确认许可与运行时改造 |
| 快速收益 | TTS 数字/日期/单位/货币/缩写规则已落地；VAD fast 约省 0.16s；MT context +2.17 chrF；模式路由维持现状 | TTS 规范化**已采纳**；VAD/context 保持可选 |

## P0.1 CosyVoice3 0.5B

环境：`Fun-CosyVoice3-0.5B-2512`，0.5B，Apache-2.0；参考音频
`asset/zero_shot_prompt.wav`；流式 `stream=True`；ASR 回听用 Qwen3-ASR-1.7B。
注意：CosyVoice3 需要 `transformers==4.51.3`；用 5.x 时会输出乱码。本地为
torch 2.7 时还要把 Qwen2 encoder 以 float32 加载（否则 bf16/float matmul 报错）。

### 9 语言 + 5 方言 + 零样本克隆

| 用例 | ASR 回听 CER/WER | 首音 | RTF | 说话人相似度 |
|---|---:|---:|---:|---:|
| zh 普通话 | 0.00% | 949.9ms | 0.498 | 0.72 |
| en | 0.00% | 1295.2ms | 0.395 | 0.70 |
| ja（片假名转换后） | 8.33% | 1541.7ms | 0.361 | 0.79 |
| ko | 0.00% | 1313.8ms | 0.374 | 0.72 |
| de | 0.00% | 1510.5ms | 0.376 | 0.75 |
| es | 0.00% | 1313.9ms | 0.358 | 0.73 |
| fr | 0.00% | 1125.5ms | 0.402 | 0.72 |
| it | 0.00% | 1389.1ms | 0.348 | 0.74 |
| ru | 0.00% | 1379.7ms | 0.349 | 0.74 |
| 四川话 | 0.00% | 1494.4ms | 0.394 | 0.74 |
| 广东话 | 0.00% | 1524.9ms | 0.375 | 0.70 |
| 上海话 | 23.53% | 1490.5ms | 0.392 | 0.74 |
| 东北话 | 0.00% | 1493.9ms | 0.406 | 0.68 |
| 闽南话 | 23.53% | 1529.2ms | 0.348 | 0.77 |
| 零样本克隆（en） | 0.00% | 1509.5ms | 0.354 | 0.79 |

- 5 种方言的 ASR 文本均为可懂的方言/近方言内容；上海话、闽南话的 CER 偏高来自
  方言词/读音差异（例如闽南话“我用前日下晡去公园散步……”），不是乱码。
- 日语必须先转成片假名；这是 CosyVoice3 的明确输入限制。
- 模型显存：TTS 进程约 **4.4GB**（`nvidia-smi`），`max_memory_allocated` 3.58GB。
- 模型加载约 5s；推理 RTF 0.35–0.50。
- 中文/英文/韩文/其他语言的标准发音都通过 Qwen3-ASR 回听；英语克隆与标准语言
  均正确。
- CosyVoice3 不支持葡萄牙语；Qwen3-TTS 的 10 种目标语言包含葡语。

### 对照：Qwen3-TTS 0.6B（当前默认）

同一批 9 个语言句子，使用当前 `Qwen3-TTS-12Hz-0.6B-CustomVoice`：

| 指标 | Qwen3-TTS 0.6B | CosyVoice3 0.5B |
|---|---:|---:|
| ASR 回听错误 | 0/9 | 1/9（ja 8.33%） |
| 离线整段 RTF | 0.517–0.530 | 0.348–0.498 |
| 离线整段 wall | 1.97–3.71s | 0.90–1.66s |
| audio.cpp 首音 | 约 18–27ms（既有生产基线） | 流式首音 0.95–1.54s |
| 显存 | TTS 约 3.1GB（加 ASR 7.6GB） | TTS 约 4.4GB |
| 方言输出 | 无 | 18+ 中文方言 |
| 零样本音色克隆 | CustomVoice 不支持 | 支持（相似度 0.79） |
| 目标语言 | 10（含 pt） | 9（无 pt） |

**判断**：CosyVoice3 适合作为“中文方言输出 + 音色克隆”的专门能力；不适合替代
低延迟、10 语言、固定音色的 Qwen3-TTS 默认路径。当前 24GB 下
cascade+Seamless 已约 19.6GB，直接再加载 4.4GB 的 CosyVoice 会过于紧张。

**混合 TTS 路由设计（未实施）**：
- 默认：Qwen3-TTS 0.6B + audio.cpp，保留 10 语言、17–27ms 首音、9 个预置音色；
- 可选：CosyVoice3 作为独立 TTS 服务，只在“方言输出/音色克隆”会话启用；
- 为避免与 Seamless 同驻，可提供 `cascade-light` profile（不加载 Seamless），
  此时 cascade 约 13GB + CosyVoice 4.4GB 可放进 24GB；
- 前端需要把“中文（四川话/广东话/…”）作为目标输出和“保留源说话人音色”作为
  会话选项；这涉及目标列表、音色 prompt、流式协议和 profile 切换，下一阶段做。

## P0.2 Index-Translate-2B vs Hy-MT2-7B Q4

同一批 FLORES-200 12 方向、每方向 50 句、seed 20261221；Hy-MT2 经生产 MT 服务，
Index 用默认中文翻译 prompt + 贪心解码（transformers 5.6.2，Qwen3.5）。

| 方向 | Index chrF | Hy-MT2 chrF | ΔchrF | Index p50 | Hy p50 |
|---|---:|---:|---:|---:|---:|
| en>zh | 38.85 | 39.40 | -0.55 | 341ms | 287ms |
| zh>en | 59.03 | 59.95 | -0.92 | 406ms | 308ms |
| en>ja | 42.67 | 42.02 | +0.65 | 461ms | 526ms |
| ja>en | 57.80 | 58.80 | -1.00 | 397ms | 308ms |
| en>fr | 69.93 | 69.05 | +0.88 | 511ms | 434ms |
| fr>en | 66.52 | 66.63 | -0.11 | 414ms | 326ms |
| zh>fr | 56.26 | 55.76 | +0.50 | 532ms | 447ms |
| fr>zh | 34.11 | 33.00 | +1.11 | 356ms | 302ms |
| zh>ja | 36.33 | 36.52 | -0.19 | 458ms | 552ms |
| ja>zh | 32.17 | 31.80 | +0.37 | 344ms | 297ms |
| fr>ja | 36.42 | 39.39 | -2.97 | 484ms | 545ms |
| ja>fr | 54.11 | 53.39 | +0.72 | 521ms | 466ms |
| **宏平均** | **48.68** | **48.81** | **-0.13** | — | — |

- Index 2B 的宏平均与 Hy-MT2-7B Q4 基本持平；在 en>fr、zh>fr、fr>zh、ja>fr 略好，
  在 fr>ja（-2.97）、ja>en（-1.00）、zh>en（-0.92）略差。
- 延迟：Index p50 341–532ms；Hy-MT2 p50 287–552ms，整体接近。
- 显存：Index 2B `max_memory_allocated` 3.76GB（BF16）；Hy-MT2 7B Q4 约 5.6GB。
- **术语遵循**（IFMTBench 术语子集 40 条/196 术语，同 seed 子集）：

| 指标 | Hy-MT2-7B Q4 | Index-Translate-2B |
|---|---:|---:|
| 无术语表术语命中率 | 28.57% | 26.53% |
| 带术语表术语命中率 | **84.69%** | 51.53% |
| 带术语表全术语句比例 | **75.0%** | 47.5% |
| 术语表 p50 / p90 | 294ms / 6119ms | 302ms / 3513ms |

- **上下文**（Hy-MT2，IFMTBench 多约束含背景子集 15 条代理测试）：

| 配置 | chrF | 术语命中 | p50 |
|---|---:|---:|---:|
| 基线（无术语/无上下文） | 48.49 | 12.77% | 1024ms |
| 仅术语表 | 62.93 | 97.87% | 1137ms |
| 仅背景上下文 | 55.08 | 37.23% | 1296ms |
| 术语表 + 背景上下文 | **65.10** | 97.87% | 1299ms |

  上下文在带术语表基础上再 +2.17 chrF，代价约 +160ms p50；这里用 IFMTBench 背景
  作代理，生产的多轮上下文（前 2 段原文/译文）机制相同，但样本不同。

**判断**：没有充分理由把生产 MT 从 Hy-MT2-7B Q4 换成 Index-Translate-2B；Index
在术语遵循上明显更弱。Index 2B 只在“需要 150 语种/更小显存”时值得再评估；
9B/35B 需要量化后另测。Hy-MT2 的上下文和术语表应继续作为按需能力。

## P1.3 FireRedASR2-AED

FLEURS validation，每语言 50 句（同 seed 20261221）；Qwen3-ASR-1.7B 用 auto 模式，
FireRedASR2-AED 用 bf16、beam 3；FireRed 不接收语言 hint。

| 语言 | Qwen3-ASR-1.7B | FireRedASR2-AED | 指标 |
|---|---:|---:|---|
| 中文普通话 | **6.11%** | 8.21% | CER |
| 英语 | **2.55%** | 5.94% | WER |
| 粤语 | **4.26%** | 35.93% | CER |

- FireRed 更快：RTF 0.022–0.026；Qwen 延迟 p50 约 312–341ms（含 1.7B 生成）。
- FireRed 模型约 4.5GB，Apache-2.0；加载约 4.9s。
- 粤语差距很大一部分是写法差异：FireRed 输出简体/“啲”，参考是繁体书面粤语；
  但即使中文和英文，FireRed 在 FLEURS 上也没有优于 Qwen3-ASR。
- FireRedASR2 只支持中文（含 20+ 方言）、英文和中英混说；不支持日/韩/法/德/西/
  俄等当前界面多语言源语。Qwen3-ASR 仍是综合最佳选择。
- 论文宣称的普通话优势未在 FLEURS 子集复现；如需中文专用档，应换用中文电话/
  会议/方言数据重新评测，并做成按源语言路由，而不是替换主 ASR。

## P1.4 流式级联

### 1) Qwen3-ASR 的 streaming 不能提前出字

在 audio.cpp 中把 Qwen3-ASR 配成 `mode=streaming`，用 live endpoint 实时送入音频：

| 音频 | chunk 参数 | 结果 |
|---|---|---|
| 7.44s 中文 | `audio_chunk_seconds=1` | 只在结束时收到一个 delta；`ttft_ms=7158.6` |
| 18.38s 中文 | 1/2/5 秒 | 仍只在结束时收到一个 delta；`ttft_ms=18085–18115` |

即 **audio.cpp 的 Qwen3-ASR streaming 是 buffered 实现**，不产生说话中的部分
文本；不能靠它把首音提前。Qwen3-ASR 的官方 vLLM streaming 实现未在本轮验证。

### 2) 改用 Confucius4-R2T2 的低延迟 LSP 流式 ASR

`Confucius4-R2T2`（网易有道，Qwen3-ASR-1.7B 的 LSP 流式微调）通过 audio.cpp
`confucius4_r2t2` 家族接入，实时重放 7.44s 中文音频，配套 Hy-MT2 与
Qwen3-TTS 0.6B，使用“标点切分 + 550ms 稳定 + 结束兜底”的增量提交策略：

| 事件 | 时间（从开始送音频计） |
|---|---:|
| 首个 ASR partial | 2.084s |
| 首个提交 | 2.724s（“因为远离大陆，”） |
| 首个译文 | 2.864s（137.5ms） |
| 首个 TTS 首块 | 2.875s（TTS 首块 21.8ms） |
| 语音结束 | 7.44s |
| 首音早于语音结束 | **4.565s** |
| 最终 ASR 完成 | 8.106s |
| 最终 ASR CER | **5.71%**（与离线 Qwen3-ASR-1.7B 相同） |

- 最终译文由 4 个增量段组成；服务端 TTS 首块 21.8–29.6ms，MT 137–273ms。
- 流式原型进程显存：Confucius 4.66GB + TTS 2.33GB + Ollama 5.60GB ≈ **12.6GB**。
- 对比同一条音频的级联模式：首音在语音结束后 1.396s（本次冷/长文本条件；历史基线
  0.87s）。流式原型首音在语音结束前 4.565s，约提前 **5.4–6.0s**。
- 代价与限制：
  - 需要 append-only ASR 的稳定提交；若模型修订已提交文本，会带来字幕/TTS 重播；
  - 当前只测了 1 条中文音频、1.7B 模型、zh→en；多语言/噪声/长音频未测；
  - MT 对专有名词（“科隆群岛”→Colón/Cloning Islands）仍会错；增量段之间不共享
    上下文（可加 context 改善）；
  - 模型权重许可为 **NetEase Model Use License**（非 Apache）；主训练语言为
    中文/英文，另有 10 语言跨语言迁移；上线前需确认许可。
  - 需要在 audio.cpp 重建时加入 `confucius4_r2t2`；现有生产二进制已备份为
    `audiocpp_server.bak-11937ed`。

**判断**：Qwen3-ASR 的 audio.cpp streaming 不满足低延迟增量目标；Confucius4-R2T2
验证了“流式 ASR + 增量 MT + 增量 TTS”能让首音早于说话结束。下一步应先确认
许可，再做实时会话接入、修订/重播策略和多语言回归；本轮不切换生产。

## P1.5 快速收益

### VAD profile

16 条 2.5–5.2s 的 FLEURS 中英短音频（后接 2s 静音），比较 fast/balanced/accurate：

| Profile | 静音阈值 | 过度切分 | 段事件相对 clip 结尾 |
|---|---:|---:|---:|
| fast | 400ms | 0/16 | -401.2ms |
| balanced | 550ms | 0/16 | -241.2ms |
| accurate | 700ms | 0/16 | -81.2ms |

fast 比 balanced 约早 **0.16s** 结束，16 条中未出现过度切分；由于音频尾部本身可能
含静音，上表的负值不等于“说话结束后延迟”。本轮不改变默认 balanced；如需再降
首音，可在更大回归集上验证后切 fast。

### MT 上下文

见 P0.2 的上下文表：带术语表时，背景上下文再 +2.17 chrF，代价约 +160ms p50。
建议保持默认关闭（`SIMUL_MT_CONTEXT_TURNS=0`），对长对话/跨句一致性敏感的会话
按需开 `SIMUL_MT_CONTEXT_TURNS=2`；是否默认开启需在真实多轮样本上复测首音和
质量后再定。

### TTS 文本规范化（已落地）

`app/tts_text.py` 新增保守规则，仅作用于中文（含粤语）和英文：

- 中文/粤语：`2026-12-23` → `2026年12月23日`；`14:30` → `14点30分`；
  `12.5%` → `百分之12.5`；`5km/3kg` → `5公里/3公斤`；`30°C` → `30摄氏度`；
  `$12.5` → `12.5美元` 等；
- 英文：`2026-12-23` → `December 23, 2026`；`12.5%` → `12.5 percent`；
  `5km/3kg` → `5 kilometers/3 kilograms`；`$1,250.50` → `1,250.50 dollars`；
  `e.g./i.e./vs./No.` 等缩写展开；
- 其他语言保持原文不变，避免误改法语/德语等；
- 数字保留阿拉伯数字，由 TTS 原生读法处理；
- 新增 3 个单测；全量 **27 个测试通过**（`Ran 27 tests ... OK`）。

未做人工 MOS/听感评测；这属于安全规范化，不改变译文文本本身。

### 同集模式对比（2 条音频）

同一条 7.44s 中文 → 英文、4.14s 英文 → 中文；测试客户端等待 ready 后按 32ms
实时发送，首音时间从开始送音频计：

| 模式 | 音频 | 首音 | 相对最后发送 | 相对语音结束 | 输出 |
|---|---|---:|---:|---:|---|
| 级联 | zh→en | 8.836s | +1.30s | 结束后 1.40s | 有源文/译文，译文较好但专名错 |
| 级联 | en→zh | 5.345s | +1.16s | 结束后 1.21s | 有源文/译文；源 ASR 把 Lakkha Singh/bhajans 听错 |
| Seamless | zh→en | 3.658s | -3.89s | 结束前 3.78s | 无源文；出现 “Because because…” 重复，质量较差 |
| Seamless | en→zh | 无输出 | — | — | 该 4.14s 样本未产生翻译 |
| Simul | zh→en | 3.931s | -3.61s | 结束前 3.51s | 无源文；译文可用，专名错（Kerguelen） |
| Simul | en→zh | 2.961s | -1.23s | 结束前 1.18s | 无源文；译文可用，bhajans 音译偏差 |

- 级联首音在语音结束后约 1.2–1.4s（本次样本/长文本；历史基线为 0.87s）；
  Seamless/Simul 在说话中即开始出音，符合其流式设计。
- 质量上，本批样本中 Seamless 出现重复/漏译，Simul 的译文相对完整但只支持
  中英双向，级联提供源文、音色、术语和 10 语种。
- 路由结论不变：**级联为默认/多语言/需源文与音色；Seamless 作为 36 目标覆盖的
  补充（日语和部分方向需人工把关）；Simul 作为中英低延迟、音色保持的专门模式**。

## 落地与后续

**已落地**：
- `app/tts_text.py` 的文本规范化扩展 + 3 个单测（27 tests OK）。
- 研究文档、原始结果 JSON、复现脚本；未修改 ASR/MT/TTS 生产默认模型、服务配置、
  页面模式或 boot profile；实验结束后已恢复 Simul profile。
- audio.cpp 重建为包含 `confucius4_r2t2` 的二进制（生产 TTS 配置不变；旧二进制
  备份 `build/cuda-rel/bin/audiocpp_server.bak-11937ed`）。

**建议下一步**：
1. 若接受 NetEase 权重许可：把 Confucius4-R2T2 流式路径接入一个可选
   `cascade-stream` 模式，补多语言/噪声/长音频和修订重播验证；
2. ~~若方言/音色克隆是优先需求：做 `cascade-light` + CosyVoice3 可选服务，
   前端增加方言目标与“保留音色”选项~~ **已于 2026-12-24 晚实现**，见
   [CosyVoice3 模式](cosyvoice-mode.md)；
3. Hy-MT2 保持默认；把上下文做成会话选项，在真实多轮数据上评估默认值；
4. Index-Translate 仅在 150 语种扩展或显存受限时再评估；FireRed 仅在中文专用
   路由场景下用中文/方言数据重测；
5. VAD fast 可在更大回归集验证后默认化；TTS 规范化需一次真实听感抽检。

## 复现

- 脚本：[scripts/research](../scripts/research/README.md)
- 原始结果：[docs/benchmarks/cascade-2026-12-24](benchmarks/cascade-2026-12-24/)
- 计划与候选：[cascade-upgrade-research-2026-12-23.md](cascade-upgrade-research-2026-12-23.md)

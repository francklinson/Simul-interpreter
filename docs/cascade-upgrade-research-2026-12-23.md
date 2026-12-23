# 级联方案升级调研（2026-12-23）

> 执行结果见 [级联方案升级结果（P0/P1）](cascade-upgrade-results-2026-12-24.md)。

在确认可公开下载的端到端方案有限（LIVoice-Simul 需申请；Hibiki-Zero 只覆盖欧语→英语）
之后，继续把级联方案作为主线。本页只讨论**现有级联（ASR → MT → TTS）**的升级路径，
不替换成 E2E。

## 当前基线与瓶颈

| 组件 | 当前选择 | 覆盖/能力 |
|---|---|---|
| VAD | Silero VAD，balanced：静音 550ms，最长 5.5s | 中文方言/静音/噪声 |
| ASR | Qwen3-ASR-1.7B | 23 个源语言入口（模型 30 种）+ 22 种中文方言 |
| MT | Hy-MT2-7B Q4_K_M（Ollama） | 33 语种 + 5 种民汉/方言变体；术语表/上下文/风格指令 |
| TTS | Qwen3-TTS 0.6B（audio.cpp 流式） | 10 种语言、9 个预置音色；无方言输出、无零样本克隆 |
| 首音 | 0.87s 中位数（VAD 0.55s + ASR 0.18s + MT 0.24s + TTS 首块 0.03s） | 短句级同传 |

主要瓶颈（按用户可感知程度排序）：

1. **目标语种上限 10 种**：MT 支持 33 种，但 Qwen3-TTS 只有 10 种；阿拉伯语、泰语、
   越南语等不能作为目标语音。
2. **没有方言 TTS**：22 种中文方言只覆盖识别；输出仍是标准普通话/其他目标语。
3. **没有音色克隆/说话人保持**：9 个固定音色；无法用源说话人的声音。
4. **句子级等待**：等 VAD 收句 + 整段 ASR + 整段 MT；没有增量字幕/边识别边翻译。
5. **VAD 550ms 是最大固定等待**；`max_speech_ms=5500` 会切断长句。
6. **TTS 文本规范化仍有限**：数字、日期、单位、金额、缩写和中英混读未系统处理。
7. **MT 上下文默认关闭**；长对话跨句一致性和术语命中还依赖显式配置。

## 候选组件

### TTS

| 方案 | 规格/语言 | 流式 | 许可 | 3090 可行性 | 价值 |
|---|---|---|---|---|---|
| **Qwen3-TTS 0.6B/1.7B**（当前） | 10 语言、9 音色；无方言/无克隆 | audio.cpp 流式，首块约 17–27ms | Apache-2.0 | 已运行 | 延迟最好；SceneTTS-Bench 中音色一致性、节奏最好，情感表达偏弱 |
| **Fun-CosyVoice3-0.5B-2512** | 0.5B；9 语言（英/中/日/韩/德/西/法/意/俄，**无葡语**）+ 18+ 中文方言；零样本音色克隆；双向流式（最低约 150ms） | 是 | Apache-2.0 | 0.5B，需实测 VRAM/RTF；基本可行 | **最值得测**：补方言输出 + 音色克隆；但需要新 TTS 服务替换/并存 audio.cpp |
| **Fish Audio S2** | 大量语言（英/中/日/韩/西/葡/阿/俄/法/德/意等 20+，含粤语）；流式；表达控制 | 是 | Fish Audio Research License（研究/非商业；S2 Pro） | 需实测；权重较小 | 可用来突破 10 目标语种限制；但许可/开源性、质量和集成需核对 |
| IndexTTS-2 | 中/英为主，情感/零样本 | 待核 | 需核对 | 待测 | 情感强但多语言/方言弱，不是首选 |
| Fish-S2（benchmark） | 多语言/表达强 | 是 | 研究许可 | 待测 | 同 Fish Audio S2 |

**判断**：保留 Qwen3-TTS 作为标准 10 语言/低延迟默认路径；把 CosyVoice3 作为
**中文方言输出 + 零样本音色克隆**候选，做混合 TTS 路由（如 `pt` 继续走 Qwen3-TTS）。
若目标语种要超过 10 种，再评估 Fish Audio S2 及其许可。

### MT

| 方案 | 规格 | 语言/能力 | 许可 | 3090 | 备注 |
|---|---|---|---|---|---|
| **Hy-MT2-7B Q4**（当前） | 7B，Ollama Q4，约 5.5GB | 33 语种 + 5 变体；术语表/上下文/风格模板 | 模型卡 Apache-2.0 | 已运行 | 当前基线；FLORES 12 方向 chrF 45.83→47.49（7B vs 1.8B） |
| **Index-Translate 2B / 9B / 35B-A3B** | 2B ≈8GB BF16 起步；9B ≈19.3GB BF16；35B-A3B 预览 | 150 语言；通用翻译、术语/风格/上下文指令、语音翻译、长文档、受控配音 | Apache-2.0 | 2B 可；9B 需量化/单独评估；35B 不适合 24GB | **值得 A/B**：2B 可能以更小显存达到接近 7B 的质量；9B 量化后有无机会 |
| PLaMo 3 Translate 8B/2B | 8B/2B | 多语言翻译 | 需核对 | 2B 可 | 另一候选，优先级低于 Index-Translate |
| X-Translator LMT-8B | 8B | 级联评测后端 | 代码/论文许可复杂；评测栈 21.6GB | 不适合当前融合 | 只作为流式运行时参考 |

**判断**：先做 **Index-Translate-2B vs Hy-MT2-7B Q4** 的 FLORES/IFMTBench/领域 A/B；
如果 2B 质量接近且显存更低，可释放显存给新 TTS 或 Seamless；9B 只有在量化后实测
能放进 24GB 且质量明显提升时才考虑。

### ASR

| 方案 | 规格 | 语言/方言 | 许可 | 3090 | 备注 |
|---|---|---|---|---|---|
| **Qwen3-ASR-1.7B**（当前） | 1.7B，约 4.4GB | 多语言 + 22 中文方言；当前 UI 23 源语言 | Apache-2.0 | 已运行 | 综合多语言/方言的最佳现成选择；官方 `qwen_asr` 有 streaming state，但需要 vLLM 后端 |
| **FireRedASR2-AED** | 1.1B，约 4.5GB | 中文（普通话 + 20+ 方言）、英文、中英混说 | Apache-2.0 | 可（4.5GB） | 中文普通话 CER 优于 Qwen3-ASR-1.7B（3.05% vs 3.76%）；**不支持日/韩/法/德/西等**，不能整体替换 |
| FireRedASR2-LLM | 8B+ | 中文优先、中英 | Apache-2.0 | 24GB 与 TTS/MT 共存困难 | 不优先 |
| FireRedASR2S 配套 | FireRedVAD / FireRedLID / FireRedPunc | VAD/语种/标点 | Apache-2.0 | 小 | 可作为端点/标点/语种识别组件评估 |

**判断**：Qwen3-ASR 仍是多语言主 ASR；FireRedASR2-AED 只在“中文/方言优先、可接受
放弃其他源语种”或“按源语言路由”时值得考虑。当前不建议为此增加 4.5GB 常驻。

### 流式与运行时

- **Qwen3-ASR streaming**：本机 `qwen_asr` 已有 `ASRStreamingState`、
  `streaming_transcribe`、`finish_streaming_transcribe`，但代码要求 **vLLM 后端**；
  audio.cpp 的 C++ ASR 也可提供 streaming/partial，目前未接入。
- **增量 MT**：用稳定前缀/连续两次一致的 partial 结果触发翻译；需要处理重译、
  字幕修订、TTS 重复播放。X-Translator 的增量提交/显示分离可作为参考，但它的
  评测栈/延迟不适合整体照搬。
- **语义端点**：用 ASR 标点/稳定前缀替代纯能量+静音；可减轻 5.5s 强制切句。
- **VAD**：`fast` 400ms vs `balanced` 550ms；可省约 0.15s 固定延迟，需要回归
  误切/漏切。
- **TTS 文本规范化**：数字/日期/单位/金额/缩写/中英混读；当前 `tts_text.py` 只做
  NFKC、Markdown 清理和词典替换。
- **说话人 prompt**：CosyVoice3 零样本克隆或 X-Translator 的每说话人 6s 参考音频；
  可作为独立增强，不改变 MT/ASR。

## 推荐路线

### P0：先做两个隔离组件实验（不改生产链路）

1. **TTS：CosyVoice3 0.5B 可行性**
   - 目标：中文方言输出、零样本音色克隆、150ms 流式、合规许可。
   - 测试集：9 种语言 + 至少 5 种方言各若干句；同一 prompt 用 Qwen3-TTS 0.6B 对照。
   - 指标：VRAM、首音、RTF、ASR 回听 CER/WER、说话人相似度、人工试听、方言可懂度。
   - 若通过：设计混合 TTS 路由（Qwen3-TTS 保 `pt` 与最低延迟；CosyVoice3 负责方言/
     克隆），需要新增 TTS 服务并替换/并存 audio.cpp。
2. **MT：Index-Translate-2B vs Hy-MT2-7B Q4**
   - 目标：更低显存、同等或更好质量；150 语言/指令遵循。
   - 评测：FLORES-200 现有 12 方向、IFMTBench、术语表、带上下文多轮、长句。
   - 指标：COMET-22/chrF/BLEU、术语命中、人名/数字保持、首 token/整段延迟、显存。
   - 若 2B 不达标，再评估 9B 量化；不要先上 35B。

### P1：再决定是否做架构升级

3. **ASR**：FireRedASR2-AED 对中英/方言子集 A/B；只考虑按源语言路由或中文专用档，
   不替换多语言 Qwen3-ASR。
4. **流式**：Qwen3-ASR streaming（vLLM/audio.cpp）+ 稳定前缀增量 MT + 语义端点；
   先做离线重放验证，再接实时会话；目标首音 <0.5s、说话时即出现增量字幕。
5. **目标语种扩展**：仅当 Fish Audio S2 许可/质量/Vram 过关且 MT/TTS 能联动时，
   再增加阿拉伯语、粤语等目标；否则保持 10 语种 + Seamless 覆盖。

### 快速收益（可在 P0 前先做）

- 回归 `SIMUL_VAD_PROFILE=fast` 对延迟/误切的影响；
- 评估把 `SIMUL_MT_CONTEXT_TURNS=2` 设为默认或按会话开启；
- 扩展 `TTSTextNormalizer` 的数字/日期/单位/货币/缩写/中英混读规则；
- 对比级联与 Seamless/Simul 在同一批样本上的首音/质量，明确各语种路由。

## 不建议

- 用 FireRedASR2 整体替换 Qwen3-ASR：失去日/韩/法/德/西/俄等 20+ 源语言；
- 直接上 Index-Translate-9B BF16 或 35B：与 TTS/MT/Seamless 共存超出 24GB；
- 照搬 X-Translator 官方栈：评测栈 21.6GB、延迟 2.6–4.1s，且许可证/评估代码有问题；
- 在没有 MT/TTS 支撑时单独扩目标语种——当前瓶颈在 TTS 侧；
- 把 CosyVoice3 当 Qwen3-TTS 的完全替代：它没有葡语，且 Qwen3-TTS 在音色一致性/
  低延迟上仍是当前默认路径。

## 参考

- [Fun-CosyVoice3-0.5B-2512](https://huggingface.co/FunAudioLLM/Fun-CosyVoice3-0.5B-2512)
- [CosyVoice3 语言/方言说明](https://cosyvoice.org/cosyvoice-3)
- [Fish Audio S2](https://fish.audio/zh-CN/s2/)
- [Index-Translate 技术报告](https://arxiv.org/html/2609.40181v2)
- [Index-Translate-2B](https://huggingface.co/IndexTeam/Index-Translate-2B)
- [Index-Translate-9B](https://huggingface.co/IndexTeam/Index-Translate-9B)
- [FireRedASR2-AED](https://huggingface.co/FireRedTeam/FireRedASR2-AED)
- [FireRedASR2S](https://github.com/FireRedTeam/FireRedASR2S)
- [Qwen3-ASR streaming（qwen-asr 实现，需 vLLM）](https://pypi.org/project/qwen-asr/)
- [X-Translator 深度调研](x-translator-deep-dive-2026-12-22.md)

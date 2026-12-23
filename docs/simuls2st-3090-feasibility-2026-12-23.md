# SimulS2ST-Omni 3B 在 RTX 3090 24GB 上的可行性实测

日期：2026-12-23
结论：**可行。** 官方 WebSocket demo 在 RTX 3090 24GB 上成功完成
zh→en 和 en→zh 流式语音到语音翻译；峰值显存约 **14.94GB**（含桌面/浏览器），
剩余约 9.1GB；无需源码补丁、无需量化、无需 flash-attn。

## 环境与资产

- 代码：`hasaki321/SimulS2ST-Omni` @ `6b59171`；Apache/MIT 许可。
- 权重：Hugging Face `HA-SA-ki/SimulS2ST-Omni`（本地经 `hf-mirror.com` 下载），
  18.85GB；`MANIFEST.sha256` 全部校验通过。
- Python：3.12.3（README 写 3.10；本机没有 3.10，用 3.12 跑通）；
  torch 2.7.1+cu128（README 写 2.6.0+cu124）；
  transformers 4.52.3；peft 0.18.1；accelerate 1.12.0。
- SimulEval：PyPI `simuleval==1.1.4`（GitHub 子模块 clone 失败，但 demo 只需要该包）。
- 原始依赖通过 `requirements.txt` 安装；`demo.server` / `src.inference` /
  `src.agents` 全部 import 成功。
- 推理实现：Qwen2.5-Omni-3B Thinker + OmniTalker + VoiceBox/Vocos；
  `attn_implementation="sdpa"`；加载后删除 visual module 和 `token2wav` 以省显存。
- 服务的 `--thinker-num-beams` 使用默认 **4**；`latency_multiplier=2`；
  输入 16kHz mono，输出 24kHz。

## 运行结果

测试输入：

- zh→en：`/tmp/nice_to_meet_you_16k.wav`（中文“很高兴认识你”，2.4s）
- en→zh：`seamless_streaming/data/en_test_16k.wav`（英文 3.2s）

| 方向 | 源时长 | 输出时长 | 输出文本 | first_audio | chunk 就绪后 lag | session RTF |
|---|---:|---:|---|---:|---:|---:|
| zh→en | 2.4s | 1.2s | `Nice to meet you,` | **2.179s** | 0.179s | 1.358 |
| en→zh | 3.2s | 2.8s | `今天天气很好。我们去公园散步吧。` | **2.003s** | 0.003s | 1.253 |

- 服务启动到 `Agent ready`：约 **8 秒**（含加载 18.85GB 权重）。
- 显存峰值：**14,944 MiB 已用 / 9,158 MiB 剩余**（`nvidia-smi` 报 24,576 MiB 总显存，
  测试时桌面常驻约 1.2GiB）；测试结束时只剩桌面约 1.1GiB 占用。
- 输出音频：`outputs/demo/simul_zh2en.wav`（1.20s @ 24kHz）、
  `outputs/demo/simul_en2zh.wav`（2.80s @ 24kHz）；峰值样本幅度 0.694 / 0.995。
- 日志：`logs/simul-server-zh2en.log`、`logs/simul-client-zh2en.log`、
  `logs/simul-server-en2zh.log`、`logs/simul-client-en2zh.log`。

## 与 S3-S2ST / Seamless / 现有级联的初步对照

| 项目 | SimulS2ST-Omni 3B（本机实测） | S3-S2ST 4B（本机实测） | SeamlessStreaming（历史实测） | 现有级联 |
|---|---|---|---|---|
| 3090 24GB 结果 | **可行，峰值 14.9GB** | 不可行，flow-matching 加载 OOM | 可行，峰值约 6.35GB | 可行 |
| 中英流式 | 是，2 个方向都成功 | 是（但本机跑不起来） | 是，但质量不稳定 | 是 |
| 首音(zh→en) | 2.18s（L=2，2s 缓冲） | — | 2.24s | 约 0.87s 中位数（历史测试） |
| 目标语言 | 仅中/英 | 中/英 | 36 个目标语（实际日语失败） | 多语言 + 22 种中文方言 |
| 许可 | 代码 MIT / 权重 Apache-2.0 | 代码 MIT；streaming 权重许可未明确 | CC-BY-NC | 自有/第三方组合 |

- **质量**：这 2 个样本的文本都正确；zh→en 没有出现 Seamless 之前的重复
  （`Nice to meet you . Nice to meet you.`）。但这只是 2 个短样本，**不能替代同机同数据
  的 BLEU/COMET/ASR-BLEU/SIM 对照**。输出音频未做 ASR 回读或主观听感评估。
- **延迟**：L=2 下 first_audio 约 2.0–2.2s；这包含 2s 缓冲策略，chunk 就绪后的计算延迟
  约 0.18s / 0.003s。比现有级联约 0.87s 的首音慢；属于质量-延迟权衡。
- **显存**：峰值 14.9GB，运行后剩余约 9.1GB；与 S3 的 19.33GB 权重不同，
  Simul 的实际峰值明显更低（部分组件/视觉模块被删除或未全程驻留），因此 24GB 有
  可用余量。能否与完整级联并行仍需另测；从数值看不太可能和 10–20GB 级联同卡共存。
- **运行成本**：模型权重 18.85GB，下载耗时约 40 分钟（hf-mirror 并发 range，约 9–10MB/s），
  但装好后启动约 8s；依赖比 S3 简单得多（无自定义 vLLM/容器/自定义 CUDA）。
- **限制**：仍只支持中/英，无日语、无中文方言；demo 是研究级 WebSocket 服务，
  尚无生产鉴权/指标/多会话隔离；未测长音频、多说话人、L=1 等配置。

## 建议

1. **SimulS2ST-Omni 3B 是当前 3090 24GB 上唯一真正跑通的候选**：如果目标明确是
   中英流式 E2E 质量，应优先纳入下一轮评测，而不是继续围绕 S3 调参。
2. 下一步应在同机同数据上做：Seamless / 现有级联 / Simul（以及大显存上的 S3）
   的 BLEU/COMET/ASR-BLEU/SIM + 首音/RTF + 长音频测试；当前只验证了可行性。
3. 多语言 + 中文方言仍不能由 Simul 解决；保留现有级联。X-Translator 仅作为
   说话人 prompt/分段提交的架构参考；UniSS 仅作为离线 expressive 分支。
4. 如果要把 Simul 接入生产，需要先测 L=1 / 多轮长会话 / 与级联共存时的显存，
   以及 24kHz 输出与现有播放链路的对接。

## 复现入口

```bash
cd ~/Audio/e2e-repro/simuls2st
# 默认 zh2en, port 8766, 4 beams
BEAMS=4 bash run_stream_test.sh
# en2zh
DIRECTION=en2zh PORT=8767 BEAMS=4 \
  INPUT=~/Audio/e2e-repro/seamless_streaming/data/en_test_16k.wav \
  bash run_stream_test.sh
```

脚本只启动/停止测试用 demo 服务，不修改或启动生产服务。

## 后续集成结果（2026-12-23）

- 已新增 `app/simul_session.py`，复用现有 8765 网关、网页、麦克风/耳机选择和流式
  播放器，增加「端到端 SimulS2ST-Omni（中英）」模式；详见
  [SimulS2ST-Omni 模式](simuls2st-mode.md)。
- 端到端链路实测通过：Simul profile 网关设置 `SIMUL_SKIP_CASCADE=1`，不加载级联
  ASR/TTS，网关 + Simul 合计约 **15GB / 24GB**，空闲约 9GB；若仍加载级联引擎则约
  21–22GB。不能与完整级联/Seamless 栈同时常驻。
- 真实 headless Chrome + 假麦克风验证：页面切到 Simul 模式、目标列表只剩中英、
  开始/停止、字幕和模式状态均正常；en→zh 字幕得到
  「今天天气不错，我们去公园散步吧。」。
- **长静音递归复读问题已定位并修复**：模型自身在长静音/自条件历史下会复读上一段
  输出，而旧适配器把持续麦克风静音一直喂到用户点停止（没有 VAD/EOS 分段），两者
  叠加导致字幕递归增长。现在网关用现有 Silero VAD 按语音段切分、每段独立上游并
  发送 EOS；纯音频实测（3.84s 中文 + 30s 静音）不再增长，3s 纯静音不再出现
  `In 2008...` 幻觉，香蕉句 + 12s 静音只输出一遍。详见
  [SimulS2ST-Omni 模式](simuls2st-mode.md)。
- **三种模式保留 + 自动切换**：页面保留级联、Seamless、Simul 三个选项；级联与
  Seamless 共用级联 profile（约 19GB），Simul 使用独立 profile（约 15GB）。
  选择当前 profile 不支持的模式时，`POST /api/mode` 自动停止旧栈、卸载 Ollama
  MT 模型并启动目标 profile，页面轮询就绪后重载；实测 cascade→Seamless 即时、
  cascade→Simul、Simul→Seamless、Simul→cascade 均自动完成，显存不叠加。
  最后一次选择作为开机默认 profile。

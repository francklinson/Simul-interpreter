> 2026-12-25 更新：默认（VAD `fast` 400ms + MT context=2）已复测，见
> [默认值复测](#2026-12-25-默认值复测vad-fast--mt-context2)。本文 0.87s / 0.55s 等
> 数字是 2026-12-21 在 `balanced` + 上下文 0 下的历史基线；同一真人用例首音
> 923.8 → **742.6 ms**（-181.2ms，-19.6%），5 用例复测 P50 **729.0 ms**、P90
> **742.2 ms**。历史表保留作对照。

# 实时性能实测

测试日期：2026-12-18（Asia/Shanghai）

2026-12-21 更新：生产默认已切换为 **Qwen3-ASR-1.7B + audio.cpp
Qwen3-TTS-0.6B 流式 + Hy-MT2-7B Q4（Ollama）**；TTS 1.7B 保留为可切换质量档，
Python TTS 0.6B 仍作回退。质量档复测见下方；最终默认配置的首音和显存更低。

## 结论（0.6B 基线）

同一组 5 个双语句子、同一套实时发送方式下，从最后一个语音采样到浏览器收到
第一块译文音频的时间：

| 路径 | 中位数 | P90 | 范围 |
|---|---:|---:|---:|
| 改造前：Python Qwen3-TTS 整段合成后返回 WAV | 2574.7 ms | 3326.5 ms | 2226.1–3422.5 ms |
| 改造后：audio.cpp Qwen3-TTS 流式 PCM | 829.8 ms | 929.0 ms | 786.5–934.4 ms |

中位数降低约 68%，P90 降低约 72%。各用例中位数的平均值从 2794.0 ms 降到
845.8 ms，约快 3.3 倍。

改造前，TTS 是最大瓶颈：整段合成中位数 1781.4 ms，占处理时间的大部分。
改造后，TTS 完成整段流式合成仍需 668.3 ms，但第一块音频在约 17–27 ms
（预热后）就开始返回，因此用户不必等整段音频生成完。此时剩下的主要固定
等待是 VAD 的 0.55 秒停顿。

## 质量档复测（2026-12-21，ASR 1.7B + TTS 1.7B）

使用同一组 5 个用例、相同的实时发送节奏和 VAD 参数，只把 ASR 从 0.6B 升级到
1.7B、audio.cpp TTS 从 0.6B 升级到 1.7B；MT 仍为 Hy-MT2-1.8B。

| 指标 | 0.6B 基线 | 1.7B 质量档 | 变化 |
|---|---:|---:|---:|
| 端到端首音 P50 | 829.8 ms | 842.5 ms | +12.7 ms |
| 端到端首音 P90 | 929.0 ms | 937.7 ms | +8.7 ms |
| 端到端首音范围 | 786.5–934.4 ms | 793.8–946.2 ms | — |
| ASR 中位数 | 172.8 ms | 183.7 ms | +10.9 ms |
| MT 中位数 | 140.5 ms | 137.7 ms | -2.8 ms |
| TTS 完整合成中位数 | 668.3 ms | 706.4 ms | +38.1 ms |
| 三个服务显存合计（nvidia-smi 进程值） | 10,794 MiB | 15,056 MiB | +4,262 MiB |

分用例端到端首音中位数：

| 用例 | 1.7B 质量档 |
|---|---:|
| `zh_human_to_en` | 937.7 ms |
| `zh_tts_to_en` | 806.6 ms |
| `en_tts_to_zh` | 797.4 ms |
| `fr_tts_to_zh` | 842.5 ms |
| `ja_tts_to_en` | 884.8 ms |

结论：模型质量档带来的首音代价约 10–15 ms，本机仍低于 1 秒；远程 1–2 秒预算
主要留给网络 RTT 和客户端侧。显存仍低于 20 GiB，有桌面和突发空间。原始数据见
[audiocpp-stream-1.7b.json](benchmarks/audiocpp-stream-1.7b.json)。

## 质量档端到端：TTS 1.7B + MT 7B（2026-12-21）

在 ASR/TTS 1.7B 的基础上，把 MT 从 Hy-MT2-1.8B 换成官方 Hy-MT2-7B Q4_K_M
（通过 Ollama 常驻）。同一组用例复测：

| 指标 | 1.7B ASR/TTS + MT 1.8B | 1.7B ASR/TTS + MT 7B |
|---|---:|---:|
| 端到端首音 P50 | 842.5 ms | 865.2 ms |
| 端到端首音 P90 | 937.7 ms | 923.8 ms |
| 端到端首音范围 | 793.8–946.2 ms | 826.9–924.9 ms |
| ASR 中位数 | 183.7 ms | 182.7 ms |
| MT 中位数 | 137.7 ms | 150.8 ms |
| TTS 完整合成中位数 | 706.4 ms | 719.1 ms |
| 三服务显存合计（进程值） | 15,056 MiB | 16,142 MiB |

分用例首音中位数（MT 7B）：`zh_human_to_en` 923.8 ms、`zh_tts_to_en`
851.4 ms、`en_tts_to_zh` 829.6 ms、`fr_tts_to_zh` 865.2 ms、`ja_tts_to_en`
889.9 ms。显存由 Ollama 常驻约 5.5 GiB、audio.cpp 约 4.1 GiB、网关约 6.3 GiB
组成；`ollama ps` 显示 `UNTIL Forever`（`keep_alive=-1`）。原始数据：
[audiocpp-stream-1.7b-mt7b.json](benchmarks/audiocpp-stream-1.7b-mt7b.json)。

MT 7B A/B 的质量结果和配对显著性见 [evaluation.md](evaluation.md)；端到端 P50
增加约 23 ms，仍在本机 1 秒内。

## 最终默认：TTS 0.6B（2026-12-21）

100 句/语言、同一生产 ASR 1.7B 的回听 A/B 显示 0.6B TTS 宏平均误差 0.0280，
低于 1.7B 的 0.0364（0.6B 在 en/zh/fr 更低，1.7B 在 ja 更低），首音也低约
3 ms。因此默认 TTS 回到 0.6B；1.7B 保留为
`config/audiocpp-server.1.7b.json` 可选质量档。

当前服务进程显存实测：

| 进程 | 显存 |
|---|---:|
| Ollama（Hy-MT2-7B Q4_K_M） | 5528 MiB |
| Python 网关（Qwen3-ASR 1.7B + Python TTS 0.6B 回退） | 6400 MiB |
| audio.cpp Qwen3-TTS 0.6B | 1714 MiB |
| **三个服务进程合计** | **13,642 MiB** |

五个用例的端到端基准是在更重的 TTS 1.7B 质量档下测得的（P50 865.2 ms /
P90 923.8 ms）；最终 0.6B 的 TTS 首音块和显存均更低，ASR/MT 未变。因此 865.2 /
923.8 ms 仍是最终配置的保守参考，仍明显低于 1 秒。下一轮在原始 case 音频可复用时
可补一次 0.6B 端到端五用例复测。

## 测试环境（0.6B 基线）

- GPU：NVIDIA GeForce RTX 3090 24 GB，驱动 570.211.01，CUDA 12.8
- ASR：Qwen3-ASR-0.6B（Python）
- 翻译：Hy-MT2-1.8B（Python，端口 8002）
- TTS：Qwen3-TTS-12Hz-0.6B-CustomVoice
  - 改造前：Python 推理
  - 改造后：audio.cpp `11937ed`（CUDA，端口 8093）
- 浏览器 / 前端测试：Chrome（headless，假麦克风和假输出设备）；浏览器端
  流式播放另见下文
- 测试时没有其他推理请求；网关启动预热和每个用例的预热轮次都已完成

## 测试方法（0.6B 基线）

- 每个用例是一段 16 kHz 单声道 WAV，内含一个语音段和尾部静音。
- 按浏览器麦克风相同的方式实时发送：每次 512 个采样（32 ms），发送完整段落后
  再发送 `stop`。
- 用 Silero VAD 离线定位最后一个语音采样，客户端记录发送包含该采样的数据块
  的时刻；以收到第一条 `audio`（整段 WAV）或 `pcm`（流式块）消息为终点。
  **这个端到端时间包含服务器等待 0.55 秒静音来确认句子结束的时间。**
- 每个用例先做 1 次预热（不计入），再测 3 次。表中是这些次数的中位数。
- 网关启动时会在后台预热 ASR、MT，以及 audio.cpp 的整段和流式 TTS；预热请求
  不计入表中数据。
- `asr_ms`、`mt_ms` 和 TTS 耗时来自服务器事件。TTS 耗时是完整合成时间；
  流式模式下，它不代表首音时间。
- 改造前的数据在 audio.cpp 集成之前采集；改造后的数据在运行
  audio.cpp 服务时采集。两次使用相同语音、目标语言、音色和发送节奏。

### 用例

语音长度为离线 VAD 测得的语音段长度。

| 用例 | 输入 | 目标 | 音色 | 语音长度 |
|---|---|---|---|---:|
| `zh_human_to_en` | 真人普通话 | 英语 | Ryan | 3.14 s |
| `zh_tts_to_en` | 合成普通话 | 英语 | Ryan | 2.46 s |
| `en_tts_to_zh` | 合成英语 | 中文 | Vivian | 2.69 s |
| `fr_tts_to_zh` | 合成法语 | 中文 | Vivian | 2.34 s |
| `ja_tts_to_en` | 合成日语 | 英语 | Ryan | 2.91 s |

`zh_human_to_en` 来自 `samples/zh_test.mp3`，其余输入由本地 Qwen3-TTS 生成。

## 2026-12-25 默认值复测（VAD fast + MT context=2）

环境：`cascade` profile（Qwen3-ASR-1.7B、Hy-MT2-7B Q4/Ollama、audio.cpp Qwen3-TTS
0.6B），默认 VAD `fast`（400ms）与 MT context=2；无其他推理请求，每个用例 1 次预热 +
3 轮实时发送。用例重建说明见
[scripts/fixtures/benchmark/README.md](../scripts/fixtures/benchmark/README.md)；
**原始 2026-12-21 非真人音频未保留**，因此只有 `zh_human_to_en` 是同源 A/B。

| 指标（15 轮） | 旧默认（balanced/ctx0，历史用例） | 新默认（fast/ctx2，重建用例） |
|---|---:|---:|
| 端到端首音 P50 | 865.2 ms | **729.0 ms** |
| 端到端首音 P90 | 922.8 ms | **742.2 ms** |
| 端到端首音范围 | 826.9–924.9 ms | 686.1–744.3 ms |
| 首个原文 P50 | 696.9 ms | **533.4 ms** |
| 首个译文 P50 | 853.5 ms | **713.1 ms** |

同源真人用例 `zh_human_to_en`（同一 `samples/zh_test.mp3`，3 次中位数）：

| 指标 | 历史 2026-12-21 | 当前默认 |
|---|---:|---:|
| 首音 | 923.8 ms | **742.6 ms**（-181.2ms / -19.6%） |
| 首个原文 | 696.9 ms | **516.3 ms**（-180.6ms） |
| 首音前 VAD 等待 | 550ms | 400ms |

分用例首音中位数（重建用例）：`zh_human_to_en` 742.6、`zh_tts_to_en` 703.2、
`en_tts_to_zh` 691.8、`fr_tts_to_zh` 733.3、`ja_tts_to_en` 737.7 ms；均值 721.7ms。
原始结果：[audiocpp-fast-ctx2-2026-12-25.json](benchmarks/audiocpp-fast-ctx2-2026-12-25.json)
与 [日志](benchmarks/audiocpp-fast-ctx2-2026-12-25.log)。

说明：

- VAD fast 把首个原文/首音整体提前约 165–180ms，与升级结果的 0.15–0.16s 一致。
- 本基准每个用例只有 1 个语音段，**MT context=2 对首段无影响**（无历史）；上下文
  只影响后续段，其质量/延迟见 [evaluation.md](evaluation.md) 与
  [升级结果](cascade-upgrade-results-2026-12-24.md)（带术语表约 +2.17 chrF、
  +160ms p50）。当前 5 个用例不能验证上下文收益。
- 本次 TTS 完整合成时长比历史高（约 1.0–1.14s vs 0.56–0.86s），首音仍更低；总耗时
  主要受 TTS 完整合成影响，不应与首音混用。重建非真人用例只作趋势参考。
- `/tmp` 原始用例若需严格历史对比，应恢复 2026-12-21 `/tmp/bench` 音频后重跑。

## 分用例结果（0.6B 基线）

下表均为端到端首音时间的中位数。

| 用例 | 改造前 | 改造后 | 降低 |
|---|---:|---:|---:|
| `zh_human_to_en` | 3159.2 ms | 929.0 ms | 70.6% |
| `zh_tts_to_en` | 2548.0 ms | 809.2 ms | 68.2% |
| `en_tts_to_zh` | 2530.5 ms | 786.5 ms | 68.9% |
| `fr_tts_to_zh` | 2405.9 ms | 829.8 ms | 65.5% |
| `ja_tts_to_en` | 3326.5 ms | 874.7 ms | 73.7% |

## 组件耗时（0.6B 基线）

所有轮次的中位数：

| 指标 | 改造前 | 改造后 |
|---|---:|---:|
| 端到端首音（含 0.55 s VAD） | 2574.7 ms | 829.8 ms |
| 服务器处理总计（不含 VAD） | 2052.9 ms | 989.4 ms |
| ASR | 180.9 ms | 172.8 ms |
| Hy-MT2 | 138.7 ms | 140.5 ms |
| TTS 完整合成 | 1781.4 ms | 668.3 ms |

audio.cpp 服务报告的 `ttft_ms` 在预热后通常为 17–27 ms；刚重启服务后的第一次
请求约 118 ms。页面条目中的「首音」显示的是这个 audio.cpp TTS 首音指标，不是
包含 VAD / ASR / MT 的端到端时间。「总计」是服务器处理时间，不包含 VAD 的
0.55 秒等待。

## 浏览器端验证（0.6B 基线）

- 流式音频通过 Web Audio 的 `MediaStreamAudioDestinationNode` 接到一个隐藏
  `<audio>`，再对该元素调用 `setSinkId`，因此仍然输出到页面中选择的耳机。
- 在 Chrome 中用真实鼠标点击「开始同传」、默认自动播放策略下验证：流式路径
  会进入 `tts_mode=stream`，Web Audio 处于 running，音频调度正常，所选
  `setSinkId` 生效，控制台无错误。
- 停止播放、继续下一段会话、关闭 audio.cpp 服务后的 Python 整段合成回退、
  以及 audio.cpp 恢复后的流式播放，均单独验证过。
- 9 个音色和 10 个目标语言的 `/api/preview` 都验证过会走 audio.cpp 并返回
  WAV；audio.cpp 不可用时回退到 Python TTS。

浏览器实际出声还会增加少量 Web Audio 调度、音频元素和设备缓冲延迟；上面的
端到端数字是 WebSocket 客户端测量值，不是声学延迟测量。

## 后续可选项

- VAD 的 550 ms 现在是最大固定等待。降低到 350–400 ms 可再省 0.15–0.2 秒，
  但更容易把自然停顿切成两段，需要和断句质量一起评估。
- ASR（约 0.13–0.21 秒）和 MT（约 0.11–0.24 秒）目前仍是整段完成后才进入
  下一环节。audio.cpp 的 ASR 可以运行，但单次 CLI 试跑约 0.22 秒，未明显
  优于现有 Python ASR，因此本次没有替换 ASR。
- 当前仍然是“句子级”同传：字幕在整段识别、翻译完成后出现；流式化的是 TTS
  音频输出。
- Python TTS 回退路径不参与低延迟表；audio.cpp 不可用时切到 Python 后，首次
  合成仍可能带 Python 侧的冷启动开销。

## 原始数据与复测

原始测量结果：

- [baseline-python.json](benchmarks/baseline-python.json)
- [audiocpp-stream.json](benchmarks/audiocpp-stream.json)
- [audiocpp-stream-1.7b.json](benchmarks/audiocpp-stream-1.7b.json)（1.7B 质量档）
- [audiocpp-stream-1.7b-mt7b.json](benchmarks/audiocpp-stream-1.7b-mt7b.json)
  （2026-12-21 生产配置，含 MT 7B；旧默认 balanced/ctx0）
- [audiocpp-fast-ctx2-2026-12-25.json](benchmarks/audiocpp-fast-ctx2-2026-12-25.json)
  （2026-12-25 默认 fast/ctx2 复测，重建用例）

复测工具是 [scripts/benchmark_pipeline.py](../scripts/benchmark_pipeline.py)：

```bash
cd ~/Audio/simul-interpreter
.venv/bin/python scripts/benchmark_pipeline.py \
  --cases /path/to/cases.json \
  --rounds 3 --warmup 1 \
  --output /tmp/bench-result.json
```

`cases.json` 是一个 JSON 数组，每项包含 `name`、`audio`（16 kHz 单声道 WAV）、
`source`、`target` 和 `speaker`。脚本要求每个 WAV 只有一个语音段。
远程网关启用访问令牌时，可用 `--token` 或 `SIMUL_ACCESS_TOKEN` 传入 Bearer
令牌。

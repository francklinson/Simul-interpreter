# 开源数据评测与模型 A/B

评测日期：2026-12-21（Asia/Shanghai）

本阶段没有内部业务数据，因此使用公开数据集建立可重复的 ASR / MT / TTS 基线，
并完成 Qwen3-ASR 0.6B → 1.7B、Qwen3-TTS 0.6B/1.7B 的 A/B。评测脚本、随机种子和原始
JSON 都在仓库中；数据集本体在 `data/eval/`，不提交 Git。

当前生产选择：

- ASR：**Qwen3-ASR-1.7B**（0.6B 保留为基线/候选）；
- TTS 主路径：**audio.cpp Qwen3-TTS-0.6B**；1.7B 为可选质量档，Python
  Qwen3-TTS-0.6B 作为回退；
- MT：**Hy-MT2-7B Q4_K_M（Ollama）**；Hy-MT2-1.8B 保留为可切换的回退后端。
  上下文/术语能力可用但默认关闭，配置与风险见 [deployment.md](deployment.md)。

## 1. 数据与口径

| 用途 | 数据集 | 版本/分片 | 许可 | 使用方式 |
|---|---|---|---|---|
| ASR | [google/fleurs](https://huggingface.co/datasets/google/fleurs) | validation | CC-BY-4.0 | 每语言 50 句，seed 20261221 |
| MT | [haoranxu/FLORES-200](https://huggingface.co/datasets/haoranxu/FLORES-200) | test | CC-BY-SA-4.0 | 每方向 100 句，seed 20261221 |
| 术语表遵循 | [tencent/IFMTBench](https://huggingface.co/datasets/tencent/IFMTBench) | test_single_constraint 的术语表子集 | CC-BY-4.0 | 术语表 API A/B |
| 备用 MT | [Helsinki-NLP/opus-100](https://huggingface.co/datasets/Helsinki-NLP/opus-100) | test | OPUS 来源，见数据卡 | 已下载，未进入本轮主表 |

英文、法文、中文、日文、粤语 ASR 使用 FLEURS validation；MT 使用 FLORES-200 test。
FLEURS validation 不是 test，样本量也只有 50/语言，因此结果用于**同一机器上的
相对比较和回归门禁**，不能当作官方榜单成绩。

数据通过 HF mirror 获取（HF 直连不稳定）：

```bash
HF_ENDPOINT=https://hf-mirror.com \
  .venv/bin/python scripts/fetch_eval_data.py --skip-opus
```

`data/eval/manifest.json` 记录数据集 revision、许可证和文件校验信息。

## 2. ASR A/B

设置：5 个语言，每语言 50 句，`--mode hint`（把真实语言作为提示传入，不做自动
语种识别），整段音频识别；英文/法文主指标 WER，中文/日文/粤语主指标 CER；宏
平均是各语言主指标的等权平均。延迟是模型整段推理时间，不含 VAD；GPU 采样是
PyTorch 峰值 allocated。

| 语言 | 0.6B | 1.7B | 变化 | 1.7B P50 延迟 |
|---|---:|---:|---:|---:|
| en_us (WER) | 0.0311 | 0.0255 | -0.0056 | 268.7 ms |
| cmn_hans_cn (CER) | 0.0687 | 0.0634 | -0.0053 | 247.3 ms |
| ja_jp (CER) | 0.0796 | 0.0503 | -0.0293 | 359.7 ms |
| fr_fr (WER) | 0.0668 | 0.0413 | -0.0255 | 394.3 ms |
| yue_hant_hk (CER) | 0.0729 | 0.0426 | -0.0303 | 273.7 ms |
| **宏平均主指标** | **0.0638** | **0.0446** | **-0.0192（-30.1% 相对误差）** | — |

0.6B 的延迟 P50 为 194.3 / 185.4 / 252.7 / 288.1 / 201.0 ms（按上表语言顺序）；
1.7B 每语言增加约 62–107 ms。加载峰值 allocated 从 1789.2 MiB 增加到
4480.8 MiB；按 24 GB GPU 的预算仍可接受。

结论：1.7B 在 5 个语言上全部降低相对误差，日/法/粤改善尤其明显；代价是约
0.1 秒 ASR 时间和约 2.7 GB 额外 GPU 占用。它满足本项目的 1–2 秒端到端预算，
因此已切换为生产 ASR。原始结果：
[0.6B](benchmarks/eval-asr-qwen3-asr-0.6b.json)、
[1.7B](benchmarks/eval-asr-qwen3-asr-1.7b.json)。

## 3. MT 基线与 7B A/B

设置：FLORES-200 test，12 个方向，每方向 100 句，seed 20261221；请求
`http://127.0.0.1:8002/translate`，温度和采样策略保持生产配置。指标为
sacreBLEU chrF / BLEU；en/fr 使用 `13a` tokenizer，zh 使用 `zh`，ja 使用
`ja-mecab`。延迟为 HTTP 请求耗时，不包含 VAD、ASR 或 TTS。

| 方向 | chrF | BLEU | P50 |
|---|---:|---:|---:|
| en→zh | 38.61 | 45.04 | 239.5 ms |
| zh→en | 54.97 | 22.63 | 293.5 ms |
| en→ja | 40.33 | 31.99 | 451.1 ms |
| ja→en | 53.03 | 19.81 | 290.1 ms |
| en→fr | 66.74 | 41.59 | 458.3 ms |
| fr→en | 64.11 | 36.64 | 298.9 ms |
| zh→fr | 52.61 | 22.06 | 465.8 ms |
| fr→zh | 32.59 | 36.23 | 262.0 ms |
| zh→ja | 32.75 | 23.53 | 444.0 ms |
| ja→zh | 28.42 | 32.55 | 242.7 ms |
| fr→ja | 35.81 | 27.57 | 480.7 ms |
| ja→fr | 49.97 | 19.27 | 475.7 ms |
| **宏平均 chrF** | **45.83** | — | — |

原始结果：[eval-mt-hy-mt2-1.8b-flores.json](benchmarks/eval-mt-hy-mt2-1.8b-flores.json)。

### 3.1 Hy-MT2-7B Q4_K_M A/B

使用官方 `tencent/Hy-MT2-7B-GGUF` 的 Q4_K_M（Apache-2.0）通过 Ollama 运行，
同一 prompt、同一随机种子、同样 12×100 句 FLORES-200 test。7B 必须使用它自己的
`<|startoftext|>/<|extra_0|>` 模板，不能套用 1.8B 的 `<｜hy_...｜>` 模板；模板错误
会导致严重漏译和控制 token 泄漏。`scripts/install_ollama_mt.sh` 固定了正确模板。

| 方向 | 1.8B chrF | 7B chrF | 变化 | 1.8B P50 | 7B P50 |
|---|---:|---:|---:|---:|---:|
| en→zh | 38.61 | 38.27 | -0.34 | 239.5 ms | 256.9 ms |
| zh→en | 54.97 | 57.22 | +2.25 | 293.5 ms | 286.1 ms |
| en→ja | 40.33 | 41.29 | +0.96 | 451.1 ms | 478.1 ms |
| ja→en | 53.03 | 56.34 | +3.31 | 290.1 ms | 282.0 ms |
| en→fr | 66.74 | 68.71 | +1.97 | 458.3 ms | 399.9 ms |
| fr→en | 64.11 | 66.28 | +2.17 | 298.9 ms | 285.8 ms |
| zh→fr | 52.61 | 54.56 | +1.95 | 465.8 ms | 404.7 ms |
| fr→zh | 32.59 | 32.00 | -0.59 | 262.0 ms | 273.4 ms |
| zh→ja | 32.75 | 34.85 | +2.10 | 444.0 ms | 478.9 ms |
| ja→zh | 28.42 | 30.81 | +2.39 | 242.7 ms | 264.5 ms |
| fr→ja | 35.81 | 37.09 | +1.28 | 480.7 ms | 494.2 ms |
| ja→fr | 49.97 | 52.49 | +2.52 | 475.7 ms | 420.0 ms |
| **宏平均 chrF** | **45.83** | **47.49** | **+1.66** | — | — |

补充统计：

- 12 个方向中 10 个 chrF 提升；en→zh 和 fr→zh 小幅下降。
- 1,200 句的句级配对 chrF 平均提升 +1.72，配对 bootstrap 95% CI
  [1.24, 2.21]；句级胜/负/平 690 / 473 / 37。
- 宏平均 BLEU（各方向算术平均）29.91 → 32.37。
- 两个配置 errors 都是 0。
- 7B 的 12 个方向 P50 在 256.9–494.2 ms，1.8B 为 239.5–480.7 ms；端到端首音
  的实测代价见 [performance.md](performance.md)（P50 842.5 → 865.2 ms）。

结论：7B Q4 在本轮开源 MT 集上显著优于 1.8B，延迟仍满足 1–2 秒预算；生产 MT
切换到 Hy-MT2-7B Q4（Ollama），1.8B 可通过 `SIMUL_MT_BACKEND=transformers`
切回。原始结果：[eval-mt-hy-mt2-7b-q4-flores.json](benchmarks/eval-mt-hy-mt2-7b-q4-flores.json)。

### 3.2 COMET 语义指标

补充用参考译文驱动的 **COMET**（`Unbabel/wmt22-comet-da`）对同一批 1,200 句
逐句配对评分。每个方向 100 句，两个模型使用相同的 source/reference 和 seed。

| 指标 | 1.8B | 7B Q4 | 变化 |
|---|---:|---:|---:|
| 方向宏平均 COMET | 0.8751 | 0.8849 | +0.0097 |
| 逐句配对均值 | — | — | +0.0097 |
| 配对 bootstrap 95% CI | — | — | [0.0079, 0.0115] |
| 逐句胜/负/平 | — | — | 752 / 418 / 30 |

12 个方向全部提升（最小 +0.0037，最大 +0.0183），包括 chrF 略降的 en→zh
（+0.0062）和 fr→zh（+0.0100）。这与 chrF 的部分方向差异互补，说明 7B 的
语义质量整体更好，而不是单纯换词。结果：
[eval-comet-hy-mt2-1.8b-vs-7b-q4-flores.json](benchmarks/eval-comet-hy-mt2-1.8b-vs-7b-q4-flores.json)。

COMET 环境与 chrF/BLEU 的 `.venv` 依赖有冲突，因此用独立环境：

```bash
./scripts/install_comet_env.sh
.venv-comet/bin/python scripts/eval_comet.py \
  --baseline docs/benchmarks/eval-mt-hy-mt2-1.8b-flores.json \
  --candidate docs/benchmarks/eval-mt-hy-mt2-7b-q4-flores.json \
  --model Unbabel/wmt22-comet-da \
  --name hy-mt2-1.8b-vs-7b-q4-flores
```

术语表接口已通过下面的 IFMTBench 验证；跨句背景提示仍默认关闭，因为 FLORES
是独立句子，不能证明真实会话中上下文一定获益。后续需要用对话/会议语料做
context A/B 后再开启。

### 3.3 术语表遵循（IFMTBench）

数据：[tencent/IFMTBench](https://huggingface.co/datasets/tencent/IFMTBench)
`test_single_constraint.jsonl` 的术语表子集（CC-BY-4.0）。过滤到当前模型支持的
语言、去掉同语言和无法解析 term_dict 的条目后，共 **938 条、4,985 个术语**；
其中 en→zh 729 条、zh→en 179 条，其余为少量其他方向。

方法：

- 对每条使用 `origin_text` 和 `term_dict`；同一段文本分别以**不带术语表**和
  **带术语表**调用生产 MT 7B；
- 注入时每个源术语使用 term_dict 的第一个目标译法；判定时如果输出包含该术语
  任意一个可接受目标（NFKC、去标点和空白后子串匹配）即算命中；
- 不使用 IFMTBench 的完整 `input` 指令，也不使用 LLM Judge；这个实验专门隔离
  “术语表注入”这一条能力，不代表 IFMTBench 全量得分；
- 约 86.6% 的源术语实际出现在 `origin_text` 中；没有出现在原文的术语仍计入
  分母，因此绝对命中率偏保守。

| 指标 | 不带术语表 | 带术语表 |
|---|---:|---:|
| 术语命中 | 1,035 / 4,985 | 3,802 / 4,985 |
| 术语遵循率 | 20.76% | 76.27% |
| 全部术语都命中的句子 | 145 / 938 | 616 / 938 |
| 全术语句子率 | 15.46% | 65.67% |
| MT 请求 P50 | 235.2 ms | 272.0 ms |
| MT 请求 P90 | 3,180.5 ms | 5,128.3 ms |

术语表接口显著提高了术语遵循；P50 延迟代价约 37 ms。P90 变大主要因为 IFMTBench
包含少数长文本和多达 30 个术语的条目，不能直接当成 5.5 秒语音分段的生产延迟；
生产启用术语表时应控制术语数量和单段长度，并复测。

结论：术语表能力已验证，但保持**显式配置、默认关闭**：没有默认领域术语表，
且长提示会带来不可忽略的延迟。原始结果：
[eval-glossary-hy-mt2-7b-q4-ifmtbench-terminology.json](benchmarks/eval-glossary-hy-mt2-7b-q4-ifmtbench-terminology.json)。

## 4. TTS A/B

设置：每语言 100 句，seed 20261221；输入来自 FLORES-200 英文/中文/日文/法文
句子，过滤 20–220 字符且不含数字；通过 audio.cpp 流式 `/v1/audio/speech`
生成 24 kHz PCM；记录首个音频块 TTFT；随后用**生产 ASR Qwen3-ASR-1.7B** 回听，
比较输入与回听文本的可懂度（英文/法文 WER，中文/日文 CER）。回听只作为自动化
代理指标，不等于人工 MOS。

早期 20 句、50 句的结果会随语言和样本翻转；50 句、ASR 0.6B 时宏平均曾显示
1.7B 更优（0.0484 → 0.0386）。扩大到 100 句后，无论回听用 ASR 0.6B
（0.0440 vs 0.0556）还是生产 ASR 1.7B（下表），0.6B 的宏平均都更低。这里以
100 句/语言 + 生产 ASR 1.7B 为主表，早先 50 句结果仅作历史记录。

| 语言 | 0.6B TTS round-trip | 1.7B TTS round-trip | 0.6B TTFT | 1.7B TTFT |
|---|---:|---:|---:|---:|
| en (WER) | 0.0185 | 0.0224 | 18.2 ms | 21.2 ms |
| zh (CER) | 0.0190 | 0.0200 | 18.3 ms | 21.3 ms |
| ja (CER) | 0.0522 | 0.0438 | 18.3 ms | 21.7 ms |
| fr (WER) | 0.0224 | 0.0593 | 18.4 ms | 21.9 ms |
| **宏平均** | **0.0280** | **0.0364** | — | — |

1.7B 在 ja 上更低，0.6B 在 en/zh/fr 上更低，宏平均 0.6B 更低。TTFT 是预热后
首个音频块耗时；0.6B 完整合成 RTF 约 0.17，1.7B 约 0.20，二者都远快于实时
的 1.0。0.6B 首音低约 3 ms，整段合成也更快。

400 个句级配对中，1.7B−0.6B 的均值差为 **+0.0089**（误差更高），bootstrap
95% CI **[-0.0019, 0.0249]**；1.7B 更低 63 句、0.6B 更低 77 句、260 句相同
（多句回听完全相同）。差异在句级并不显著，但 0.6B 的语料级宏平均更低、首音更快、
显存更少。因此**最终默认取 0.6B**，1.7B 保留为
`config/audiocpp-server.1.7b.json` 可选质量档（ja 上回听误差更低）。

结果：
[0.6B + ASR1.7B 100 句](benchmarks/eval-tts-qwen3-tts-0.6b-100-asr17b.json)、
[1.7B + ASR1.7B 100 句](benchmarks/eval-tts-qwen3-tts-1.7b-100-asr17b.json)、
[0.6B + ASR0.6B 100 句](benchmarks/eval-tts-qwen3-tts-0.6b-100.json)、
[1.7B + ASR0.6B 100 句](benchmarks/eval-tts-qwen3-tts-1.7b-100.json)。
历史 50 句：[0.6B](benchmarks/eval-tts-qwen3-tts-0.6b-50.json)、
[1.7B](benchmarks/eval-tts-qwen3-tts-1.7b-50.json)。

## 5. 端到端复测

使用 [performance.md](performance.md) 的 5 个用例和相同 WebSocket 发送节奏，
只更换 ASR/TTS 模型。1.7B 质量档的首音中位数 842.5 ms、P90 937.7 ms（0.6B
为 829.8 / 929.0 ms）；详细分用例、组件和显存见
[performance.md](performance.md) 的“质量档复测”一节。原始结果：
[audiocpp-stream-1.7b.json](benchmarks/audiocpp-stream-1.7b.json)。

再加入 MT 7B 后，TTS 1.7B 质量档的首音中位数 865.2 ms、P90 923.8 ms；MT 中位数
从 137.7 ms 增到 150.8 ms，但 P90 和显存仍在预算内。最终默认 TTS 0.6B 的首音更低
（18.2 ms 对 21.2–21.9 ms），三个服务显存合计降到 13,642 MiB。原始结果：
[audiocpp-stream-1.7b-mt7b.json](benchmarks/audiocpp-stream-1.7b-mt7b.json)。

远程服务器会增加网络 RTT；当前未接入真实外部网络，因此远程端到端延迟需在部署
后按 [deployment.md](deployment.md) 再测一次，预算按用户选择的 1–2 秒执行。

## 6. 局限

- FLEURS validation 只有 50 句/语言；方言/口音和噪声子集尚未系统覆盖；
- ASR 评测用真实语言提示，不是自动语种识别；生产会有自动识别误差；
- FLORES-200 是独立句子，无法评估跨句上下文；已补 COMET，但仍没有内部领域数据
  和人工评测；
- TTS 已做 100 句/语言，但仍用 ASR 回听代替人工听感；0.6B 的语料级宏平均更低，
  但 400 句配对 CI 跨 0，1.7B 在 ja 上更好，最终选择仍需人工 MOS 复核；
- 部分评测与生产服务共享 GPU，延迟数字是共享环境下的近似值；模型精度不受影响；
- 远程网络、并发多用户和真实 24 GB 服务器上的性能尚未实测；
- MT 7B 用 Q4_K_M，chrF 在目标为中文的两个方向略有回退；COMET 12 方向均提升，
  但仍没有人工评测。
- IFMTBench 只评测术语表子集，并且使用原文 + term_dict 而不是完整 `input`；没有
  覆盖风格、上下文背景、布局和 LLM Judge，因此不能等同于 IFMTBench 全量成绩。

## 7. 复现

```bash
cd ~/Audio/simul-interpreter
./scripts/install_eval_env.sh

# 仅在需要重新下载数据时执行；数据目录不提交 Git
HF_ENDPOINT=https://hf-mirror.com \
  .venv/bin/python scripts/fetch_eval_data.py --skip-opus

# ASR 基线 / 1.7B
.venv/bin/python scripts/eval_asr.py \
  --model models/Qwen3-ASR-0.6B --name qwen3-asr-0.6b \
  --limit 50 --seed 20261221
.venv/bin/python scripts/eval_asr.py \
  --model models/Qwen3-ASR-1.7B --name qwen3-asr-1.7b \
  --limit 50 --seed 20261221

# MT
# 1.8B 基线：需要临时启动一个 transformers 后端；下面以 8004 为例
SIMUL_MT_BACKEND=transformers SIMUL_MT_PORT=8004 \
  .venv-mt/bin/python -m app.mt_server &
.venv/bin/python scripts/eval_mt.py --url http://127.0.0.1:8004 \
  --name hy-mt2-1.8b-flores --limit 100 --seed 20261221

# 7B：导入官方 GGUF，并临时启动一个 8003 的 wrapper
.venv/bin/python scripts/download_models.py mt_quality
./scripts/install_ollama_mt.sh
SIMUL_MT_BACKEND=ollama SIMUL_MT_PORT=8003 \
  .venv-mt/bin/python -m app.mt_server &
.venv/bin/python scripts/eval_mt.py \
  --url http://127.0.0.1:8003 \
  --name hy-mt2-7b-q4-flores --limit 100 --seed 20261221

# 术语表遵循（IFMTBench，生产 7B 服务在 8002）
.venv/bin/python scripts/fetch_ifmtbench.py
.venv/bin/python scripts/eval_glossary.py \
  --name hy-mt2-7b-q4-ifmtbench-terminology --limit 0

# TTS：默认 0.6B（生产服务 8093）；测 1.7B 时先替换配置并重启 audio.cpp
.venv/bin/python scripts/eval_tts.py \
  --name qwen3-tts-0.6b-100-asr17b \
  --tts-url http://127.0.0.1:8093 \
  --tts-model qwen3-tts-stream \
  --asr-model models/Qwen3-ASR-1.7B \
  --languages en zh ja fr --limit 100 --seed 20261221
```

评测脚本默认从 `data/eval/` 读取数据并写入 `docs/benchmarks/`。`eval_asr.py`
在没有指定语言时使用同一组 5 个语言；`eval_mt.py` 默认跑全部 12 个方向。

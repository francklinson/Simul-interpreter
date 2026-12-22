# SeamlessStreaming 复现与测试记录（2026-12-22）

## 结论

- **官方 SeamlessStreaming 2.5B 已在本机 RTX 3090 上复现**：单句流式推理、实时
  Socket.IO 服务、以及集成到 `8765` 网页的端到端模式均已跑通。
- **英文目标可用，但中文↔英文质量低于现有级联**；短句也会出现重复。
- **日语目标当前不可用**：中文→日语稳定出现 `<unk>`、重复日语词和混合语言。
  同句改用级联后得到正确的「お会いできて嬉しいです。」。
- 因此端到端模式目前定位为**多语言覆盖的实验模式**，中英/中日生产质量仍应使用
  级联模式。完整复现环境位于独立工作区
  `~/Audio/e2e-repro/seamless_streaming`，不在本仓库版本控制中。

## 版本与环境

| 项目 | 值 |
|---|---|
| 模型 | `facebook/seamless-streaming` |
| 代码 | `facebookresearch/seamless_communication`，commit `bbef466fb2071367c67b9b4e0e48d51952b464f5` |
| 权重来源 | ModelScope `facebook/seamless-streaming`，约 8GB；权重文件 rev 包含 `45e8cae867936acc941a1dba949a1f631445cfa3`、`f8878bfac736242986ced4891998915b2f3b77f8` |
| 许可 | CC-BY-NC-4.0，仅内部研究 |
| 运行环境 | Python 3.9.25 `.venv`，torch/torchaudio 2.2.2+cu118，fairseq2/fairseq2n 0.2.1，simuleval 1.1.4 |
| 官方实时服务 | Space 后端 + React 前端，独立 Socket.IO 服务，本机 `127.0.0.1:8000` |
| 集成页面 | 主网关 `8765`，页面「翻译模式」切换到端到端 |
| 主机 | RTX 3090 24GB，46GB RAM |

环境复现的坑：

- 本机 Python 3.9 为精简安装，缺少 `distutils`/`ensurepip`；使用
  `python3.9-distutils`/`python3.9-venv` 的 .deb 提取文件补齐；安装时使用
  `PYTHONPATH=/tmp/py39debs/usr/lib/python3.9` 和
  `SETUPTOOLS_USE_DISTUTILS=stdlib`。
- 权重卡中的 HF URL 改为本地路径；SeamlessM4T v2 的文字 decoder frontend 仍会
  引用 `seamlessM4T_v2_large` 卡，也需要本地 char tokenizer。
- 官方 Space 的 `SileroVADAgent` 原本用 `torch.hub` 从 GitHub 加载 VAD；复现时
  改为已安装的 pip `silero-vad` 包，避免运行时联网。
- 为确保单句冒烟跑通，官方 `streaming_evaluate` 临时关闭了 Whisper large/COMET
  quality scorer；质量结论来自 ASR 回听和人工对照，未做完整 BLEU/COMET 评测。

## 官方流式复现

单句流式回放，`prediction_offset` 为源音频开始到第一块目标音频的偏移，不是级联
的“说完到首音”口径：

| 方向 | 源时长 | 首音 offset | 目标时长 | 峰值显存* | 结果 |
|---|---:|---:|---:|---:|---|
| 中文→英文 (`zh_test`) | 3.84s | 2.24s | 3.20s | 6.35GB | ASR: “The weather is nice today. Let's go for a walk in the park.” |
| 中文→日文 (`zh_test`) | 3.84s | 2.24s | 5.14s | 6.37GB | 有明显错词；后续短句出现 `<unk>`/重复 |
| 粤语→英文 (`yue_test`) | 8.21s | 3.52s | 6.38s | 6.32GB | 译文与粤语源句一致 |
| 英文→中文（FLEURS 真人） | 6.54s | 2.24s | 7.10s | 6.36GB | 可懂普通话翻译 |
| 英文→日文（FLEURS 真人） | 6.54s | 4.16s | 6.10s | 6.32GB | 可懂日文 |
| 粤语→普通话 (`yue_test`) | 8.21s | 2.24s | 10.26s | 6.45GB | 可懂，但保留部分粤语词/语序 |

\* 峰值是整卡占用（含桌面；当时级联服务已停止），不是纯模型增量。

## 8765 网页集成

链路：

```text
浏览器 16kHz PCM
  → 网关 8765 /ws/stream (mode=e2e)
    → Socket.IO
      → 本机 8000 SeamlessStreaming 实时服务
```

实现要点：

- 网关适配器在 `app/e2e_session.py`；`app/main.py` 增加 `mode=e2e` 分支。
- 浏览器 32ms 帧在网关聚合到 200ms 再送入模型；32ms 原始帧会导致模型重复译文。
- 停止时补 2s 静音让 VAD 收尾，再发送 `done`。
- 端到端模式目标语言 36 种，源语言自动识别；隐藏级联的源语言、合成音色、TTS 开关。
- 沿用级联页面的麦克风/耳机选择、登录鉴权、流式播放和顶部标签。
- 端到端模式开启浏览器 `noiseSuppression`，与官方 Space 一致；级联不变。
- 头部标签会显示当前端到端目标语言；选日语时设置区有质量警告。

已验证：

- 无头 Chrome 下模式切换、36 个目标、目标语言持久化、源文/音色控件隐藏、
  `ready` / `translation` / 16kHz `pcm` / `tts_end` / `done` 全链路正常。
- 级联模式回归通过，双语字幕、TTS 和原页面功能正常。
- 两个服务同时运行时总 GPU 占用约 21GB（20.7–21.5GB 波动）。

## 质量与失败现象

用同一句中文 TTS「很高兴认识你」在 `8765` 集成页面对照：

| 目标 | 结果 |
|---|---|
| 英语 `eng` | `Nice to meet you . Nice to meet you.`（短句重复） |
| 德语 `deu` | 正常德语：`Ich bin sehr, sehr froh und freue mich, dich kennenzulernen.` |
| 日语 `jpn` | `<unk> 幸せに知り合い<unk>おやえー<unk>おやえー...`，不可用 |
| 英语 + 10dB 噪声 | 仍输出英语 |
| 纯静音/噪声 | 无输出 |
| 级联 中文→日语 | `お会いできて嬉しいです。`，正确 |

2026-12-22 21:39 的集成页面会话日志为 `mode=e2e target=jpn`，说明用户确实
选择了日语目标。该会话的输出正是上表的日语目标形态。

另外尝试过在流式文本解码中屏蔽 `<unk>`：输出退化为只剩 `!`，因此已回滚，没有
作为默认配置。当前结论是：**不是简单 token 过滤、噪声或页面接入问题；当前权重
的日语目标本身质量不可用。**

## 已知限制

- 中文方言只有粤语能作为明确的端到端源语；其他中文方言不保证。
- 端到端模式只有译文，没有双语源文字幕；没有级联的源语言/音色选择。
- 端到端质量受目标语言影响很大；日语目标当前不可用，其他 35 个目标也未逐语言
  做完整质量评测。
- 没有跑完整 FLEURS BLEU/COMET/ASR-BLEU；结论仅覆盖本记录的冒烟和对照样例。
- 端到端服务为独立 Python 3.9/fairseq2 进程，和级联同时运行接近 24GB 显存上限。
- 独立 8000 官方页面无访问令牌，仅本地研究使用；不要直接暴露公网。
- 模型权重 CC-BY-NC-4.0，仅内部研究使用。

## 复核

```bash
cd ~/Audio/simul-interpreter

# 页面与服务
systemctl --user status simul-interpreter.service simul-interpreter-seamless.service
curl http://127.0.0.1:8765/api/config
curl http://127.0.0.1:8000/

# 官方 CLI 单句回放（工作区）
cd ~/Audio/e2e-repro/seamless_streaming
export PYTHONPATH=/tmp/py39debs/usr/lib/python3.9
export SETUPTOOLS_USE_DISTUTILS=stdlib
.venv/bin/streaming_evaluate --task s2st \
  --data-file data/smoke.tsv --audio-root-dir data --tgt-lang eng \
  --output output/smoke --no-strip-silence --no-scoring --device cuda:0
```

工作区 README 还记录了完整的官方 CLI 复现、权重和 Space 服务配置：
`~/Audio/e2e-repro/seamless_streaming/README.md`。

相关主仓库提交：

- `b378d48`：集成 SeamlessStreaming 模式到网关和页面
- `5e8e676`：端到端模式启用浏览器降噪
- `9164fb2`：顶部显示端到端目标语言
- `9754100`：记录日语目标不可用

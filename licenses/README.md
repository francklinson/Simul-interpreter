# 第三方许可归档（licenses/）

本目录归档本项目运行/复现涉及的模型、代码与二进制的**上游许可文本或模型卡**（2026-12-25 收集），
供离线/内网环境随仓库查阅。**不是法律意见**；对外分发、商用、二次分发权重前，请按各上游
官方原文与模型卡复核，并自行取得必要授权。

## 内容

| 文件 | 上游 | 说明 |
|---|---|---|
| `Apache-2.0.txt` | Apache License 2.0 标准文本 | 取自 CosyVoice 仓库 LICENSE；适用 Qwen3、Hy-MT2、audio.cpp、CosyVoice、Simul 权重等 |
| `Qwen3-*.README.md` | Qwen ModelScope 仓库 | 许可证据：README frontmatter `license: apache-2.0`（模型仓库未附独立 LICENSE 文件） |
| `Hy-MT2-*.LICENSE.txt` | Hy-MT2 ModelScope 仓库 | LICENSE.txt（Apache-2.0） |
| `CosyVoice3.README.md`、`CosyVoice.LICENSE`、`CosyVoice.README.md` | FunAudioLLM/CosyVoice3、CosyVoice | 代码 Apache-2.0；权重仓库仅 README、无独立 LICENSE 文件，按上游模型卡复核 |
| `Confucius4-R2T2.README.md`、`Confucius4-R2T2.MODEL_LICENSE.MISSING.md` | netease-youdao/Confucius4-R2T2 | 权重为 NetEase Model Use License；**官方原文不在 ModelScope**，需按 MISSING 说明补齐 |
| `SeamlessStreaming.*` | facebook/seamless-streaming、facebookresearch/seamless_communication | 权重/代码 CC-BY-NC-4.0；另含 Seamless Licensing Agreement、MIT 部分 |
| `SimulS2ST-Omni.*` | HA-SA-ki/SimulS2ST-Omni (HF)、hasaki321/SimulS2ST-Omni (GitHub) | 权重 Apache-2.0；代码 MIT；含权重 MANIFEST.sha256 |
| `audio.cpp.LICENSE` | 0xShug0/audio.cpp（GitCode 镜像 checkout `11937ed`） | Apache-2.0，Copyright 2026 ShugoAI LLC |

## 来源与版本

- 模型 revision、关键文件 sha256 与许可对应关系统一记录在
  [`config/model_revisions.json`](../config/model_revisions.json)。
- 更完整的路径/体积/哈希清单见 [`docs/model-manifest.md`](../docs/model-manifest.md)；
  权重来源与“仅 ModelScope 网络”可行方案见 [`docs/model-sources.md`](../docs/model-sources.md)。
- 上游许可链接：
  - Qwen3-ASR/TTS：ModelScope `Qwen/*` README；`apache-2.0`
  - Hy-MT2：ModelScope `Tencent-Hunyuan/*` `LICENSE.txt`；`apache-2.0`
  - CosyVoice3：`https://www.modelscope.cn/models/FunAudioLLM/Fun-CosyVoice3-0.5B-2512`；
    代码 `https://github.com/FunAudioLLM/CosyVoice`
  - Confucius4-R2T2：`https://github.com/netease-youdao/Confucius4-R2T2`（MODEL_LICENSE）
  - SeamlessStreaming：`https://www.modelscope.cn/models/facebook/seamless-streaming`；
    代码 `https://github.com/facebookresearch/seamless_communication`
  - SimulS2ST-Omni：`https://huggingface.co/HA-SA-ki/SimulS2ST-Omni`（权重）；
    代码 `https://github.com/hasaki321/SimulS2ST-Omni`
- 项目自身代码目前**未附项目级 LICENSE 文件**（待项目负责人选择并补充）；本目录仅归档第三方组件，
  不等于项目整体许可声明。

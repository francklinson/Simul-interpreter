# 第三方许可与模型版本归档

本文件是第三方组件（模型权重、外部代码、二进制）的**许可与版本索引**；许可文本/模型卡归档在
[`licenses/`](licenses/)，固定 revision 与关键文件 SHA-256 在
[`config/model_revisions.json`](config/model_revisions.json)。**不是法律意见**；对外分发/商用前请
按上游官方原文复核。

> 项目自身代码目前**未附项目级 LICENSE 文件**（待项目负责人选择并补充）；以下仅覆盖第三方组件。

## 模型权重

| 组件 | 固定 revision（ModelScope master） | 许可 | 归档/证据 | 关键限制 |
|---|---|---|---|---|
| Qwen3-ASR-0.6B | `4ce9cc728b473a5aedbe7b6e1ea45646316824dc` | Apache-2.0 | `licenses/Qwen3-ASR-0.6B.README.md`、`Apache-2.0.txt` | README frontmatter 声明；仓库无独立 LICENSE 文件 |
| Qwen3-ASR-1.7B | `a04930dbe5419bfee073f7cade734f572689a3a8` | Apache-2.0 | `licenses/Qwen3-ASR-1.7B.README.md` | 同上 |
| Qwen3-TTS-12Hz-0.6B-CustomVoice | `70b274883e68023af521a9199603192d58ccdd3f` | Apache-2.0 | `licenses/Qwen3-TTS-12Hz-0.6B-CustomVoice.README.md` | 同上 |
| Qwen3-TTS-12Hz-1.7B-CustomVoice | `54dfa57e196341bfa4994c97ad1f0f874964eeab` | Apache-2.0 | `licenses/Qwen3-TTS-12Hz-1.7B-CustomVoice.README.md` | 同上 |
| Hy-MT2-1.8B | `9ea253f0afa4a559e75c9a4da53a7850a77c8091` | Apache-2.0 | `licenses/Hy-MT2-1.8B.LICENSE.txt` | — |
| Hy-MT2-7B-GGUF (Q4_K_M) | `7019bb81473c14dee243f4a762fd32ad4319dfe7` | Apache-2.0 | `licenses/Hy-MT2-7B-GGUF.LICENSE.txt` | — |
| Fun-CosyVoice3-0.5B-2512 | `9f9c56f2514700ef79d64fd0afb693e0d672373b` | Apache-2.0（按上游代码/模型卡） | `licenses/CosyVoice3.README.md`、`CosyVoice.LICENSE` | 权重仓库仅 README、无独立 LICENSE 文件；需按模型卡复核 |
| Confucius4-R2T2 | `56211a5a59bdaa8cf8bfbe3e16cf3c9f95131cae` | **NetEase Model Use License Agreement**（权重）；代码 Apache-2.0 | `licenses/Confucius4-R2T2.README.md`；**官方原文待补**，见 `Confucius4-R2T2.MODEL_LICENSE.MISSING.md` | 非 Apache；商用/分发前必须取得并复核官方许可原文 |
| SeamlessStreaming | `45e8cae867936acc941a1dba949a1f631445cfa3` | **CC-BY-NC-4.0**（代码/权重）；部分 MIT / Seamless Licensing Agreement | `licenses/SeamlessStreaming.*` | **非商用**；对外使用前评估 |
| SimulS2ST-Omni 权重 | 不在 ModelScope；HF `HA-SA-ki/SimulS2ST-Omni` | Apache-2.0 | `licenses/SimulS2ST-Omni.weights.LICENSE`、`README.md`、`MANIFEST.sha256` | 只能离线/内部镜像；见 `docs/model-sources.md` |

## 外部代码 / 二进制

| 组件 | 来源与固定 commit | 许可 | 归档 |
|---|---|---|---|
| audio.cpp | `https://gitcode.com/gh_mirrors/au/audio.cpp.git`（上游 `https://github.com/0xShug0/audio.cpp`）@ `11937ed2273f39de948d4b2b4ab5a1d63a1eb5ab` | Apache-2.0 | `licenses/audio.cpp.LICENSE` |
| CosyVoice | `https://github.com/FunAudioLLM/CosyVoice.git` @ `06becc8476ae40d1cb9afe8143e7311e650a301c`；补丁 `patches/cosyvoice/local.patch` | Apache-2.0 | `licenses/CosyVoice.LICENSE`、`CosyVoice.README.md` |
| seamless_communication | `https://github.com/facebookresearch/seamless_communication` @ `bbef466fb2071367c67b9b4e0e48d51952b464f5` | CC-BY-NC-4.0 (+ MIT / Seamless Licensing Agreement) | `licenses/SeamlessStreaming.*` |
| SimulS2ST-Omni 代码 | `https://github.com/hasaki321/SimulS2ST-Omni.git` @ `6b591719533b9e900ff27bf75cea2f219a963412` | MIT | `licenses/SimulS2ST-Omni.repo.LICENSE`、`README.md` |
| Caddy（可选远程） | 上游 v2.11.9 | Apache-2.0 | 未归档文本；见上游 |

## 归档说明

- 归档日期：2026-12-25；来源以当时上游仓库/模型卡为准，未逐条做法律审查。
- 模型 revision 与关键文件 SHA-256 由 ModelScope API 的 `revision`/文件哈希核对，本地权重
  与固定 revision 的 key files 全部匹配（见 `config/model_revisions.json` 的 `local_matches_revision`）。
- `Confucius4-R2T2` 官方 `MODEL_LICENSE` 不在 ModelScope 仓库中，且本次网络访问 GitHub raw 失败；
  已在 `licenses/Confucius4-R2T2.MODEL_LICENSE.MISSING.md` 记录待补步骤，**未用第三方镜像代替**。
- 分发注意事项：Seamless 非商用；Confucius 为 NetEase 自订许可；CosyVoice 权重仓库无独立 LICENSE；
  Qwen 模型仓库仅 README 声明 Apache-2.0；权重本身不随本仓库分发。

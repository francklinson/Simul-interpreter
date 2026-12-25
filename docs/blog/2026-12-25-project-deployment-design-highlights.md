# 本地同声传译项目：部署方式、系统设计与工程亮点

> 博文写作底稿 · 2026-12-25（含多卡门户 P1）· 代码：五模式版 `c7ba536` + 多卡 P1 提交；
> 当前部署：多卡门户 P1（`simul-interpreter-portal.service`，单卡 3090 验证）
>
> **使用说明**：本文不是一篇可以直接发布的成稿，而是给博文写作准备的"素材库 + 骨架"。
> 第 0 节是一页速览；第 1–9 节是技术事实与实测数据；第 10 节给出选题、结构、Demo
> 脚本和表述红线；第 11–12 节是边界与原始资料。文中的数字都能在仓库文档/JSON 中
> 找到出处；写作时可按目标读者裁剪。

---

## 0. 一页速览

**一句话**：在单张 RTX 3090 24GB 上，完全本地运行一套支持**五种模式**的实时同声传译
系统——从标准级联、端到端模型，到"首音早于说完"的流式级联与方言/音色克隆——并配有
离线部署、访问令牌、FIFO 排队、观测与验收；进一步用**多卡弹性门户 P1**把同一套能力
扩展到 8×4090 / 仅 3 张卡可用的动态 GPU 池，支持 LRU 压力驱逐与空闲 TTL 卸载。

**关键数字（当前版本）**

| 指标 | 数值 |
|---|---:|
| 标准级联首音（VAD fast + MT context=2） | P50 **729 ms**，P90 **742 ms**（5 用例，15 轮） |
| 同源真人用例首音 | 923.8 ms → **742.6 ms**（-19.6%） |
| 流式级联首音（7.44 s 中文→英文） | **3.47–3.49 s**，早于说完约 **3.95 s** |
| 流式级联短句（4.14 s 英→中） | 首音 4.074 s，仅早于说完 0.066 s |
| CosyVoice 首块 / 完整合成 | 约 **1.26–1.61 s** / 1.4–2.5 s |
| 显存占用（单卡 24GB） | stream 约 13GB；CosyVoice 约 14.5GB；Simul 约 15GB；级联+Seamless 约 19–20GB |
| 模型/权重体积 | 仓库内模型 21GB；研究权重 18GB；外部 Seamless 15GB / Simul 19GB |
| 模式切换 | 传统 profile 约 **6–20 s**（切栈并重载）；多卡门户同页、不重载，冷启动 6–18s |
| 多卡门户 P1（单卡实测） | 冷启动 stream **6.1s** / cascade 17.1s / Cosy 17.8s / Simul 14.7s；TTL/压力驱逐/动态删卡/队列/预览通过 |
| 多卡容量（P1 粗粒度） | 一卡一 bundle：8 卡可同时热 4 套；**3 卡最多 3 套热**，第 4 套等待/驱逐；真实多卡待验 |
| 管理与多用户（P1 增补） | 管理面板/状态 API、事件/统计/TTL、手动预加载/卸载；可选每用户 token + 会话数配额 + 公平排队 |
| 模式说明/后端图示 | 页面模式下拉下方摘要 + 「模式说明」抽屉：五模式流程图/后端/首音/语言/代价，当前模式高亮 |
| P2 共享推理层（opt-in） | `SIMUL_SHARED_INFRA=1`：Ollama/MT/TTS 抽成 7.5GB 共享 infra，同卡共置；单卡 stream+cosy 同时 active（21.1GB）；3 卡预算可装 4 套（模拟测试） |
| 自动化检查 | **131 tests**；ruff + mypy + 前端冒烟 + 队列/门户 UI 冒烟；GitHub Actions 已通过（run 51799511297） |

**方案全景**：部署、认证、多用户、模型选型、监控与优化等每条线上的备选方案、当前选择
与不选原因，统一见 **§5 方案全景**；每条方案都列出 **特点 / 优点 / 缺点**，§5.8 是
一页速查卡；博文写作时可直接从 §5 取"为什么选 A 不选 B"的素材。

**三个真正的卖点**

1. **不是"把模型串起来"，而是把延迟拆开做工程**：TTS 流式化、VAD/MT 调参、流式
   ASR 稳定前缀、浏览器 WebAudio 输出，每一步都有数据闭环。
2. **五种模式 + 一套产品壳**：同一页面、同一鉴权、同一会话协议；24GB 单卡通过
   profile 切换共存，8 卡/3 卡通过多卡门户 P1 同页按需共存。
3. **可运维的本地服务**：Caddy + 应用令牌、登录限流、Origin 校验、FIFO 排队、
   健康探针、Prometheus、验收脚本、CI、模型清单与许可记录。

**可用的标题方向**

- 《一张 24GB 显卡上的本地同传：五种模式、多套运行时与 0.73 秒首音》
- 《从 0.87 秒到"首音早于说完"：本地同声传译的延迟工程（续）》
- 《不上云的同传服务：部署、安全、排队与踩坑复盘》
- 《为什么我没有把所有模型塞进一个进程：本地同传的工程取舍》
- 《8 张 4090 只给 3 张：本地同传的 GPU 池、压力驱逐与闲时卸载》

---

## 1. 项目起源与目标

### 1.1 要解决的问题

- **不能出网**：会议/访谈内容敏感，音频、字幕、译文都不能离开本机。
- **要能听、能看、能选设备**：浏览器显示双语字幕，译文用本机 TTS 合成，并播放到
  用户选择的耳机（`setSinkId`），而不是强迫使用系统默认输出。
- **要低延迟**：说话人说完后尽快听到译文；进一步尝试在说话过程中就出声。
- **要一台机器跑起来**：单张 RTX 3090 24GB，不依赖云端 API。
- **要多模式可切换**：不同场景对语言、音色、延迟、模型能力要求不同，不能只做一种。

### 1.2 非目标 / 边界

- 不是严格意义的逐字同传：标准级联是**句级准实时**；流式级联是实验性稳定前缀增量；
  两者都依赖 VAD/提交策略，不是"每个字实时翻译"。
- 不是多人同时说话的真并发：传统路径是**单活跃会话 + FIFO 排队轮流**（见 §6.6）；
  多卡门户 P1 仍是**每 bundle 单活跃**，不同模式可各有一个活跃会话（受 GPU 数限制），
  不是同一模式多人同时说话。
- 不是公网多租户 SaaS：默认共享 token；多卡门户 P1 可选 `SIMUL_USER_TOKENS` 提供命名用户与
  **会话数**配额/公平排队，但没有完整账号体系、角色权限、审计持久化、按时长/GPU 分钟的配额；
  默认只绑定回环地址。
- 不是"所有模型都常驻"：24GB 放不下全部五种模式；传统路径靠 profile 切换，多卡门户 P1
  按 GPU 数加载 bundle（3 卡最多 3 套热），空闲 TTL/压力驱逐释放。

### 1.3 大致演进时间线

| 时间 | 进展 |
|---|---|
| 2026-12-17/18 | 初始级联 + 浏览器 WebAudio + audio.cpp 流式 TTS；首音从 2.6s 降到 0.8s（见旧博文） |
| 2026-12-21 | 开源数据评测、模型 A/B、生产验收；Caddy + token 首次远程形态验证 |
| 2026-12-22 | SeamlessStreaming 端到端模式接入；候选方案调研 |
| 2026-12-23 | SimulS2ST-Omni 中英端到端接入；VAD/MT context 实验；CosyVoice 调研 |
| 2026-12-24 | CosyVoice3 方言/克隆模式；cascade-stream 流式级联；VAD fast 与 MT context=2 成为默认 |
| 2026-12-25 | 代码评审 P0/P1 修复；Caddy 远程形态复验；模型清单；CI/lint/前端冒烟；默认值基准；多人 FIFO 排队 |
| 2026-12-25 晚 | 多卡弹性门户 P1：GPU 池/动态允许卡、bundle 租约、LRU 压力驱逐、空闲 TTL、同页五模式、loading/取消、试听代理；单卡实测，3/8 卡调度测试 |

> 注：更早的 3 模式版本有独立文章
> [从 2.6 秒到 0.8 秒](../blog/2026-12-18-local-simultaneous-interpretation.md)；
> 本文覆盖的是演进后的五模式版本。

---

## 2. 系统总览

### 2.1 架构图

```mermaid
flowchart LR
    B["浏览器<br/>16 kHz PCM 采集 / WebAudio 输出"]
    C["Caddy<br/>TLS / 反向代理"]
    G["网关 8765<br/>FastAPI / WS / 鉴权 / 排队 / 模式切换"]

    ASR["Qwen3-ASR 1.7B<br/>（网关进程内）"]
    MT["Hy-MT2 7B Q4<br/>MT 适配器 8002 → Ollama 11434"]
    TTS["audio.cpp Qwen3-TTS 0.6B<br/>流式 PCM 8093"]
    S1["SeamlessStreaming<br/>8000"]
    S2["SimulS2ST-Omni<br/>8766"]
    S3["Confucius4-R2T2<br/>流式 ASR 8094"]
    S4["CosyVoice3 0.5B<br/>8095"]

    B -->|"https / wss"| C --> G
    G --> ASR
    G --> MT
    G --> TTS
    G -.->|"mode=e2e"| S1
    G -.->|"mode=simul"| S2
    G -.->|"mode=cascade-stream"| S3
    G -.->|"mode=cosyvoice"| S4
    G -->|"字幕 / PCM / 状态"| B

    classDef prox fill:#fde68a,stroke:#b45309,color:#111;
    class C prox;
```

- 所有模型服务只监听 `127.0.0.1`；公网只暴露 Caddy 的 443（或内网 8443）。
- 浏览器只需要连一个 8765 网关；鉴权、会话、模式切换、排队都在网关统一处理。
- 当前默认 profile 是 `cascade-stream`；`cascade`/`e2e` 共享 cascade profile，其余模式
  各有独立 profile，互切时由 `POST /api/mode` 自动调用切换脚本并重载页面。

### 2.2 服务与端口

| 单元 | 端口 | 作用 | 何时加载 |
|---|---:|---|---|
| `simul-interpreter.service` | 8765 | 标准级联/Seamless 网关；进程内 Qwen3-ASR 1.7B + Python Qwen3-TTS 回退 | cascade profile |
| `simul-interpreter-mt.service` | 8002 | Hy-MT2 HTTP 适配器（默认 Ollama 7B） | 多种 profile |
| 系统 `ollama.service` | 11434 | 常驻 Hy-MT2-7B Q4_K_M（`keep_alive=-1`） | 常驻 |
| `simul-interpreter-audiocpp.service` | 8093 | audio.cpp Qwen3-TTS 0.6B 流式 | cascade / stream |
| `simul-interpreter-seamless.service` | 8000 | SeamlessStreaming 实时服务 | cascade profile |
| `simul-interpreter-simul.service` | 8766 | SimulS2ST-Omni 3B 模型服务 | simul profile |
| `simul-interpreter-simul-gateway.service` | 8765 | Simul 网关（不加载级联 ASR/TTS） | simul profile |
| `simul-interpreter-cosyvoice.service` | 8095 | CosyVoice3 TTS | cosyvoice profile |
| `simul-interpreter-cosyvoice-gateway.service` | 8765 | Cosy 网关 | cosyvoice profile |
| `simul-interpreter-stream-asr.service` | 8094 | audio.cpp + Confucius4-R2T2 流式 ASR | cascade-stream profile |
| `simul-interpreter-stream-gateway.service` | 8765 | 流式级联网关 | cascade-stream profile |
| `simul-interpreter-portal.service`（P1） | 8765 | 多卡弹性门户：同页五模式、队列/loading、WS 代理、bundle 生命周期 | 门户路径（一卡一 bundle） |

> 传统路径同一时间只运行一个 profile 的 8765 网关；各 profile 其余模型服务按需启动/停止。
> 多卡门户 P1 是另一条路径：只由 portal 占 8765，bundle 自带 gateway/模型，端口在
> 8861–8898 且只监听回环；不向公网暴露。

### 2.3 五种模式一览

| 模式 | 技术路线 | 目标语言 | 源语言/音色 | 首音特征 | 显存 | 最适合 |
|---|---|---|---:|---|---:|---|
| 级联（标准） | Qwen3-ASR → Hy-MT2 → audio.cpp TTS | 10 种 | 23 源语言；9 音色 | 说完后 P50 ~0.73s | ~19GB（含 Seamless） | 通用、稳定、可回退 |
| 流式级联（实验） | Confucius4-R2T2 流式 ASR → 增量 MT → 流式 TTS | 10 种（主验中英） | 23 源语言；9 音色 | 可早于说完；7.44s 音频首音 3.47s | ~13GB | 低延迟中英、边听边译 |
| 端到端 Seamless | SeamlessStreaming 直接语音→语音 | 36 种 | 自动识别；无音色/仅译文 | 模型流式输出 | ~21GB（与级联同栈） | 多语种/研究探索 |
| 端到端 SimulS2ST-Omni | Qwen2.5-Omni-3B + OmniTalker/VoiceBox/Vocos | 仅中↔英 | 目标决定方向；无音色选择 | ~2.78s（含约 2s 缓冲） | ~15GB | 中英双向、真实同传体验 |
| CosyVoice 方言/克隆 | Qwen3-ASR → Hy-MT2 → CosyVoice3 | 9 标准（无葡）+17 方言 | 23 源语言；首段源音克隆 | TTS 首块 1.26–1.61s | ~14.5GB | 方言输出、音色克隆 |

### 2.4 为什么是多进程、多运行时

这不是"过度设计"，而是依赖冲突与显存预算共同决定：

- Qwen3-ASR / Python Qwen3-TTS 需要 `transformers==4.57.x`（网关环境为 4.57.6）；
- Hy-MT2 的 transformers 后端需要更高的 transformers，因此单独 HTTP 适配器；生产用
  **Ollama + 7B Q4_K_M**，兼顾质量和 24GB 显存；
- CosyVoice3 必须固定在 `transformers==4.51.3`（5.x 会输出乱码），且使用独立
  Python 环境与自定义 CUDA 依赖；
- audio.cpp 用 C++/CUDA 直接流式生成 PCM，不依赖 Python 音频生成速度；与 Python
  Qwen3-TTS 共享同一份 0.6B 权重文件；
- SeamlessStreaming 需要旧 fairseq2/Python 3.9 环境，与级联栈隔离；
- SimulS2ST-Omni 是外部官方仓库/环境，按需单独启动。

**结果**：一个网关进程内同时加载 ASR + Python TTS 回退 + Seamless，再加上独立 MT、
audio.cpp，就已经接近 19–20GB；传统单卡路径上五种模式不可能全常驻，profile 切换是必然设计。
多卡门户 P1 仍是多进程、多运行时，只是把"一个 bundle 绑定一张 GPU"作为调度单位：
bundle 自带 gateway、Ollama、MT、TTS/ASR 等，一个 GPU 只放一个 bundle（见 §5.9）。

---

## 3. 五种模式的设计与实测

### 3.1 标准级联（默认生产路径，当前代码保留）

**链路**：VAD 切段 → 整段 ASR → 整段 MT → 流式 TTS → 浏览器 WebAudio 播放。

- VAD：Silero；当前默认 `fast` = **400ms** 静音确认、最长段 5.5s；`balanced` 550ms /
  `accurate` 700ms 可配。VAD 是标准级联首音中最大的固定等待。
- ASR：Qwen3-ASR-1.7B（Python，网关进程内），约 **160–220ms**。
- MT：Hy-MT2-7B Q4_K_M（Ollama），约 **140–215ms**；当前默认带最近 2 段上下文。
- TTS：audio.cpp Qwen3-TTS-0.6B 流式，首块约 **17–27ms**（历史基线）；完整合成
  约 0.6–1.1s，不影响首音但影响总耗时/后续段排队。
- 回退：audio.cpp 不可用 → 整段合成（首音会回到约 2.4–3.3s）；Python Qwen3-TTS
  保留；MT 可切回 Hy-MT2-1.8B。

**当前默认复测**（2026-12-25，VAD fast + context=2，用例重建说明见
[基准 fixture](../../scripts/fixtures/benchmark/README.md)）：

| 指标 | 5 用例 / 15 轮 |
|---|---:|
| 首音 P50 / P90 | **729.0 / 742.2 ms** |
| 首音范围 | 686.1–744.3 ms |
| 首个原文 P50 | 533.4 ms |
| 首个译文 P50 | 713.1 ms |
| 同源真人用例首音 | 923.8 → **742.6 ms**（-19.6%） |

历史对照：2026-12-21 旧默认（balanced 550ms、context=0、TTS 1.7B 质量档）P50 865.2 /
P90 922.8ms；0.6B TTS 基线 829.8 / 929.0ms；最初 Python 整段 TTS 为 2574.7 / 3326.5ms。
详见 [performance.md](../performance.md)。

### 3.2 流式级联 `cascade-stream`（实验）

**动机**：Qwen3-ASR 在 audio.cpp 的 streaming 是 buffered，不能提前出字；改用
**Confucius4-R2T2**（网易有道，基于 Qwen3-ASR-1.7B 的 LSP 稳定前缀流式微调）后，
可以边听边提交。

**链路**：浏览器 PCM → 网关 → audio.cpp live ASR（8094，320ms chunk，SSE 增量）→
标点/稳定前缀提交 → Hy-MT2 → audio.cpp TTS（8093）→ 浏览器。

**提交策略**：

1. 每个 delta 后，取未提交文本中最后一个标点（`。！？，；：.!?,;:`）之前的部分提交；
2. 若约 **0.55s** 没有新文本且未提交片段 ≥4 字，作为稳定前缀提交；
3. 停止时提交剩余文本，等待 final ASR/TTS 后 `done`。

**实测**（7.44s 中文→英文，当前连接/环境）：

| 事件 | 时间 |
|---|---:|
| 首个 ASR partial（直连 audio.cpp 实测；原型记录 2.08s） | 约 2.6s |
| 首个提交/原文 | 3.29–3.31s |
| 首个译文 | 3.44–3.47s |
| 首音 | **3.466–3.489s**（早于说完约 3.95s） |
| 共提交段 | 5 段（3.31/5.26/7.76/9.00/10.05s） |
| 首音前 MT+TTS | 约 0.15s |

- 4.14s 英→中首音 4.074s，仅早于说完 0.066s：短句收益有限，长句更明显。
- 3s 中途停止：正常提交剩余文本、翻译、TTS、`done`，无卡死。
- 首个 partial → 提交约 0.67s，是首音前最大的"策略等待"；见 §10 优化空间。

**限制**：主要优化中英，其他目标语言为跨语言迁移未系统验证；译文按标点/稳定窗口
切分，可能碎片化（如"使得巨龟 / 成为克隆群岛主主要 / 的食草动物"）；没有未提交
文本的 partial 字幕，也没有稳定前缀重译/修订；TTS 与识别并行，建议耳机；权重许可为
**NetEase Model Use License**（非 Apache），上线前必须复核。详见
[cascade-stream-mode.md](../cascade-stream-mode.md)。

### 3.3 端到端 SeamlessStreaming（实验）

- 浏览器 → 网关 8765 → Socket.IO → 本机 SeamlessStreaming（8000，独立 Python 3.9 /
  fairseq2 环境）；网关把 32ms 帧聚合成 **200ms** 批量（更小帧会重复译文）。
- 目标 **36 种**；源语言自动识别；只有译文，不提供级联的源语言/音色/TTS 开关；
  `noiseSuppression` 默认开启；`echoCancellation` 关闭。
- 权重/代码许可为 **CC-BY-NC-4.0**（研究用途）；日语目标在当前权重上不稳定（乱码/
  重复/混合语言），中文→日语请用级联；中文方言仅明确支持粤语作为源语。
- 与级联同栈同时运行约 21GB，因此纳入 cascade profile，页面切换即时完成。

### 3.4 端到端 SimulS2ST-Omni（中英）

- 独立 profile；上游是官方 demo server（Qwen2.5-Omni-3B Thinker + OmniTalker +
  VoiceBox + Vocos）；网关 `simul_session.py` 复用网页/鉴权/播放协议。
- 仅中→英 / 英→中，由目标语言决定方向；每个 VAD 语音段开独立上游连接，32ms 帧
  聚合成 200ms 批量；VAD 分段避免静音被模型继续"续写"。
- 之前出现过"说完不停止、模型递归复读"的问题：根因是静音持续喂给模型且不按段
  发 EOS；改成按 VAD 段处理、段尾补 EOS 后解决。
- 历史测试首音约 **2.78s**（含约 2s 模型缓冲；当前默认 VAD fast 下可能略低），
  整栈约 **15GB**；24GB 单卡可运行。
- 仅中英、无音色/源语言选择；长静音/外放回声仍可能有问题，建议耳机。详见
  [simuls2st-mode.md](../simuls2st-mode.md)。

### 3.5 CosyVoice3 方言 / 音色克隆

- 仍是级联：Qwen3-ASR（engine 默认 0.6B）→ Hy-MT2-7B → CosyVoice3-0.5B；独立
  `cosyvoice` profile，不加载 Seamless/audio.cpp，约 **14.5GB**。
- 目标：**9 种标准语言**（中/英/日/韩/德/西/法/意/俄，**无葡语**）+ **17 种中文方言**
  （四川、广东、东北、上海、陕西、闽南等）；方言做法是"标准中文译文 + 方言音色/
  口音"，不是把文本翻译成方言文字；日语先转片假名。
- 克隆：用本会话**第一段源语音**作零样本参考；开关可关闭（用默认参考音）；只支持
  单说话人/第一段，不自动跟踪换人。
- 隐私：不再跨请求按 hash 缓存；服务启动建私有 `0700` 临时目录，每请求写自己的
  `0600` prompt 文件，合成/异常/断开即删；克隆开启时网关每段都会带 `prompt_audio`，
  因此**每段落盘一次、随即删除**，这是不跨段缓存的代价。
- 实测：TTS 首块 **1.26–1.61s**，完整 1.4–2.5s；中文→四川话（克隆开）首音 7.435s，
  中→英（克隆开）8.859s；克隆输出与源说话人 campplus 相似度 **0.804**，默认参考音
  0.250；英文克隆 0.728；方言/克隆输出经 ASR 回听可懂。
- 首音比标准级联慢（TTS 首块是主要成本），适合方言/克隆场景，不适合追求最低首音
  的标准 10 语言。详见 [cosyvoice-mode.md](../cosyvoice-mode.md)。

### 3.6 怎么选

| 场景 | 建议 |
|---|---|
| 日常中英/多语言会议，要稳定、可回退 | 标准级联 |
| 中英为主，想"边说边出音" | 流式级联（实验） |
| 需要 36 语种直接语音翻译 / 研究 | Seamless（注意非商用与日语限制） |
| 中英双向、想体验真同传节奏 | SimulS2ST-Omni（仅中英，首音约 2.78s） |
| 方言输出、保留源说话人音色 | CosyVoice3 |
| 多个同事轮流用一台机器 | 任意模式 + FIFO 排队（§4.9） |

---

## 4. 部署方式（详细）

### 4.1 两种部署拓扑

**本机/单人**：

```
Chrome（localhost） ── http://127.0.0.1:8765 ── 网关/模型（同一台机器）
```

本机默认无认证；只建议在受信环境使用。

**远程/小团队**：

```
客户端浏览器（HTTPS/WSS，麦克风与耳机在客户端）
        │
        ▼
Caddy（公网 443 或内网 8443；TLS + 反代）── 127.0.0.1:8765 ── 网关/模型
```

- 浏览器麦克风要求安全上下文：远程必须 HTTPS（或用 localhost/VPN）。
- 只暴露 Caddy；**不要暴露 8765/8002/8093/8094/8095/11434**。
- 模型推理全部留在服务器；客户端不需要 GPU。

### 4.2 前置条件

- Linux + NVIDIA GPU；当前验证环境：**RTX 3090 24GB、驱动 570.211.01、CUDA 12.8**。
- Python 3.12（网关 `.venv`）、GCC 13、CMake 4.x、Ninja（构建 audio.cpp）。
- 系统级 **Ollama**（11434），用于 7B MT；`keep_alive=-1` 常驻。
- Caddy 2.x（可选，远程部署用；当前验证 v2.11.9）。
- 外部工作区：
  - `~/Audio/audio.cpp`（Apache-2.0，commit `11937ed`，含 `confucius4_r2t2` 的构建）；
  - `~/Audio/cascade-research`（CosyVoice/Confucius 的环境、代码与权重）；
  - `~/Audio/e2e-repro/seamless_streaming`、`~/Audio/e2e-repro/simuls2st`（可选模式）。
- 显存：24GB（按 profile 约 13–20GB）；磁盘：模型/外部工作区另计（约 60GB+，视启用模式）。

### 4.3 模型与磁盘/显存账本

| 项 | 体积/占用 | 说明 |
|---|---:|---|
| 仓库内模型（`models/`） | 21GB | Qwen3-ASR 0.6/1.7B、Qwen3-TTS 0.6/1.7B、Hy-MT2 1.8B/7B GGUF |
| 研究权重（`~/Audio/cascade-research/weights`） | 18GB | Confucius4-R2T2 3.9G、CosyVoice3 5.1G，另 FireRedASR2/Index-Translate 各约 4.5/4.3G（未使用） |
| 外部 Seamless / Simul 工作区 | 15GB / 19GB | 可选模式；含模型缓存 |
| audio.cpp 工作区 | 0.9GB | 含二进制 76MB 及备份 |
| Ollama 模型副本 | 4.6GB | `simul-hy-mt2-7b-q4`（blob sha256 与本地 GGUF 一致） |
| GPU：stream profile | ~13GB | Confucius 流式 ASR + audio.cpp TTS + Ollama + 网关 |
| GPU：CosyVoice profile | ~14.5GB | ASR + CosyVoice3 + Ollama + 网关 |
| GPU：Simul profile | ~15GB | Simul 上游 + 网关 |
| GPU：cascade + Seamless | ~19–20GB | 三服务约 13.6GB + Seamless 等 |

逐文件哈希/许可/路径见 [model-manifest.md](../model-manifest.md)。
许可提醒：**Confucius4-R2T2 是 NetEase Model Use License（非 Apache）**；CosyVoice
权重目录无独立 LICENSE（研究记录标 Apache-2.0，需按上游模型卡复核）；Seamless 为
CC-BY-NC-4.0；Qwen3/Hy-MT2/audio.cpp 为 Apache-2.0；Simul 代码 MIT、权重 Apache-2.0。

### 4.4 首次安装步骤（命令级）

```bash
# 1) 克隆/进入项目；准备外部 audio.cpp 构建（命令见 README）
cd ~/Audio/simul-interpreter

# 2) 下载模型（ModelScope；当前脚本未固定 revision）
python3 scripts/download_models.py all

# 3) 重建网关/MT Python 环境（依赖系统 CUDA/PyTorch）
./scripts/install_envs.sh

# 4) 导入 Hy-MT2-7B GGUF 到已运行的 Ollama
./scripts/install_ollama_mt.sh

# 5) 可选模式的权重/环境
#    - CosyVoice：见 patches/cosyvoice 与 docs/cosyvoice-mode.md
#    - Confucius：权重放 ~/Audio/cascade-research/weights/Confucius4-R2T2
#    - Seamless/Simul：放 ~/Audio/e2e-repro/...

# 6) 安装并启动 systemd 用户服务（首次自动生成单元）
./scripts/install_services.sh

# 7) 登录会话保持（服务器上非交互用户）
loginctl show-user "$USER" -p Linger
sudo loginctl enable-linger "$USER"

# 8) 选择并设为开机默认的 profile（示例：流式级联）
./scripts/use_stream_stack.sh --enable

# 9) 验收
./scripts/acceptance_check.sh
```

> 说明（2026-12-25 晚更新）：`install_envs.sh` 现已安装 `modelscope`、cmake、ninja；
> `download_models.py` 支持 `--revision` 与 `download_manifest.json`（upstream revision
> 仍待确认）；`config/audiocpp-stream-asr.json` 已改为相对路径；新增
> [REPRODUCING.md](../../REPRODUCING.md)、`scripts/preflight_check.sh`、
> `scripts/build_audiocpp.sh`。**仍不能"一条命令在干净机器复现"**：外部工作区
> （Cosy/Confucius/Seamless/Simul）与权重、许可、完整 lockfile、真实 3/8 卡验收仍需人工/目标硬件；
> 详见 [deployment.md §9](../deployment.md) 与 [model-manifest.md](../model-manifest.md)。

### 4.5 Profile 与切换

| 页面模式 | profile | 启动脚本 | 启动单元 |
|---|---|---|---|
| 级联 / Seamless | `cascade` | `use_cascade_stack.sh` | gateway + mt + audiocpp + seamless |
| 流式级联 | `cascade-stream` | `use_stream_stack.sh` | stream-gateway + stream-asr + audiocpp + mt |
| CosyVoice | `cosyvoice` | `use_cosyvoice_stack.sh` | cosyvoice-gateway + cosyvoice + mt |
| SimulS2ST | `simul` | `use_simul_stack.sh` | simul-gateway + simul（并卸载 Ollama） |

- 页面选择模式时：`POST /api/mode` 校验当前会话/队列，调用对应 `use_*_stack.sh --enable`
  （通过 `systemd-run` 在临时单元里执行，保证旧网关被停掉后切换仍继续），页面轮询到
  新 profile 就绪后自动重载；最后一次选择成为开机默认。
- 级联 ↔ Seamless 同 profile，无需重载；跨 profile 约 10–20s（Simul 约 20s）。
- 手动切换与回滚：
  ```bash
  ./scripts/use_cascade_stack.sh --enable   # 回到标准级联/Seamless
  ./scripts/use_simul_stack.sh --enable
  ./scripts/use_cosyvoice_stack.sh --enable
  ./scripts/use_stream_stack.sh --enable
  ./scripts/stop_services.sh                # 停止并禁用全部用户服务
  ```
- 切换期间的并发安全：会话/排队期间 `POST /api/mode` 返回 409；旧网关在成功切换后
  保持 `switching`，若脚本在停旧网关前失败，默认 30s 后自动过期
  （`SIMUL_SWITCH_TIMEOUT_SECONDS`），避免永久拒绝新会话。

### 4.6 远程访问：Caddy + 应用内令牌

- 实际部署可用 [deploy/Caddyfile.example](../../deploy/Caddyfile.example)（公网域名 +
  ACME）或 [deploy/Caddyfile.internal.example](../../deploy/Caddyfile.internal.example)
  （内网/自签，8443）。
- 访问控制由**应用自身**完成（不是 Caddy Basic Auth）：
  - 在 `~/.config/simul-interpreter.env` 写入 `SIMUL_ACCESS_TOKEN`（`0600`）；
  - 四个网关单元都内置 `EnvironmentFile=-%h/.config/simul-interpreter.env`，切换
    profile 后认证不会丢；
  - 登录页 → `POST /api/login` → HttpOnly/Secure/SameSite=strict 的 12h 会话 cookie；
    API 支持 `Authorization: Bearer`；`/api/ready` 保持匿名；
  - 非回环 `SIMUL_HOST` 未设置 token 时网关拒绝启动；
  - `POST /logout`（GET 405）；登录按 IP/全局限流（默认 5/60s/IP、30/60s 全局）；
  - `/ws/stream` 在 accept 前校验认证与 `Origin`（同源或
    `SIMUL_ALLOWED_ORIGINS`）；XFF 仅在直连回环（Caddy 本机反代）或
    `SIMUL_TRUST_PROXY=1` 时信任。
- 远程验收记录：本机 Caddy 2.11.9 + `tls internal`（`localhost:8443`）：
  - 未登录 `/api/health`=401，匿名 `/api/ready`=200，登录 200 + Secure cookie；
  - 5 次错误登录 → 第 6 次 429；`GET/POST /logout` = 405/303；
  - `wss` 无 cookie / 错 Origin = 403，正确 = 101；完整流式会话首音 3.466s；
  - 经 Caddy 切四个 profile，认证持续有效。
  - **注意**：这是 localhost 内部 CA 模拟，不是公网域名/ACME 实测；公网部署仍需真实
    域名复核。详见 [remote-caddy-acceptance-2026-12-25.md](../remote-caddy-acceptance-2026-12-25.md)。

### 4.7 观测、验收与排障

```bash
# 服务/就绪
systemctl --user status simul-interpreter-stream-gateway.service
curl -s http://127.0.0.1:8765/api/ready | jq '{ready, queue, tts_backend}'

# 组件与 GPU
curl -s http://127.0.0.1:8765/api/health | jq '.asr, .mt, .audiocpp, .stream_asr'
nvidia-smi --query-gpu=memory.used,memory.total,utilization.gpu --format=csv,noheader
ollama ps

# 日志
journalctl --user -u simul-interpreter-stream-gateway -u simul-interpreter-stream-asr \
  -u simul-interpreter-audiocpp -u simul-interpreter-mt -n 100 --no-pager

# 一键验收（自动读 env；启用 token 时断言未认证 401）
./scripts/acceptance_check.sh
```

- `/api/ready`：200 且 `ready=true` 才可开会话；`degraded=true` 表示 audio.cpp 不可用、
  正在 Python TTS 回退（能工作但首音变慢）。
- `/api/health`：`cascade_ready` / `cosyvoice_ready` / `cascade_stream_ready` / `simul`、
  `queue`、各服务健康与错误。
- `/metrics`：会话、排队深度/等待、阶段延迟、首音、TTS 模式、错误、GPU 显存/利用率。
- `/api/config`：五种模式的 `available` / `available_without_tts`、目标语言、音色、
  方言、服务健康；前端只读该字段决定是否可用。

### 4.8 多人轮流用：单活跃会话 + FIFO 排队

- 设计目标：一台 24GB 机器、小团队共享，不做昂贵且风险高的真并发。
- 行为：同一时间 1 个 active；其他人排队，服务端推送位置；A 停止/断开后队首自动
  获得会话；排队期间不申请麦克风；可取消；`/api/mode` 在会话/排队期间 409。
- 配置：`SIMUL_QUEUE_MAX=8`、`SIMUL_QUEUE_TIMEOUT_SECONDS=900`、
  `SIMUL_MAX_SESSION_SECONDS=0`（多人轮流建议设 600）；`/api/health.queue` 可观测。
- 验证：单测 4 项；3 客户端实机队列/取消/前移/轮转；临时网关闭环测试容量 2、超时 3s、
  单次会话 4s；Playwright 双页面 + 假麦克风 `FRONTEND_QUEUE_SMOKE_OK`。
- 限制：传统路径为共享 token（无每用户账号/配额/审计）；多卡门户 P1 可选命名用户 token +
  会话数配额；队列在进程内，切换 profile/重启清空；
  不是多人同时说话。详见 [multi-user.md](../multi-user.md)。

### 4.9 当前默认与开关

当前（2026-12-25 晚）运行：**多卡门户 P1**（`simul-interpreter-portal.service`，8765，
单卡 3090，无认证，队列为空）；五种模式同页、按需冷启动/空闲 TTL 卸载，详见
[multi-gpu.md](../multi-gpu.md) 与 §5.9。传统单卡路径仍保留：`./scripts/use_stream_stack.sh --enable`
（启动时会停止并禁用门户开机启动）、`./scripts/use_cascade_stack.sh --enable` 等；
`./scripts/stop_services.sh` 全部停止。远程/共享使用前：写
`~/.config/simul-interpreter.env`、`systemctl --user daemon-reload`、重启当前服务、按 §4.6
用 Caddy 暴露（门户只暴露 8765，bundle 端口不可暴露），并把 `SIMUL_MAX_SESSION_SECONDS=600`
加入 env（可选）。

---

## 5. 方案全景：每条线的特点、优点、缺点与取舍

> 这一节回答"有哪些方案、各自什么特点、优缺点是什么、为什么选现在这个"。
> 每条线统一用 **特点 / 优点 / 缺点** 三列呈现；"当前结论"说明为什么选它，
> "未选原因"说明其他方案差在哪。写作时可按需挑一条线展开成对比段落；
> 5.8 是一页速查卡。

### 5.0 方案地图

| 问题 | 候选方案 | 当前选择 | 一句话原因 |
|---|---|---|---|
| 翻译架构 | 标准级联 / 流式级联 / E2E Seamless / SimulS2ST / CosyVoice | **五模式并存，按场景切换** | 没有一个模型同时在延迟、语种、音色、方言上最优 |
| ASR | Qwen3-ASR 0.6B / 1.7B / Confucius4-R2T2 流式 | 级联 1.7B；流式模式 Confucius；Cosy 0.6B | 质量/延迟/流式能力不同 |
| MT | Hy-MT2 1.8B（transformers）/ 7B Q4（Ollama） | **7B Q4**，1.8B 可回退 | 7B 质量更好，首音只多约 23ms |
| TTS | Python Qwen3-TTS 整段 / audio.cpp 流式 / CosyVoice3 | audio.cpp 0.6B 主路径 + Python 回退；Cosy 独立模式 | 整段 TTS 是原首音最大瓶颈 |
| 运行组织 | 单进程全装 / 多 profile 切换 / 多卡门户 / 多实例多卡 | **单卡多 profile；多卡用门户 P1** | 24GB 装不下全部；多卡一卡一 bundle，动态驱逐/TTL |
| 多卡/3 卡弹性 | profile 切换 / 门户 P1 / 门户 P2 共享层 / worker 池 / K8s | **P1 自包含；P2 共享推理层 + 同卡共置** | P1 一卡一 bundle（3 卡 3 套热）；P2 共享层预算上 3 卡可装 4 套；worker 池/副本未做 |
| 对外暴露 | 本机回环 / Caddy 公网 / Caddy 内网 / Docker / VPN/SSH | 本机；远程推荐 **Caddy + 应用 token** | 浏览器麦克风要 HTTPS，应用内认证更可控 |
| 认证 | 无 / Caddy Basic Auth / 应用 token / VPN-only / 每人 token | **共享 token**；多卡门户 P1 可选**每用户 token + 会话配额** | Basic Auth 对 WS/fetch 不友好；VPN-only 不够细；完整账号/角色/审计未做 |
| 多人 | FIFO 排队 / 2–4 人真并发 / 多实例 / worker 池 | **FIFO 排队**（已实现） | 服务层串行锁 + 24GB 余量，排队风险最低 |
| 性能优化 | VAD/提交调参 / partial 字幕 / 流水线 / 懒加载 / 模型降档 | 已做 VAD fast、context=2；其余待定 | 按收益/风险排序，先做低风险验证 |
| 可复现 | 当前手动外部工作区 / 固定版本离线安装 / Docker / 多机 | 当前手动 + 清单/哈希 | 先把现状记清；完整离线安装是下一阶段 |

### 5.1 翻译架构：五种方案的特点、优点、缺点

| 方案 | 特点（怎么做） | 优点 | 缺点 / 风险 | 适合 / 当前结论 |
|---|---|---|---|---|
| **标准级联** | VAD 400ms 切段 → 整段 ASR（1.7B）→ MT（7B Q4，context=2）→ audio.cpp 流式 TTS | 稳定、可回退；10 目标/9 音色/23 源语言；首音 P50 **0.73s**；有完整质量/术语/上下文体系；故障时退 Python TTS/1.8B MT | 必须等一段说完；VAD 400ms 是固定等待；长句 5.5s 被硬切；Python TTS 回退重复占显存；流式化只到 TTS 输出 | **默认通用生产路径**；适合多语言、要稳定/可回退的会议 |
| **流式级联 `cascade-stream`** | Confucius4-R2T2 LSP 稳定前缀流式 ASR → 标点/0.55s 稳定提交 → 增量 MT → 流式 TTS；320ms chunk | 首音可**早于说完**（7.44s 音频 3.47s 出音，早 3.95s）；整栈约 13GB；保留级联目标/音色/术语/上下文 | 实验性；译文按短句提交，可能碎片化；无未提交 partial 字幕、无重译/修订；主要优化中英，其他目标未验证；短句收益小（4.14s 仅早 0.066s）；权重 NetEase 许可；没有 VAD 保护，外放易回采 | **低延迟中英/演示**；适合长句、能接受碎片；不适合多语种或严格字幕 |
| **E2E Seamless** | 浏览器 PCM → 网关 200ms 聚合 → SeamlessStreaming 直接语音→译文语音；36 目标、源语言自动 | 目标语种多；无需 ASR/MT 串联；无源文，模型直接输出译文语音；与级联同 profile 可即时切 | 无源文/音色/TTS 开关/源语言选择；日语目标在当前权重不稳定；权重 **CC-BY-NC-4.0（非商用）**；与级联同栈约 21GB；研究模型 | 研究/多语种探索；**不替代**生产级联；商用需换权重/许可 |
| **E2E SimulS2ST-Omni** | 每 VAD 段开独立上游（Qwen2.5-Omni-3B + OmniTalker/VoiceBox/Vocos）；200ms 批量；约 2s 缓冲，真同时传译节奏 | 中英双向真同传体验；复用网页/鉴权/播放；约 15GB；有 VAD 分段与段尾 EOS 保护 | 仅中英 2 方向；无音色/源语言选择；首音约 2.78s（含 2s 缓冲）；无级联回退；外放回声/长静音仍需注意；上游外部工作区 | **中英双向/体验**；适合演示和中英会议；不适合多语种/最低首音 |
| **CosyVoice 方言/克隆** | 级联（ASR+MT）→ CosyVoice3-0.5B；9 标准（无葡）+17 中文方言；首段源音克隆；独立 profile | 方言输出 + 音色克隆（相似度 0.804 vs 默认 0.25）；保留级联源语言/术语/上下文；克隆仅第一段、隐私即删；约 14.5GB | 无葡语；TTS 首块 **1.26–1.61s**、完整 1.4–2.5s，首音明显慢；方言仍是"中文译文+方言口音"；只支持单说话人/首段；17 方言未全量听感；克隆开启每段落盘 prompt；独立环境/权重 | **方言/音色克隆专门能力**；不适合追求最低首音、多说话人或葡语 |

**为什么保留五种都做，而不是只做最强的一个？**

- 质量/延迟/语种/音色/方言是不同维度，不能互相替代：Simul 只中英；Seamless 多语种
  但没有源文和音色；Cosy 有方言但首音慢；标准级联最稳；流式级联最低延迟。
- 自动化评测告诉我们：ASR 1.7B 比 0.6B 误差低 30%，MT 7B 比 1.8B chrF +1.66，TTS
  0.6B 回听误差低于 1.7B——"按维度选模型"比"全选最大/最小"更合理。
- 架构成本可控：同一网关/协议/前端/鉴权/排队复用；差异只在后端服务与 profile。
- 不是"多模型同时跑"：24GB 放不下；按 profile 切换，页面自动重载，约 6–20s。
- 缺点：切换期间不能开会话；用户要理解模式差异；测试矩阵变大（五模式 + 回退）。

**未来的混合路由（未实现）**：按目标语言自动选路径（如中英走 stream，方言走 Cosy，
多语种走 Seamless）；需要模型常驻/快速切换和路由质量评估，当前只做手动模式切换。

### 5.2 模型与参数：每个选择的替代方案、特点与优劣

| 位置 | 方案 | 特点 | 优点 | 缺点 | 证据 / 当前选择 |
|---|---|---|---|---|---|
| ASR | Qwen3-ASR 0.6B | 轻量、快 | 省约 13ms 首音、显存少约 2.7GB、延迟更低 | 5 语种宏平均误差 0.0638，明显高于 1.7B；日/法/粤差距大 | 作基线/回退；**Cosy profile 因 TTS 主导仍用 0.6B** |
| ASR | Qwen3-ASR 1.7B | 更高质量 | 宏平均 **0.0446**（-30.1% 相对误差）；5 语种全部更好 | 每语言 ASR +62–107ms、显存 +约 2.7GB | **标准级联/流式级联（级联 ASR）**；首音代价可接受 |
| ASR（流式） | Qwen3-ASR audio.cpp streaming | 同一模型、audio.cpp 流式接口 | 与级联一致 | buffered，**不能提前出字**；不满足低延迟增量目标 | 未用于 stream；流式 ASR 改 Confucius |
| ASR（流式） | Confucius4-R2T2 | 基于 Qwen3-ASR-1.7B 的 LSP 稳定前缀微调；320ms chunk | 可 2–3s 出字，首音早于说完；中英 CER 低 | **NetEase Model Use License**（非 Apache）；主要中英，其他语言跨语言未验证；需要 audio.cpp 重建 | **仅 `cascade-stream`**；其他场景不用 |
| MT | Hy-MT2-1.8B（transformers） | 小模型、进程内/独立后端 | 更轻、可切回；无需 Ollama 7B 常驻 | chrF 45.83、COMET 0.8751；质量低于 7B | 保留为回退/对照 |
| MT | Hy-MT2-7B Q4_K_M（Ollama） | 4.6GB GGUF，Ollama 常驻（keep_alive=-1） | chrF **47.49**、COMET **0.8849**；首音仅比 1.8B 多约 23ms；质量明显更好 | 需 Ollama 系统服务；占用约 5.5GB VRAM；加载/常驻运维 | **当前默认**；Ollama 适配器 8002 |
| TTS 路径 | Python Qwen3-TTS 整段 | 进程内、合成完 WAV 再发 | 实现简单、作为故障回退 | 首音 2.57s（旧基线）；整段合成 1.8–2.5s，是原最大瓶颈 | 保留为 **audio.cpp 不可用时的回退** |
| TTS 路径 | audio.cpp 流式 TTS | C++/CUDA 直接流式 PCM；首块 17–27ms | 首音降到 0.83s（旧基线）；整段合成不阻塞首音；与 Python 共享权重 | 需额外构建/进程；仍占约 1.7GB；完整合成约 0.6–1.1s | **当前主路径**（级联/stream） |
| TTS 大小 | Qwen3-TTS 0.6B | 轻量、快 | 回听宏平均 **0.0280** 优于 1.7B 的 0.0364；en/zh/fr 更低；显存/首音更小 | ja 略逊于 1.7B | **当前默认**；1.7B 为可选质量档 |
| TTS 大小 | Qwen3-TTS 1.7B | 更大质量档 | ja 更好；特定场景质量收益 | 回听宏平均 0.0364 反而更差；更慢/更占显存 | 保留 `config/audiocpp-server.1.7b.json` 可选；非默认 |
| 方言/克隆 TTS | CosyVoice3 0.5B | 17 方言、零样本克隆、流式 | 方言/克隆能力独有；相似度 0.804；隐私即删 | 无葡语；TTS 首块 1.26–1.61s；17 方言未全量听感；单说话人；每段 prompt 落盘 | **独立 Cosy 模式**，不替换主 TTS |
| VAD | fast 400ms / balanced 550ms / accurate 700ms | 静音确认长度不同；max speech 5.5/5.5/8s | fast 首音 -181ms（真人同源）；16 条短音频未见过度切分 | 更短=更易切碎自然停顿；accurate 更慢；300–350ms 需更大回归 | **默认 fast 400ms**；保守/长句可切 balanced/accurate |
| MT context | 0 段 / 2 段 | 是否带最近原文/译文作背景 | 带术语表约 **+2.17 chrF**；首段无额外成本 | +约 **160ms p50**（后续段）；多段质量需持续看；首段无影响 | **默认 2 段**；未来可按首段/短句自适应 |
| 术语表 | 关闭 / 文件注入 | 显式术语约束 | IFMTBench 术语遵循 20.76% → **76.27%**；领域可控 | 默认关闭；需维护术语表；prompt 更长可能增延迟 | 默认关闭、显式配置；生产按领域启用 |
| 外语/方言输入 | 级联 23 源语言+22 中文方言 / Simul 仅中英 / Seamless 自动 | 覆盖范围不同 | 级联/流式/Cosy 覆盖最广；Seamless 自动识别 | 端到端模型语种/方言覆盖固定，不能选 | 以级联作为覆盖底座；E2E 作为特定场景补充 |

### 5.3 部署与访问：六种形态的特点与优劣

| 方案 | 特点 | 优点 | 缺点 / 风险 | 适用 / 验证状态 |
|---|---|---|---|---|
| **A. 本机回环** | 浏览器直连 `http://127.0.0.1:8765`，无 Caddy/无认证 | 最简单、延迟最低、数据完全不出机；localhost 满足麦克风安全上下文 | 只能本机；无远程访问；无访问控制 | 单人本机/开发；**已验证（当前默认）** |
| **B. 公网 Caddy + 域名** | Caddy 终止 TLS（ACME）→ 127.0.0.1:8765；应用 token 保护 | 真正远程/小团队；浏览器 HTTPS 麦克风可用；Caddy 自动续期；只暴露 443 | 需要域名/80/443/公网 IP；需真实 ACME 验收；攻击面增加；token 必须设 | 小团队/远程试用；**配置/文档就绪，未做真实公网 ACME** |
| **C. 内网 Caddy（tls internal）** | `https://主机:8443` 自签/internal CA → 8765；应用 token | 不需要公网域名；内网可用；同样有 HTTPS/WSS | 客户端需信任 CA；仅内网；8443 需放行 | 内网/无域名；**本机 localhost:8443 已验证**（Caddy 2.11.9） |
| **D. Docker compose** | 容器内 Caddy+网关；host network 访问回环模型服务 | 环境一致、易分发；`deploy/compose.caddy.yaml` 可复用 | GPU 挂载、audio.cpp/Seamless/模型体积、外部权重与 systemd 差异；镜像拉取/网络 | 容器化团队；**未完整验证**（仅提供 compose 示例） |
| **E. VPN / SSH 隧道** | 通过 WireGuard/Tailscale/SSH 转发访问本机/内网 | 不暴露公网；安全层最强；可沿用本机无认证或加 token | 需要 VPN 客户端/SSH；移动端/临时访问成本；远程仍有 RTT | 最高安全要求/个人；文档建议，**未纳入本轮验收** |
| **F. 多机/多卡** | 每台/每卡一套栈 + Caddy/LB | 容量/可用性线性扩展；隔离故障 | 需要额外 GPU/机器；证书、队列、状态、监控都要分布式；成本高 | 单机多卡用门户 P1（§5.9）；跨机/多实例未实现（§5.4 C） |

**认证方案的特点/优劣**

| 方案 | 特点 | 优点 | 缺点 | 结论 |
|---|---|---|---|---|
| **应用内共享 token**（当前默认） | 登录页 + HttpOnly/Secure/SameSite Strict cookie + Bearer；API/WS 同一套 | 浏览器 fetch/WS 复用可靠；支持 `/logout`、登录限流、Origin、token 不进 URL；Caddy 只做 TLS | 共享 token 无身份/配额/审计；需自己实现会话安全 | **远程默认**；小团队/管理员 |
| Caddy Basic Auth | 由 Caddy 弹出 Basic 凭据 | 配置简单、不写代码 | 浏览器 fetch/WS 凭据复用不可靠；权限边界与业务脱节；登出/限流弱 | 未选 |
| VPN-only | 不暴露公网，靠 VPN 访问 | 安全层强；可省应用认证 | 粒度粗、接入成本、移动端不便；不适合对外分享 | 可作为外层加固，不替代 token |
| 每用户 token + 会话配额（P1 增补） | `SIMUL_USER_TOKENS=alice:tokenA,...`；命名用户 cookie 带身份；每人跨模式 1 个活跃/排队；FIFO + 一人一 ticket | 可限额/追溯/公平排队；共享 token 仍作管理员；无需账号数据库 | 无角色/细粒度权限、无时长/GPU 分钟配额、事件不持久化；共享 token 不限；旧路径仍共享 | **多卡门户可选已实现**；完整多租户仍属 P3 |

**Profile 组织方式的特点/优劣**

| 方式 | 特点 | 优点 | 缺点 | 当前结论 |
|---|---|---|---|---|
| 单网关 + 多 profile（传统） | 同页面/端口；选择模式时自动切栈、重载 | 24GB 单卡利用率高；UX 统一；鉴权/队列复用 | 切换 6–20s；不能同时服务不同模式；切换期间不能开会话 | 单卡传统路径；保留 |
| 多卡门户 P1（已实现） | portal 8765；一卡一 bundle；同页五模式、按需加载/释放 | 无需重载；按 GPU 数共存；TTL/压力驱逐；动态允许卡 | 一卡一 bundle（3 卡最多 3 套热）；每 bundle 自带 Ollama/MT/TTS，显存偏重；真实多卡待验 | **多卡默认路径**；见 §5.9 |
| 多卡门户 P2 共享层（opt-in） | `SIMUL_SHARED_INFRA=1`；共享 Ollama/MT/TTS（7.5GB）+ 同卡共置 | 单卡可跑 stream+cosy；预算上 3 卡可装 4 套；省重复显存 | 只共享 infra；ASR/Cosy/Seamless/Simul 仍每 bundle；infra GPU 迁移需 dependent 空闲；真实 3 卡未验 | **已实现**；见 §5.9 |
| 一 profile 一部署 | 每个模式独立端口/实例 | 互不影响、可并行；故障隔离 | 每个实例要独立 GPU/显存；24GB 单卡不可行；运维多个服务 | 多卡/多机时可选 |
| 多实例 + 负载均衡 | 多副本 + LB，WS sticky | 水平扩展/高可用；容量线性 | 队列/会话状态不共享；证书/监控/成本；需 LB | 规模化阶段（§5.4 C） |

### 5.4 多用户方案：A/B/C/D 的特点、优点、缺点

| 方案 | 特点 | 优点 | 缺点 / 风险 | 需要改动 / 状态 |
|---|---|---|---|---|
| **A. FIFO 排队轮流** | 1 个 active；其他 WS 排队、显示位置、可取消；结束自动轮转；P1 增补命名用户会话配额与面板 | 不改模型服务锁、风险低；可回归/可观测；UI/超时/容量/单次上限齐全；对"轮流用"体验完整 | 同一时间只能 1 人说话；等待可能长；共享 token 无身份/配额，命名用户仅会话数配额；队列进程内，重启/切 profile 清空 | 已实现：SessionGate 队列、WS/UI、模式切换阻塞、指标（§4.8、§6.6）；**已实测** |
| **B. 2–4 人真并发（优先 stream）** | 有界并发（Semaphore 2–3）；每用户会话；服务层并行 | 可同时说话；吞吐高于排队；stream 13GB 余量约 11GB，2 路内存上可能 | 服务层串行锁（AppEngine/MT/Cosy）；audio.cpp 多路并发未测；Ollama 并行/KV；延迟可能 1.3–2×；3–4 路不确定；需每用户 token/配额；cascade/Cosy/Simul 不适合 | 未实现；需先做 2 路并发 spike，再决定是否开放 |
| **C. 多实例/多卡** | 每卡/每机一套栈；Caddy/LB 分流 | 隔离好、水平扩展；无服务锁耦合；故障不互相影响 | 需要额外 GPU/机器；WebSocket sticky；队列/认证/证书/监控状态不共享；成本 | 未实现；规模化最直接 |
| **D. worker 池/批处理** | 模型副本 + 队列调度 + 批处理；会话语义拆分 | 理论上最高利用率/公平性；适合多租户 | 重构会话/服务层；流式音频批处理复杂；隔离/公平/GPU 调度工程量大；当前规模不需要 | 长期方向；未实现 |

**为什么当前选 A 而不是 B？**

- 服务层还是串行：`AppEngine._lock`（ASR/TTS）、MT `_lock`、CosyVoice `VAULT_LOCK`；
  audio.cpp 多路并发未压测；24GB 下 cascade 只剩约 5GB 余量。
- A 只改网关状态机与 UI，不改模型服务，风险低、可回归、可观测；对"多人轮流用"的
  真实需求已足够。
- B 的价值是"多人同时说话"，需要先证明 2 路 stream 的显存/延迟/稳定性；若做，只建议
  在 `cascade-stream`（13GB）做有界并发；不要直接删锁或把 24GB 塞满。
- C 是水平扩展更干净的路径，但需要多卡/多机；单卡上无法"多实例"。
- D 是产品化阶段；与当前"本地小团队"目标不匹配。

**排队方案本身的变体**：
- 当前：FIFO + 最大等待 8 + 等待超时 900s + 单次会话默认不限（建议 600s）；无优先级。
- 已做（P1 增补）：命名用户 token/身份、每人最多 1 个活跃或排队会话、管理面板显示 active/queued；
  这是"会话数 + FIFO + 一人一 ticket"的公平边界。
- 可选（未做）：按 GPU 分钟/时长配额、VIP/优先级、按模式分队列、估计等待时间、队列持久化、
  事件审计持久化、管理员角色。多用户排队 + 共享 token 已能工作；完整多租户仍属 P3。

### 5.5 性能优化方案：特点、优点与缺点

| 方案 | 特点 | 优点 / 收益 | 缺点 / 风险 | 当前判断 |
|---|---|---|---|---|
| VAD 400→300–350ms | 缩短静音确认 | 首音约 **-50~100ms**；标准级联/Cosy 都受益 | 更容易切碎自然停顿；需噪声/口音回归；300ms 以下风险更高 | **优先 A/B**，性价比最高 |
| 流式 chunk 320→160–240ms、稳定 0.55→0.35–0.45s | 更早提交 | 提交/首音可能 **-0.1~0.4s**；短句最明显 | 碎片更多、ASR 负载更高、译文质量可能下降 | 最值得 A/B，必须同时看质量 |
| partial 字幕（未提交文本先显示） | 先显示再修订 | 不降首音但明显降**感知延迟**；实现成本低 | 需处理修订/回退显示；与最终译文不一致的闪烁 | 低风险 UX，优先 |
| MT context 自适应 | 首段/短句少带上下文 | 后续段约 **-160ms p50**；首段无影响 | 术语/长对话质量可能下降；需按场景 A/B | 场景 A/B；默认仍 2 段 |
| worker 流水线（ASR/MT 与上一段 TTS 重叠） | 不再等完 TTS 才处理下一段 | 连续短句/长独白可能减少积压，理论省 0.5–1s/段 | GPU 争用（ASR/MT/TTS 共享）、顺序/MT context 复杂度；需多段 backlog 实测 | 先测多段积压，再决定 |
| CosyVoice prompt 会话内缓存 | 避免每段重复编码 prompt | 可能减少每段 TTS 开销（未量化） | 与"不跨请求缓存"隐私设计冲突；需先 profile | 先测量再谈；默认保持即删 |
| cascade 懒加载 Python TTS 回退 | 只在 audio.cpp 故障时加载 | 省约 **2–3GB 显存**/部分启动时间；降低 cascade 压力 | 回退首次加载变慢；需要加载状态机；故障时首音更慢 | 显存优化；首音无直接收益 |
| 模型降档（ASR 0.6B / MT 1.8B） | 换小模型 | 约 -13ms / -23ms 首音；省显存 | 质量下降明显（ASR 误差 +30% 相对；MT chrF -1.66） | **不建议**为这点延迟降质量 |
| 前端/WS base64/JSON 微优化 | 二进制帧/减少拷贝 | 个位数–几十 ms | 浏览器/WS 协议改造；收益远小于模型侧 | 收益太小，最后再考虑 |
| 真并发/多卡 | 扩容/并行 | 吞吐提升、可同时说话 | 高工程/硬件成本；服务层并发化 | 产品化阶段（§5.4 B/C） |

### 5.6 可复现交付：四种方案的特点与优劣

| 方案 | 特点 | 优点 | 缺点 / 缺口 | 当前状态 |
|---|---|---|---|---|
| **A. 手动 + 外部工作区 + 自检/构建脚本** | 本机环境 + `models/` + 外部工作区；`download_models.py`/`build_audiocpp.sh`/`preflight_check.sh`/`REPRODUCING.md` | 已验证、灵活；单卡级联与 P1/P2 可按文档复现；路径/modelscope/构建脚本已修 | 外部工作区/权重需手工准备；upstream revision 未固定；无 lockfile；外部权重许可/版本需人工确认 | **当前**；最快能跑；全量/多卡仍非一键 |
| **B. 固定版本离线安装器** | 固定模型 revision/哈希、依赖锁、生成配置模板、许可归档 | 可复现、可交付、可审计；适合对外 | 需要把外部工作区/补丁/许可收口；工作量大；模型/环境更新需重建 | 未做；清单/哈希已部分准备（`docs/model-manifest.md`） |
| **C. Docker/Compose** | 镜像内置网关/服务；GPU 挂载；Caddy compose | 环境一致、易部署；适合团队/CI | GPU/audio.cpp/Seamless/模型体积；多运行时容器化复杂；镜像分发/许可 | 有 `deploy/compose.caddy.yaml`；**未完整验证** |
| **D. 多机/多卡部署** | 每台一套栈 + LB/VPN | 容量/可用性；可跨机扩展 | 硬件成本；状态/队列/证书/监控分布式；运维复杂 | 未做（§5.4 C） |

**建议**：短期继续用 A 并维护清单/哈希；对外交付前做 B（固定 revision + 许可归档 +
安装脚本）；如需容器化再评估 C。不要在未固定版本/未归档许可前宣称"一条命令可复现"。

### 5.7 一页决策树

- 要**最低首音**：标准级联先调 VAD/commit 做 A/B；中英长句可试 stream。
- 要**中英真同传**：SimulS2ST（2.78s、2s 缓冲、仅中英）；要低首音则 stream。
- 要**多语种/研究**：Seamless（非商用、日语不可用）；要 10 目标/音色则标准级联。
- 要**方言/克隆**：CosyVoice（TTS 首音慢，独立 profile）。
- 要**多人轮流**：A FIFO（已实现）；**多人同时**再评估 B（只 stream）；规模化上 C。
- 要**远程**：Caddy + 应用 token；无域名用内网/internal 或 VPN；公网做真实 ACME 验收。
- 要**稳定性**：标准级联 + 回退；stream/Cosy/Simul 是可选增强，不替代主路径。
- 要**复现交付**：固定模型 revision/许可 + 安装器；Docker 视团队需要。

### 5.8 一页速查卡：特点 / 最大优点 / 最大缺点

| 方案 | 一句话特点 | 最大优点 | 最大缺点 | 结论 |
|---|---|---|---|---|
| 标准级联 | VAD+整段 ASR/MT+流式 TTS | 稳、全、可回退；0.73s 首音 | 说完才出音；VAD 400ms | 默认生产 |
| 流式级联 | Confucius LSP 增量提交 | 首音早于说完；13GB | 碎片、无重译、中英为主、NetEase | 低延迟中英/演示 |
| Seamless | 直接语音→语音，36 目标 | 语种多、无串联 | 无源文/音色、日语不行、非商用、21GB | 研究多语种 |
| SimulS2ST | 中英真同传，2s 缓冲 | 中英双向体验；15GB | 仅中英、约 2.78s、无回退 | 中英演示 |
| CosyVoice | 方言 + 首段克隆 | 17 方言、相似度 0.804 | TTS 1.3–1.6s、无葡、单说话人 | 方言/克隆专用 |
| FIFO 排队 | 1 active + 等待队列 | 风险低、自动轮转、已验证 | 不能同时说；命名用户 1 会话；共享 token 不限 | 当前多人方案 |
| 每用户 token/配额 | 命名用户登录 + 会话数上限 | 公平排队、身份/管理可见 | 无角色/时长配额/审计持久化 | P1 增补已实现 |
| 管理面板 | 状态/事件/TTL + 预加载/卸载 | 运维可见、手动控制 | 预算口径、事件仅内存 | P1 增补已实现 |
| 2–4 人并发 | 有界并发 + 服务并行 | 真同时说话；吞吐高 | 需改锁/压测、只适合 stream、延迟退化 | 未实现，先 spike |
| 多实例/多卡 | 每卡一套栈 + LB | 线性扩展/隔离 | 需要硬件；状态/队列/证书 | 规模化 |
| 本机回环 | 直接 127.0.0.1 | 最简单/最快/隐私 | 仅本机、无认证 | 单机开发 |
| Caddy 公网 | TLS+域名+token | 远程、HTTPS 麦克风 | 需域名/ACME 验收、攻击面 | 远程推荐，未公网实测 |
| 内网 Caddy | tls internal 8443 | 无域名也可 HTTPS | 需信任 CA、仅内网 | localhost 已验证 |
| Docker | 容器化 Caddy+网关 | 环境一致、易分发 | GPU/外部权重/未完整验证 | 可选，待验证 |
| VPN/SSH | 隧道访问 | 不暴露公网、安全 | 接入成本、粒度粗 | 可加固 |
| 当前手动交付 + 自检脚本 | 外部工作区+本机 env+REPRODUCING/preflight | 已验证、灵活；单卡级联/门户可复现 | 外部工作区/权重仍需手工；未 pin revision/无 lockfile；真实多卡未验 | 当前 |
| 固定离线安装 | 固定 revision/哈希/许可 | 可复现、可交付 | 工作量大、未做 | 下一步交付 |
| VAD/提交调参 | 更快/更早提交 | 首音省 50–400ms | 质量/碎片风险 | 优先 A/B |
| 懒加载回退 | 按需加载 Python TTS | 省 2–3GB | 回退首次变慢 | 显存优化 |
| 模型降档 | 换小模型 | 省十几–二十几 ms | 质量明显下降 | 不建议 |
| 多卡门户 P1 | portal + GPU 池 + 一卡一 bundle | 同页五模式、动态允许卡、按需冷启动 | 粗粒度、3 卡最多 3 热、每 bundle 自带 Ollama 偏重 | **已实现**（单卡验证；3/8 卡测试模拟） |
| GPU 池动态调度 | 允许列表 + 租约 + 驱逐/排队 | 多卡弹性利用、避免显存浪费 | 需管理器/模型 worker/租约；冷启动 | **P1 已实现**；P2 共享推理层已实现 |
| P2 共享推理层 | Ollama/MT/TTS 共用 + 同卡共置 | 省重复显存；单卡多模式；3 卡预算可装 4 套 | 只共享 infra；实时显存不感知；infra GPU 迁移受限；真实多卡未验 | **已实现（opt-in），单卡共置实测** |
| 闲时 TTL 卸载 | 空闲超时/压力驱逐释放显存 | 闲时不占卡、可让给其他任务 | 冷启动变慢；需 refcount/防误杀 | **P1/P2 已实现** |
| 模式说明/图示 | 页面抽屉：流程图 + 后端 + 代价 | 用户不用懂内部实现也能选模式 | 文案需随模型/默认值更新 | **已实现** |

### 5.9 多卡弹性调度与闲时卸载（P1/P2 已实现，worker 池/副本规划）

> 场景：8×4090 服务器，但某一时段**只允许使用其中 3 张卡**，且可用卡会动态变化；
> 闲时不能长期占着显存；同时仍要支持五种模式/多人。传统单卡 profile 切换只是
> "1 张卡、粗粒度、无 TTL" 的特例；多卡升级成 **GPU 池 + bundle 租约 + 空闲回收**。
> 详细部署/验收见 [multi-gpu.md](../multi-gpu.md)。

**P1 已实现且已在单卡 3090 实测**（真实 8×4090/3 卡硬件待验）：

- `app/portal.py` 统一 8765：原前端/鉴权/队列/PCM 协议不变；五模式同页、切模式不重载；
  `/api/mode` 只做预热点；`/api/preview` 代理到级联 bundle；`/ws/stream` 做每 bundle 队列 +
  lease 获取 + WebSocket 透传。
- `app/multi_gpu/scheduler.py`：租约/refcount、LRU 压力驱逐、空闲 TTL、动态允许卡、等待/超时；
  纯状态机，可用模拟 GPU 池单测（17 项）。
- `app/multi_gpu/runtime.py`：按序启动/停止 bundle 进程，健康检查与日志；所有进程用
  `CUDA_VISIBLE_DEVICES` 绑卡，端口只监听回环。
- **P1 实际选择是"A 路线 + 自包含 bundle"**：每个模式一套完整 bundle（自带 gateway、用户级
  Ollama、MT、audio.cpp/Cosy/Seamless/Simul），一卡一 bundle；不是复用旧共享 MT/TTS 单元，
  也不是"一个 gpu-manager 进程 + 共享服务"；这样复用现有 profile 后端且不改模型服务锁，
  代价是每 bundle 多一份 Ollama/MT/TTS 显存。
- GPU 允许列表：`SIMUL_GPU_POOL` 或 `SIMUL_GPU_POOL_FILE`（reaper/acquire 时重读，默认 5s）；
  删卡 → 空闲 bundle 立即 `gpu_removed`，活跃 bundle drain 到最后一个 lease 释放；加卡即时可用。
  不假设卡号连续，也不做 MIG/MPS/time-slicing（4090 无 MIG）。
- 空闲 TTL：`SIMUL_IDLE_TTL_SECONDS` 默认 600s（可按 bundle 覆盖）；压力驱逐优先于 TTL；
  无 lease 且无排队需求才计时；加载中/排队中不 idle；卸载 = 杀掉 bundle 全部进程（含 Ollama），
  验证显存释放；下一次请求重新冷启动。
- 队列：每 bundle 一个 FIFO gate；同模式 A active 时 B 排队/取消/自动轮转；**不同 bundle 可同时
  活跃**（受 GPU 数限制）；GPU 不足时请求显示 loading（"正在加载/等待可用 GPU"），前端可
  「取消启动」，portal 取消等待中的 acquire 并释放 gate/demand。
- 动态删卡实测（单卡）：文件 `0` → 空时 `/api/ready` 变 503、空闲 stream 以 `gpu_removed`
  停止；改回 `0` 后 ready 恢复。TTL 实测：25s 测试 TTL 下 stream 约 30s 内停止，GPU 从
  约 13.97GB 回到约 1.2GB（仅桌面）。
- 观测：`/api/health` 有 bundle/GPU 池/队列；`/api/ready` 仅最小匿名探针；
  `simul_multi_gpu_*` 指标；bundle 日志在 `logs/multi-gpu/`。

**P1 增补（同日完成并单卡实测）**：

- **管理面板/API**：页面右上角「多卡调度」抽屉（2s 刷新）显示 GPU 池预算分配、四 bundle
  状态/GPU/活跃/排队/TTL 剩余/上次卸载原因、最近事件、用户配额；支持手动预加载/卸载。
  `GET /api/multi-gpu/status`、`POST /api/multi-gpu/{prewarm,unload}`（鉴权保护；活跃/排队/
  加载中卸载返回 409）。
- **调度事件与统计**：200 条内存事件（load_started/ready/failed/unload_started/stopped/
  gpu_pool_changed/timeout/prewarm/failed_cleared）+ 累计统计；新增
  `simul_multi_gpu_events_total`、`bundle_loads_total`、`bundle_unloads_total`、
  `bundle_ttl_remaining_seconds`、`gpu_allocated_mb`。
- **每用户 token/配额/公平排队**：`SIMUL_USER_TOKENS=alice:tokenA,bob:tokenB`（共享 token
  仍可用作管理员、不限会话）；命名用户 cookie 带签名身份、`/api/config`/状态 API 返回 `user`；
  每人跨模式最多 `SIMUL_USER_MAX_SESSIONS`（默认 1）个活跃/排队会话，一人最多一个队列 ticket +
  每 bundle FIFO。共享/匿名不限；无角色、时长/GPU 分钟配额、审计持久化。
- 单卡实测：管理面板 4 卡片/GPU/TTL/事件正常，手动卸载 `manual` 生效并计入统计；`alice`
  活跃时二次启动被"每人最多 1 个"拒绝，`bob` 同模式排队并在 alice 停止后自动 active；
  未认证 `/api/health`=401、`/api/ready`=200。自动化 **131 tests**。

**P2 共享推理层（同日实现，opt-in `SIMUL_SHARED_INFRA=1`）**：

- 把 Ollama + MT 适配器 + audio.cpp TTS 抽成 7.5GB 的共享 `infra`（端口 8851–8853）；cascade/
  stream/cosy 只留 ASR/Seamless/Cosy 与网关（预算 14/5.2/8.8GB），simul 仍自包含（16GB）。
- scheduler 支持同卡共置（按预算 best-fit；不足时 LRU 驱逐空闲 bundle，可能连续驱逐多个）与
  infra 预留；容量规则含 2048MB 余量。3 卡预算：GPU0=infra+stream+cosy（21.5GB）、GPU1=cascade
  （14GB）、GPU2=simul（16GB）→ 4 套全热；**scheduler 测试验证 4 lease 全 ready 无驱逐**。
- **单卡实测**：stream（5.67s ready）+ cosy（16.12s ready）同时 active，共用 infra，约 21.1GB；
  cascade 共享路径 16.95s ready；TTL 后 bundle 先停、infra 再停，GPU 回到约 1.3GB；管理面板显示
  5 张卡（含 infra）。真实 3 卡/8 卡仍待验收。
- infra 懒启动（首个 dependent bundle）、bundle 停止不立刻停 infra，由 portal infra reaper 在全部
  dependent 停止且无排队后按 `SIMUL_INFRA_TTL_SECONDS` 卸载；预留显存停止后仍保留。
  infra GPU 被移出允许列表时：dependent 先 drain，再停 infra 并迁移预留；迁移期间 dependent 请求
  收到"共享推理层所在 GPU 暂不可用"（建议空闲时改卡）。
- 仍未做：ASR/Cosy/Seamless/Simul 的 worker 化共享、每模式副本/同模式并发、按实时 NVML 显存
  共置、infra 独立管理按钮。

**页面模式说明/图示**：模式下拉下方一句话摘要 + 「模式说明」抽屉：5 张卡片，每张含流程图
（浏览器 PCM → VAD/ASR/MT/TTS 或端到端模型 → 耳机）、后端组成、首音、语言、适合与代价；
当前模式高亮；顶部说明共用页面/队列与当前是"自包含"还是"共享推理层"布局；纯 DOM/CSS 绘制，
不依赖外部图片。浏览器冒烟验证 5 卡片/流程图/当前模式/共享布局文案。

**四种实现路线**

| 路线 | 特点 | 优点 | 缺点 | 当前状态 |
|---|---|---|---|---|
| **单网关粗粒度切栈** | `use_*_stack.sh --enable` 停旧栈、启新栈；无 TTL | 简单、已验证；单卡够用 | 不能共存；切换 6–20s；闲时仍占显存；无 GPU 池概念 | 传统路径，保留 |
| **A. 门户 + GPU 池 + 粗粒度 bundle** | portal 8765 + scheduler + 自包含 bundle；一卡一 bundle；租约/LRU/压力驱逐/TTL/队列；同页五模式 | 复用现有后端；3 卡可热 3 套、第 4 套等待/驱逐；TTL/动态卡/loading 已验证 | 粗粒度共置差（cascade 19–21GB 独占一卡）；3 卡最多 3 热；每 bundle 自带 Ollama/MT/TTS；冷启动 6–18s | **P1 已实现**（单卡实测，3/8 卡测试模拟） |
| **B. 模型 worker 池 + 共享服务** | 拆 ASR/TTS/MT/Cosy 为独立 worker，按 footprint 共置；共享 MT/TTS；统一路由 | 显存利用最高；3 卡可更紧凑；可做副本/并发 | 需要拆 in-process engine、改会话路由/锁/端口；调度/共置/碎片复杂 | **P2 已完成 infra 共享 + 同卡共置**；worker 粒度共享/副本未做 |
| **C. 容器编排** | K8s + GPU Operator / Slurm / time-slicing | 多机/多租户、声明式 | 单节点 8 卡过重；4090 无 MIG；time-slicing/MPS 非可靠显存隔离 | 多节点时再考虑 |

**P1 控制面**

```mermaid
flowchart LR
    U["浏览器"] --> P["Portal 8765<br/>鉴权 / 配置 / 队列 / loading / WS 代理"]
    P --> S["BundleScheduler<br/>GPU 池 / lease / LRU 驱逐 / TTL / 等待"]
    S --> C["cascade bundle (GPU)"]
    S --> T["stream bundle (GPU)"]
    S --> Y["cosy bundle (GPU)"]
    S --> M["simul bundle (GPU)"]
```

- bundle 状态：`stopped → loading → ready → stopping → stopped`，失败进入 `failed`（下次 acquire
  重试一次）；`refcount` 保护 active，`demand`（排队+active）保护排队/加载中的 bundle。
- 压力驱逐：无空闲卡时先选 LRU 的空闲 bundle 停止，再启动新 bundle；全部 active 则等待；
  超过 `SIMUL_QUEUE_TIMEOUT_SECONDS` 报超时；**不杀 active**。
- 启动顺序：Ollama → MT（预热）→ audio.cpp/Cosy/Seamless/ASR/Simul → gateway → `/api/ready`；
  失败会清理已启动进程并回报错误。

**3 张卡/8 张卡下的容量直觉**

- 当前粗粒度 bundle：cascade+Seamless ≈ 19–21GB、stream ≈ 13GB、Cosy ≈ 14.5GB、
  Simul ≈ 15GB；一张 4090 放一套。
- **P1 自包含**：最多 3 套热 bundle；第 4 套需等空闲驱逐或排队。
- **P2 共享推理层**：预算上 3 卡可装 4 套（infra+stream+cosy / cascade / simul）；单卡已验证
  stream+cosy 共置；**真实 3 卡尚未验收**，且依赖模型预算估算（`SIMUL_*_MEMORY_MB`）。
- **8 张卡**：4 套热 bundle；多出的 4 张在 P1 **闲置**（不做自动副本/并发）；仍保留 TTL 与压力
  驱逐，避免闲时占显存/功耗；动态可用卡只需改白名单/文件。
- 若只允许 3 张卡且要求"任何模式随时秒开"，要么把 4 套常驻（资源上更紧/需要共置设计），
  要么接受"从未使用模式冷启动 6–18s"；这是 TTL/容量/体验的三角取舍。

**实测记录（2026-12-25，单卡 RTX 3090）**

| 项目 | 结果 |
|---|---|
| 冷启动 stream / cascade / Cosy / Simul | 6.1s / 17.1s / 17.8s / 14.7s（进程启动+健康检查+预热） |
| 空闲 TTL（测试 25s） | stream 约 30s 内 `stopped/ttl`；GPU 13.97GB → 1.2GB |
| 压力驱逐 | A stream active，C cascade 等待；A 停止后 stream 被 `pressure` 驱逐，cascade 加载成功 |
| 同模式排队 | A active → B queued(1) → A 停止 → B 自动 ready/active；可取消 |
| 动态允许卡 | `[0]`→`[]`：ready 503、空闲 stream `gpu_removed`；`[]`→`[0]`：ready 恢复 |
| 浏览器 | 五模式同页、切模式不重载；loading 可「取消启动」；stream active/stop；队列冒烟通过 |
| 管理面板/API | 4 bundle 卡片、GPU 预算、TTL、事件、统计；手动预加载/卸载（`manual`）；活跃/排队/加载中卸载 409 |
| 每用户 token/配额 | alice/bob 登录；alice 活跃时二次启动被拒；bob 排队，alice 停止后自动 active；未认证 health=401 / ready=200 |
| 模式说明/图示 | 5 卡片、流程图、当前模式、共享布局文案通过浏览器冒烟 |
| P2 共享推理层（单卡） | stream+cosy 同时 ready（21.1GB）；cascade shared 16.95s；TTL 后 GPU 1.3GB；面板 5 卡 |
| P2 3 卡装箱（模拟） | 4 lease 全 ready 无驱逐；单卡共置+多驱逐测试通过 |
| 自动化 | **131 tests**（scheduler 25、specs 17、runtime 7、portal 8、quota 6、auth 12 等）；ruff/mypy/前端/门户冒烟通过 |
| 真实 8×4090 / 3 卡 | **未实测**；3 卡/8 卡、动态删卡、LRU、TTL、超时由 scheduler 单测（模拟池）覆盖 |

**下一步（P2 收尾/P3）**

1. **P2 收尾**：共享推理层已实现；下一步拆 ASR/Cosy/Seamless worker、每模式副本/并发、去掉/
   改造 `_lock`、按实时 NVML 显存共置；真实 8 卡/3 卡验收（动态增删卡、OOM、显存释放）。
2. **P3 平台化**：管理面板已补（只读 + 预加载/卸载 + 事件/统计）；后续加 TTL 编辑、事件持久化/
   审计、每用户时长/优先级配额、角色权限；启动失败退避与运行中 OOM 重启；跨节点再评估
   Kubernetes/Slurm。

**主要风险/限制**

- P1 一卡一 bundle：3 卡最多 3 热；每 bundle 自带 Ollama/MT/TTS 显存偏重；8 卡多余卡闲置。
- 冷启动 6–18s；TTL 太短会抖动、太长占卡；当前用压力驱逐优先 + TTL 分档。
- 显存释放靠进程级停止（比 CUDA 缓存清理可靠），启动失败/停止失败都会记录；未做实时 NVML
  占用探测，不与别人的 GPU 任务混跑；不检测 OOM。
- bundle 端口只监听回环且**无单独鉴权**，绝不能直接暴露；远端只反代门户 8765。
- 共享 token 模式无每用户身份；可选命名用户 token 只有**会话数**配额，无角色/时长/优先级；
  portal 单进程（重启清空队列/租约/事件）；试听只支持级联；E2E 走 cascade bundle；管理面板是
  预算口径、事件仅内存 200 条、无审计持久化。
- Python 网关内 ASR/TTS 无法单独卸载；P1 只能 bundle 级，P2 必须拆 worker。

---

## 6. 关键工程决策与取舍

### 6.1 延迟拆解：先解决 TTS 等待，再解决 VAD/提交

- 最初瓶颈是 **TTS 整段合成**（约 1.8–2.5s），首音 P50 2.57s；换成 audio.cpp 流式
  PCM 后首块 17–27ms，P50 0.83s（2026-12-18 基线）。
- 之后最大固定等待变成 **VAD 静音确认**；从 550ms 调到 400ms 后同源真人首音
  923.8 → 742.6ms（-19.6%）。
- 流式级联进一步把 ASR 变成增量；首音前只剩"ASR 首 partial + 提交策略"（约 3.3s
  开始出音，7.44s 语音结束前 3.95s）。
- 结论：**先测量，再优化最大的那一段**；不要凭直觉先重写模型/网关。

### 6.2 为什么保留 Python TTS 回退

- 优点：audio.cpp 服务异常时仍可工作（降级到 2.4–3.3s 首音），不影响可用性；
- 代价：同一份 0.6B 权重被 Python 与 audio.cpp 各加载一次，显存更高（cascade 栈
  约 19–20GB 含 Seamless）；
- 这是一个有意的可靠性/显存取舍；可选优化是懒加载回退（见 §12）。

### 6.3 浏览器音频：为什么走 MediaStreamDestination + `<audio>`

- 浏览器需要"选择耳机输出"（`setSinkId`）；直接 `AudioContext.destination` 不能指定
  物理输出，因此用 `MediaStreamDestination` → 隐藏 `<audio>` 元素 → `setSinkId`；
- 代价：存在一个隐藏 `<audio>` 状态机；曾出现 CosyVoice 路径暂停后不恢复导致"有字幕
  无声"的 bug。修复：
  - 服务端 `ready` 显式下发 `pcm_stream`；前端只对 PCM 模式保持播放器；
  - 收到 PCM 时恢复 AudioContext 并确保 `<audio>.play()`；
  - 播放器初始化失败对 PCM 模式直接报错，不静默继续；
  - 奇数字节 PCM 做跨块 carry，避免爆音；队列错误只丢当前条目。
- 这是一个"浏览器兼容性比模型更难"的典型案例。

### 6.4 流式级联：提交策略是质量/延迟的旋钮

- 标点优先 + 0.55s 稳定 + 结束兜底；chunk 320ms；
- 收益：首音可以早于说完；代价：译文碎片、无重译；
- 进一步优化方向：chunk 160–240ms、稳定窗口 0.35–0.45s、partial 字幕、单句重译；
  必须同时看碎片数/译文质量和延迟，不能只追首音。

### 6.5 CosyVoice：方言/克隆单独成模式，而不是替换主 TTS

- 原因：无葡语、TTS 首块 1.3–1.6s、显存/运行环境独立、transformers 版本冲突；
- 克隆用第一段源音，支持"保留源说话人音色"；隐私优先：每请求私有临时文件、不做
  跨请求缓存（代价是每段 prompt 落盘一次，约百 KB、即删）；
- 质量/方言覆盖面（17 种）只有抽样验证，未做全量 MOS；上线前需按场景评估。

### 6.6 排队而不是并发

- `AppEngine._lock`、MT `_lock`、CosyVoice `VAULT_LOCK` 都是串行；audio.cpp 多路
  并发未压测；24GB 下 cascade 只剩约 5GB 余量；
- 因此先做**单活跃 + FIFO**：无需改模型服务锁，风险低、可观测（queue 指标）、
  自动轮转；在"多人轮流用"场景下覆盖真实需求。
- 多卡门户 P1 仍保持**每 bundle 单活跃**，但不同 bundle 可以同时活跃（每个占一张卡）：
  例如 4 卡可让 cascade/stream/Cosy/Simul 各有一个会话；同模式第 2 人仍排队。
  3 卡时最多 3 个 bundle 活跃，第 4 个等待/驱逐。
- 真并发 2–4 人应优先只做 `cascade-stream`（13GB、余量约 11GB），需要另做有界信号量、
  MT/Ollama 并行、audio.cpp 多路压测、每用户配额；P2 拆 worker/共享池后再做，不能只删锁。

### 6.7 安全加固：从代码评审到逐项验证

- 代码评审发现并修复了 P0/P1：认证在 profile 切换后丢失、WS Origin/登录限流、
  CosyVoice 播放器暂停、单会话门闸 TOCTOU、克隆 prompt 共享 /tmp、stream speech_ms
  语义错误、音频队列错误、PCM 奇数字节、TTS 日期/货币/Markdown 规范化、MT 无输入
  上限/硬超时/加载错误、`speech_ms`、XFF 信任、token 进 argv 等。
- 重要设计：所有网关统一读 env、Origin 在 accept 前校验、非回环无 token 拒绝启动、
  失败登录只记 IP、安全 cookie、`/logout` POST、prompt 私有临时文件、curl 配置文件
  传 token、切换状态 30s 过期。
- 修补后新增 28 个单测（36→64）；多卡后续再增 67 项（specs 17、scheduler 25、runtime 7、
  portal 8、quota 6、auth 新增 4；64→131）；CI 加 ruff/mypy/前端冒烟；仍保留的边界见 §12。
- P1 多卡安全：portal 仍是唯一对外 8765；bundle 的 gateway/模型端口只监听回环且**没有单独
  鉴权**，不能暴露；bundle 子进程从干净 env 启动（不继承 portal 的 token）；`/api/ready`
  只返回最小匿名探针，详细 bundle 错误只在需鉴权的 `/api/health`。
- P1 增补：`SIMUL_USER_TOKENS` 为命名用户签发带身份的 HMAC cookie（v2，旧共享 cookie 仍有效），
  token 不写日志；`/api/multi-gpu/*` 全部鉴权；命名用户会话配额在 WS 开始阶段原子预留，取消/
  超时/失败/结束都会释放；共享 token 视作管理员不受会话数限制。没有角色/权限模型。

### 6.8 质量与可复现性：不只看"能跑"

- 开源评测：ASR 1.7B vs 0.6B 宏平均主指标 0.0638 → 0.0446（-30.1% 相对误差）；
  MT 7B vs 1.8B chrF 45.83 → 47.49、COMET 0.8751 → 0.8849；
  术语表遵循 20.76% → 76.27%；TTS 0.6B 回听宏平均 0.0280（1.7B 为 0.0364）。
- 默认选择：ASR 1.7B、TTS 0.6B、MT 7B Q4；用数据决定，而不是"越大越好"。
- 模型清单：记录路径/来源/许可/哈希；清理 1.7GB `.incomplete` 权重与临时文件；
  明确未固定 upstream revision、`trust_remote_code`、绝对路径等缺口。
- CI：131 tests、ruff、mypy、JS/Shell 语法、Playwright 前端冒烟、排队/门户 UI 冒烟；
  GitHub Actions 已实际运行并通过（`74208f1` / run `51799511297`，步骤：ruff/mypy/单测/
  JS/Shell/前端冒烟）；多卡门户另有 `frontend_portal_smoke.py` 真门户冒烟（单卡实测通过，
  不放入 stub CI）。

---

## 7. 踩坑清单（适合做博文的"故事"）

1. **"首音"不是"总耗时"**：TTS 首块 20ms 不等于整段 TTS 结束；首音指标要定义清楚
   （从最后一个语音采样到浏览器收到第一块译文音频）。
2. **改用 audio.cpp 不等于省显存**：C++ 流式 TTS 首块快，但显存仍要算；Python 回退
   还加载同一份权重。
3. **WebAudio 选设备**：必须走 MediaStreamDestination + `<audio>` + `setSinkId`；
   隐藏 `<audio>` 的 `paused` 状态会引发"有字幕无声"。
4. **CosyVoice 的 transformers 版本陷阱**：4.51.3 才能正常发声，5.x 乱码；固定独立
   环境；加载耗时 8–10s。
5. **Qwen3-ASR 的 audio.cpp streaming 是 buffered**：不能提前出字；改 Confucius4-R2T2
   稳定前缀模型后才有"首音早于说完"。
6. **端到端模型不是"更先进所以更好"**：Seamless 的日语目标不稳定；Simul 仅中英、
   2s 缓冲、外放回声/续写问题；所以保留五种模式而不是替换。
7. **SimulS2ST 递归复读**：根因是静音持续喂进模型且不按段发 EOS；按 VAD 分段 +
   200ms 批 + 段尾 EOS 后解决。
8. **VAD 参数不是越小越好**：550→400ms 省 0.15–0.18s，但 300–350ms 需更大回归集；
   长句 5.5s 强制切段影响完整性。
9. **安全是"配置一致性"问题**：每个网关只给一个加 EnvironmentFile，切 profile 就会
   静默失去认证；统一 env + 401 验收才闭合。
10. **隐私 vs 性能**：CosyVoice prompt 不跨请求缓存是隐私优先，代价是每段重写临时
    文件/重编码；这是可讨论的取舍，不是"忘了缓存"。
11. **共享 token 的边界**：登录限流/XFF/Origin 能挡住常见问题；P1 增补了命名用户 token +
    会话数配额，但仍无角色/时长/优先级/审计持久化；共享 token 不限会话数。不要宣称"完整多租户"。
12. **"多用户"先说清楚**：轮流排队 ≠ 同时说话；真并发需要服务层改造，不能只删
    SessionGate。

---

## 8. 安全、隐私与许可

- **访问控制**：共享 `SIMUL_ACCESS_TOKEN`（管理员）或可选 `SIMUL_USER_TOKENS` 命名用户 +
  HttpOnly/Secure/Strict cookie；API/WS 认证；`/api/ready` 匿名；非回环无 token 拒绝启动；
  登录限流；Origin 校验；XFF 仅信任回环/显式 proxy；`POST /logout`；token 不进 argv/日志；
  多卡管理 API 鉴权；命名用户会话数配额。
- **数据流**：默认不持久化音频/字幕；CosyVoice prompt 每请求临时文件（0700/0600）
  即删；日志不记录原文/译文（模型服务日志也不主动记录文本）；浏览器只在本地处理
  设备与播放。
- **模型许可**：Qwen3/Hy-MT2/audio.cpp Apache-2.0；CosyVoice 代码 Apache-2.0、
  权重待按上游模型卡复核；**Confucius4-R2T2 为 NetEase Model Use License**；
  Seamless CC-BY-NC-4.0（非商用）；Simul 代码 MIT、权重 Apache-2.0。
- **合规提醒**：克隆需要说话人同意；不要用 Seamless/Confucius 做未授权商用；
  对外分发前归档 MODEL_LICENSE、固定模型 revision/哈希、审查 `trust_remote_code`。

---

## 9. 测试、CI 与可复现性

- 单测：**131 passed**（2026-12-25）；覆盖 auth/登录限流/Origin/WS 拒绝、会话门闸
  与队列、MT 校验/生成上限、TTS 规范化、E2E/Simul 文本/PCM、CosyVoice catalog、
  stream 提交切分、语言等；多卡：specs 17（P1/P2 端口与预算）、scheduler 25（3 卡/动态删卡/
  LRU/TTL/超时/事件/手动卸载/P2 共置与预留）、runtime 7、portal 8、quota 6、auth 12。
- 静态：`ruff check app tests scripts`、`mypy app`（含 `app/multi_gpu`、`app/portal.py`）、
  `node --check`、`bash -n`。
- 浏览器：`scripts/frontend_smoke.py`（stub config，无模型）验证 UI 与 PCM/奇数字节
  回归；`scripts/frontend_queue_smoke.py`（真实网关 + 假麦克风）验证 A/B 排队；
  `scripts/frontend_portal_smoke.py`（真门户）验证五模式同页、切模式不重载、loading/
  取消启动、stream active/stop、模式说明图示、管理面板/手动卸载/统计。
- 多卡实测（单卡 3090）：`acceptance_check.sh` portal 分支、队列/门户冒烟、TTL/压力驱逐/
  动态允许卡/预览/四模式冷启动、管理 API、管理面板、每用户 token/配额/排队、P2 共享层
  stream+cosy 共置（约 21.1GB）与 cascade shared 均通过；**真实 8×4090/3 卡未验**。
- CI：`.github/workflows/ci.yml` 安装 CPU torch + Python 依赖 + Playwright Chromium，
  运行 `scripts/ci_check.sh`；**尚未在 GitHub 实际运行**。
- 模型清单：`docs/model-manifest.md` 记录 sha256/尺寸/许可/路径；已知不固定 revision、
  `install_envs.sh` 缺 modelscope、外部权重路径绝对等缺口。
- 基准：`scripts/benchmark_pipeline.py` + `scripts/fixtures/benchmark/` + 原始 JSON；
  历史基准见 `docs/performance.md`。

---

## 10. 性能优化空间（为"续集"留的伏笔）

- VAD 400→300–350ms：预估省 50–100ms；需噪声/断句回归，性价比最高。
- 流式 chunk 320→160–240ms、稳定 0.55→0.35–0.45s：提交/首音可能提前 0.1–0.4s；
  代价是碎片与 ASR 负载。
- 流式 partial 字幕：不降首音但明显降感知延迟，低风险。
- MT context 自适应：首段/短句不带或少带上下文，省后续段约 160ms p50；需质量 A/B。
- 流水线化：worker 目前逐段等完 TTS 再处理下一段；连续短句可能积压；需多段基准。
- 懒加载 Python TTS 回退：cascade 省约 2–3GB 显存/部分启动时间。
- CosyVoice prompt 编码耗时需先 profile，再讨论会话内缓存（隐私权衡）。
- 模型降档：ASR 1.7B→0.6B 只省约 13ms，MT 7B→1.8B 约 23ms，不建议为这点延迟降质量。
- 真并发/多用户：先做多段/多路压测与服务层并发化，不是单卡直接开。

---

## 11. 博文写作建议

### 11.1 选题与受众

| 选题 | 适合读者 | 核心叙事 | 建议篇幅 |
|---|---|---|---:|
| A. 本地同传的延迟工程（续） | 后端/语音/系统工程师 | 从 0.87s 到 0.73s，再到"首音早于说完"；如何拆延迟、如何取舍 | 5000–7000 字 |
| B. 一张 24GB 显卡上的五模式同传架构 | 架构师/技术负责人 | 依赖冲突、显存账本、profile 切换、为什么不做大一统 | 4500–6000 字 |
| C. 不上云的同传服务化 | 产品/运维/安全 | Caddy + token、排队、观测、CI、许可与隐私 | 4000–5500 字 |
| D. 踩坑集 | 一线工程师 | WebAudio 无声、CosyVoice 乱码、Simul 复读、认证漂移… | 3500–5000 字 |
| E. 多卡弹性调度（8 卡只给 3 张） | 架构/平台/运维 | GPU 池、允许卡动态变化、bundle 租约、LRU 压力驱逐、TTL、3/8 卡容量、管理面板与每用户配额 | 4500–6500 字 |

### 11.2 推荐结构（选题 A/B 通用）

1. **开场钩子**（约 300 字）：为什么"本地同传"难？一句话给出结果（五模式 + 0.73s +
   流式早于说完）。配图：页面截图/架构图。
2. **问题定义与边界**（400 字）：句级准实时 vs 逐字同传；单卡 24GB；不联网；五模式
   为什么都要留。避免把"实时"说过头。
3. **总览：一个网关、多套运行时、五个 profile**（900 字）：架构图、端口表、模式矩阵。
4. **把延迟拆开**（1200 字）：VAD/ASR/MT/TTS 占比；audio.cpp 改造；0.87→0.73；流式
   提交策略与 3.47s 首音；配首音表/瀑布图。
5. **五种模式各自的取舍**（1200 字）：标准/stream/Seamless/Simul/CosyVoice；各一段
   "它擅长什么、代价是什么"；不要平均用力。
6. **部署与运维**（1000 字）：Caddy + token、env 一致性、profile 切换、验收、排队、
   观测、模型清单/许可。
7. **踩坑与反思**（700 字）：选 4–5 个最有画面感的故事（WebAudio、Cosy 版本、Simul
   复读、认证漂移、隐私 vs 缓存）。
8. **边界与下一步**（400 字）：非真并发、共享 token、许可、基准方法限制、partial
   字幕/看板/文件同传等路线。

**若写多卡选题（E）**：用 §5.9 作为主体——8 卡只给 3 张 → 一卡一 bundle → 3 卡最多 3 热 →
第 4 个模式压力驱逐/排队 → 空闲 TTL 卸载 → 动态删卡 drain → 单卡实测（6–18s 冷启动、
13.97→1.2GB 显存释放、动态 `[0]→[]`）→ P1 粗粒度代价（每 bundle 自带 Ollama、8 卡多余卡
闲置）→ P2 细粒度/共享池。注意不要写成"3 张卡能常驻 4 套模式"。

### 11.3 开场与收尾可用句

- 开场："如果同传要跑在自己的 3090 上、而且音频一个字都不能出网，你会发现真正难的不是
  模型，而是等待、显存和一堆版本冲突。"
- 中段："把首音从 2.6 秒压到 0.73 秒之后，最大的瓶颈不再是模型推理，而是那 400ms
  的静音确认——工程优化常常是把旧瓶颈换成新瓶颈。"
- 流式："在 7.44 秒的语音里，我们在第 3.47 秒就开始播放译文，这比说完早了三秒多。"
- 收尾："单卡跑五种模式，最后限制我们的不是模型能力，而是显存、依赖和可靠性边界；
  把边界写清楚，比把 demo 做大更难。"

### 11.4 5 分钟现场 Demo 脚本

1. 打开 `http://127.0.0.1:8765`（stream profile）；说一段 5–8s 中文，展示**首音早于
   说完**、5 段增量、字幕/译文；停。
2. 点「模式说明」展示五种模式的后端流程图/代价（用户不用懂内部实现也能选模式）；
   页面切到 CosyVoice3，选四川话 + 保留音色，说同一段；展示方言/克隆输出；对比首音更慢
   但音色/方言能力。
3. 多卡门户（P1）Demo：打开门户，演示五模式同页；从标准级联切到 simul/Cosy 不重载；
   点开始后展示「加载中/取消启动」；打开「多卡调度」面板展示 GPU 预算、bundle/TTL/队列/
   事件、手动预加载/卸载；如需多卡，展示 `SIMUL_GPU_POOL_FILE` 从 `0,1,2` 改为 `0,1` 后
   空闲 bundle 被驱逐/ready 变化（单卡可演示 `[0]→[]`）；可选配置两个用户 token 演示
   "alice 活跃时二次启动被拒、bob 排队、alice 停止后 bob 自动开始"。
4. 开第二个标签页点开始，展示"排队中/取消排队"；停第一个，第二个自动开始。
5. 可选：配置 `SIMUL_SHARED_INFRA=1`，`/api/health` 展示 `infra`/预留显存，单卡同时跑
   stream+cosy；`curl` 经 Caddy/HTTPS + token 展示未认证 401/登录/WS；展示 `/metrics`
   （含 `simul_multi_gpu_*`）。
6. 收尾：`nvidia-smi` 与 `/api/health` 展示"空闲 TTL 卸载后显存回到基线"，讲"为什么不是
   所有模型常驻、3 卡为什么最多 3 套热 bundle"。

### 11.5 现有素材与图建议

已有素材（仓库内）：

- 旧博文封面/架构/延迟/轨迹/显存/UI 图：`docs/blog/images/cover.png`、
  `fig1-architecture.png`、`fig2-latency-summary.png`、`fig3-latency-by-case.png`、
  `fig4-trace.png`、`fig5-memory.png`、`fig6-ui.png`；
  **注意**：旧图对应 3 模式/旧默认值，直接复用会失真，建议重绘。
- 新页面截图：`docs/images/cascade-stream-mode-2026-12-24.png`、
  `docs/images/cosyvoice-mode-2026-12-24.png`、
  `docs/images/simuls2st-mode-2026-12-23.png`。
- 生成脚本：`docs/blog/make_figures.py`（旧数据；可复用样式，数据需更新）。
- 多卡资料：`docs/multi-gpu.md`（架构、端口、GPU 池、TTL/驱逐、实测、限制）。

建议新增/重绘的图：

1. **五模式架构与 profile 显存图**：2.1 的 Mermaid 可转 PNG；标注每个 profile 的
   进程/显存/端口；配色区分"常驻/按需"。
2. **首音瀑布/时间线图**：标准级联（VAD 400 + ASR + MT + TTS 首块）对比流式
   （partial → commit → MT → TTS），并标注"说完"位置。
3. **流式提交时间线**：partial/commit/source/translation/tts_start/首音；显示
   "早于说完 3.95s"与 5 个提交段。
4. **部署拓扑图**：本机 vs Caddy + token；可把 §2.1 简化为部署视角。
5. **排队状态机**：active → queued(position) → ready/active；或时序图
   A/B/C 与 server。
6. **显存/磁盘账本**：按 profile 的堆叠柱状图；数据见 §4.3。
7. **方案对比矩阵/决策树/速查卡**：把 §5.0、§5.7 或 §5.8 做成"场景/方案 → 特点/
   优点/缺点"表/图，适合方案选型类文章。
8. **多卡调度图**：3 卡/4 模式的状态图（热/冷/加载/排队/驱逐）或时间线（A stream active，
   C cascade 等待，A 停止→压力驱逐→C ready）；数据见 §5.9。
9. **安全/验收清单**：可选，非必需。

### 11.6 事实核查与表述红线

- **不要写**："实现逐字实时同传" → 应写"句级准实时 + 实验性稳定前缀流式"。
- **不要写**："0.73 秒是端到端到扬声器" → 首音是**到浏览器收到第一块音频**，不含
  客户端/耳机输出延迟；远程另有 RTT。
- **不要写**："首音早于说完"是通用结论 → 仅在测试的 7.44s 中文长句；4.14s 短句只早
  0.066s；不同语言/长度差别大。
- **不要写**："五种模式同时常驻" → 传统路径是 profile 切换（约 10–20s）；多卡门户 P1
  一卡一 bundle，8 卡可同时热 4 套，**3 卡最多 3 套热**，第 4 套排队/驱逐；cascade 含
  Seamless 约 19–20GB。
- **不要写**："VAD 550ms 是当前默认" → 当前 fast 400ms；550/865.2 等是历史/旧默认。
  Simul 文档里的 550ms 也是历史值（当前共用 fast 400ms）。
- **不要写**："多人并发" → 当前每个 bundle 仍是单活跃 + FIFO 排队；多卡门户可让不同模式
  各有一个活跃会话（受 GPU 数限制）；默认共享 token，可选命名用户 token + 每人会话数配额，
  但无角色/时长/GPU 分钟配额，共享 token 不限会话数，不是完整多租户。
- **不要写**："Caddy 公网已验证" → 目前是 localhost + `tls internal` 模拟；公网 ACME/
  远程客户端待实测。
- **不要写**："Confucius Apache-2.0" → NetEase Model Use License；Seamless 是
  CC-BY-NC-4.0；CosyVoice 权重许可需复核。
- **不要写**："模型已固定版本、可完全离线复现" → 现在支持 `--revision` 并记录 manifest，
  但 upstream revision 未确认；仍依赖外部工作区/权重/许可，无完整 lockfile；真实多卡未验。
  （`modelscope`、stream 配置绝对路径、audio.cpp 构建脚本、自检脚本已补；见 REPRODUCING.md。）
- **不要写**："131 个测试覆盖所有路径" → 131 单测 + GitHub Actions 已通过；前端/排队/门户是
  浏览器冒烟；VAD/LiveSession、真实多卡等仍有盲区。
- **不要写**："8×4090 / 3 卡已经实测通过" → P1 只在单卡 3090 上实测；3/8 卡调度由测试用
  模拟 GPU 池覆盖；真实多卡、OOM、显存释放、跨卡行为待验收。
- **不要写**："多卡门户已经把所有模型共享起来" → 默认 P1 每 bundle 自带 Ollama/MT/TTS；
  P2 只共享 Ollama/MT/TTS（infra），ASR/Seamless/Cosy/Simul 仍每 bundle 独立，且为 opt-in。
- **不要写**："3 张卡已经实测能同时跑四套模式" → 3 卡全热是预算推算 + scheduler 模拟测试；
  单卡只实测了 stream+cosy 共置和 cascade 共享路径；真实 3 卡未验收。
- **不要写**："模式说明是自动生成的/实时模型信息" → 是前端静态说明文案，模型/默认值变更时需同步。
- **不要写**："后端端口也可以暴露/反代" → bundle 的 gateway/模型端口只监听回环且无单独
  鉴权；远端只能反代门户 8765。
- **不要写**："管理面板的显存是实时 nvidia-smi" → 面板显示的是 bundle 显存预算/分配/余量，
  不是实时 GPU 占用；事件只在内存最近 200 条，重启清空，无审计持久化。
- **不要写**："每用户 token 等于完整多租户" → 只有命名用户身份 + 会话数配额 + FIFO/一人一
  ticket；无角色权限、按时长/GPU 分钟配额、VIP/优先级、账号数据库或审计；共享 token 是管理员
  且不限会话数。
- 基准：非真人 4 条用例是重建的，只有真人用例与历史同源；context=2 对单段首音无
  影响；TTS 完整合成在当前基准约 1.0–1.14s，首音与总耗时要分开写。
- 质量：CosyVoice 17 方言未逐一人工听感、无 MOS；克隆只取第一段；E2E 日语不可用；
  不要用"支持 36 语种"暗示 36 语种质量一致。

### 11.7 可引用的"金句"

- "真正的延迟优化，不是把模型换小，而是把等待拆开。"
- "首音是用户感知，总耗时是系统账本；两个指标必须分开记账。"
- "单卡多模式的关键不是模型能装下，而是知道什么时候必须卸载。"
- "隐私不是一句'本地运行'，而是每个临时文件什么时候删。"
- "多用户不一定要并发；轮流排队也是一种负责任的产品设计。"
- "把限制写进文档，是本地 AI 系统能长期运行的一部分。"

---

## 12. 局限与后续路线

**当前明确不做/未完成**

- 真并发多用户：每个 bundle 仍是 1 active + FIFO 排队；服务层仍有串行锁，audio.cpp 多路
  并发未压测；命名用户 token 只有会话数配额（默认每人 1 个活跃/排队），无角色/时长/GPU 分钟
  配额/审计持久化；共享 token 是管理员且不限会话数。
- 多卡 P1：一卡一 bundle（3 卡最多 3 套热、8 卡多余卡闲置）；每 bundle 自带 Ollama/MT/TTS；
  真实 8×4090/3 卡、OOM、动态回收未实测；管理面板/事件/手动控制已做但为预算口径、事件仅
  内存；GPU 占用不检测外部进程；`SIMUL_GPU_POOL` 自动探测不热更新（用文件）。
- P2 共享推理层（opt-in）：只共享 Ollama/MT/TTS；ASR/Seamless/Cosy/Simul 仍每 bundle 独立；
  同卡共置按预算而非实时显存；infra 停止后预留仍占用；infra GPU 迁移要求 dependent 全空闲；
  3 卡全热为预算推算，真实 3 卡/8 卡未验收；每模式副本/worker 池/时长配额未做。
- 流式 partial 字幕/稳定前缀重译、单句重译/重播：未实现；当前只有已提交段。
- 文件/录音批量同传、会后纪要/导出、系统音频/视频会议同传、旁听广播：未实现，
  是下一步产品化方向（见 2026-12-25 讨论）。
- 模型供应链：未 pin upstream revision；`trust_remote_code=True`；外部工作区；
  CosyVoice/Confucius 许可以及权重目录缺独立 LICENSE 需复核。
- 部署复现：`modelscope`、stream 配置相对路径、audio.cpp 构建脚本、自检脚本已补；
  外部权重 ModelScope 固定 revision + 关键文件 sha256 校验、许可归档 `licenses/`、
  `prepare_external.py`/`pack_external_bundle.sh` 已补；仍存：Simul 权重/四个代码仓库/
  Python env 不在 ModelScope（需离线包/内部镜像/内部 PyPI）、官方 Confucius MODEL_LICENSE
  待补、项目 LICENSE 待定、无完整 lockfile、真实 3/8 卡未验收。
- 质量：流式译文碎片；CosyVoice 方言/MOS；Seamless 日语；Simul 仅中英；VAD fast
  更大回归集；MT context 的多段 A/B 未在当前基准覆盖。
- 测试/CI：前端 P1-7 等仍无自动化；VAD、LiveSession fake 端到端测试缺失；GitHub
  Actions 已运行并通过（含 preflight code 级）；mypy 为增量非 strict。

**可能的下一步（按性价比）**

1. 流式 partial 字幕 + 单句重译（体验/质量）；
2. 只读旁听 + 字幕条/二维码（会议室同传站，单卡多听众）；
3. VAD/提交策略 A/B + 多段 backlog 测量；
4. 模型 revision/哈希固定 + 许可归档 + 一条命令离线部署；
5. 真并发 2 人 stream profile 压测（如果确有同时说话需求）；
6. 多卡 P1 + 管理面板/每用户配额 + 模式说明 + P2 共享推理层已完成（单卡实测）；下一步：
   拆 ASR/Cosy/Seamless worker、每模式副本/并发、真实 8×4090/3 卡验收与动态删卡/OOM 压测；
   管理面板后续加 TTL 编辑、事件持久化/审计、时长/优先级配额（§5.9、[multi-gpu.md](../multi-gpu.md)）。

---

## 13. 参考与原始资料

- 复现：[REPRODUCING.md](../../REPRODUCING.md)、[deployment.md §9](../deployment.md)、
  [model-sources.md](../model-sources.md)、[THIRD_PARTY_LICENSES.md](../../THIRD_PARTY_LICENSES.md)
- 部署：[deployment.md](../deployment.md)、[remote-caddy-acceptance-2026-12-25.md](../remote-caddy-acceptance-2026-12-25.md)
- 性能：[performance.md](../performance.md)、[benchmarks/](../benchmarks/)、
  [scripts/fixtures/benchmark/README.md](../../scripts/fixtures/benchmark/README.md)
- 评测：[evaluation.md](../evaluation.md)
- 模式：[cascade-stream-mode.md](../cascade-stream-mode.md)、
  [cosyvoice-mode.md](../cosyvoice-mode.md)、[simuls2st-mode.md](../simuls2st-mode.md)、
  [e2e-mode.md](../e2e-mode.md)
- 多人排队：[multi-user.md](../multi-user.md)
- 多卡门户 P1：[multi-gpu.md](../multi-gpu.md)
- 安全/评审：[code-review-2026-12-24.md](../code-review-2026-12-24.md)、
  [code-review-fixes-2026-12-24.md](../code-review-fixes-2026-12-24.md)
- 模型/许可：[model-manifest.md](../model-manifest.md)
- CI：[ci.md](../ci.md)、[.github/workflows/ci.yml](../../.github/workflows/ci.yml)
- 架构/升级研究：[cascade-upgrade-research-2026-12-23.md](../cascade-upgrade-research-2026-12-23.md)、
  [cascade-upgrade-results-2026-12-24.md](../cascade-upgrade-results-2026-12-24.md)
- 旧博文：[2026-12-18-local-simultaneous-interpretation.md](2026-12-18-local-simultaneous-interpretation.md)
- 代码：`./app/`、`./app/multi_gpu/`、`./app/portal.py`、`./scripts/`、`./systemd/`、`./config/`；
  五模式版提交 `53ea64b..c7ba536`，多卡 P1 见后续提交与 [multi-gpu.md](../multi-gpu.md)

> 本文用于写作素材；技术事实以对应文档/Git 为准；发布前请按 §11.6 再核对一遍数字、
> 许可与"未完成项"。

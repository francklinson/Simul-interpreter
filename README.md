# 本地同声传译

一个完全在本机运行的实时翻译工具：对着耳机麦克风说话，浏览器显示双语字幕，
同时把译文用本机 TTS 流式合成，并播放到你在页面里选择的耳机输出。

```
耳机麦克风
   │  浏览器采集 16 kHz 单声道 PCM
   ▼
Silero VAD  ──►  Qwen3-ASR 1.7B  ──►  Hy-MT2 7B Q4  ──►  audio.cpp Qwen3-TTS 0.6B（流式）
   │                                                      │
   └────────────── 双语字幕 / 网页 ───────────────────────┘
                                                          ▼
                                                     耳机输出
```

当前 TTS 主路径使用 C++ 框架 **audio.cpp** 的流式 PCM；Python Qwen3-TTS 0.6B 保留为
回退。模型权重下载完成后，推理不访问网络。所有模型服务都只监听 `127.0.0.1`。

## 当前状态

- **五种模式都保留**：级联、端到端 SeamlessStreaming、端到端 SimulS2ST-Omni（中英）、
  可选的**级联（流式同传 · 实验）· cascade-stream**、可选的**级联（方言 / 音色克隆）·
  CosyVoice3**。页面可直接选任意模式；24GB 单卡无法同时加载所有模型，所以选择模式
  时网关会自动切换服务栈、释放旧模型。级联 ↔ Seamless 在同一栈内即时切换；
  Simul、CosyVoice、cascade-stream 与其他模式互切时会切换 profile 并自动重新加载
  页面（约 10–20 秒）。最后一次选择的服务栈会作为开机默认。
- **多卡弹性门户 P1（可选，当前验证运行）**：`simul-interpreter-portal.service` 占用
  `8765`，五种模式在**同一页面**按需加载，切模式不刷新页面；允许卡由
  `SIMUL_GPU_POOL`/`SIMUL_GPU_POOL_FILE` 动态控制（如 8 卡只给 3 张），一卡一 bundle，
  LRU 压力驱逐 + 空闲 TTL 卸载 + 每模式 FIFO 队列；冷启动约 6–18s。当前在单卡
  RTX 3090 上验证，3/8 卡调度由测试模拟；详见 [多卡弹性门户（P1）](docs/multi-gpu.md)。
  传统单卡 profile 路径保留：`./scripts/use_*_stack.sh --enable`（会停止门户）。
- 当前实例的传统单卡验证路径为 **cascade-stream profile**（Confucius4-R2T2 + Hy-MT2 +
  audio.cpp TTS，约 13GB）；详细链路和实测见
  [流式级联模式](docs/cascade-stream-mode.md)、[CosyVoice3 模式](docs/cosyvoice-mode.md)、
  [端到端 SimulS2ST-Omni 模式](docs/simuls2st-mode.md)。
- 已安装以下服务：
  - `simul-interpreter.service`：网页、Qwen3-ASR 1.7B、Python Qwen3-TTS 0.6B（回退），端口 `8765`
  - `simul-interpreter-mt.service`：Hy-MT2 翻译 HTTP 适配器，后端为 Ollama，端口 `8002`
  - `simul-interpreter-audiocpp.service`：audio.cpp Qwen3-TTS 0.6B 流式服务，端口 `8093`
  - `simul-interpreter-seamless.service`：端到端 SeamlessStreaming 实时服务，端口 `8000`，只供 `8765` 的端到端模式调用
  - `simul-interpreter-simul.service`：SimulS2ST-Omni 3B 模型服务，端口 `8766`
  - `simul-interpreter-simul-gateway.service`：Simul profile 的 8765 网关（不加载级联 ASR/TTS）
  - `simul-interpreter-cosyvoice.service`：可选 CosyVoice3 TTS 服务，端口 `8095`
  - `simul-interpreter-cosyvoice-gateway.service`：CosyVoice profile 的 8765 网关
  - `simul-interpreter-stream-asr.service`：流式 ASR（Confucius4-R2T2，audio.cpp，端口 `8094`）
  - `simul-interpreter-stream-gateway.service`：cascade-stream profile 的 8765 网关
  - `simul-interpreter-portal.service`：多卡弹性门户（P1），统一 `8765`；按需启动/卸载各模式 bundle
  - 系统级 `ollama.service`：常驻 Hy-MT2-7B Q4_K_M（`keep_alive=-1`，传统单卡路径使用；门户每个 bundle 使用自己的用户级 Ollama）
- 首页：<http://127.0.0.1:8765>，页面「翻译模式」可切换级联、端到端 SeamlessStreaming、
  端到端 SimulS2ST-Omni（中英）、级联（流式同传 · 实验）或级联（方言 / 音色克隆）；
  传统单卡路径切换模式会自动切换服务栈，多卡门户 P1 则同页按需加载/释放、无需重载
- 显卡：NVIDIA GeForce RTX 3090 24 GB，CUDA 正常；网关、audio.cpp、Ollama
  三个进程合计约 13.6 GB 显存；同时运行 Seamless 时总计约 21 GB；
  级联 + Seamless 实测约 19 GB；Simul 栈实测约 15 GB；CosyVoice 栈实测约 14.5 GB；
  cascade-stream 栈实测约 13 GB。各栈不会同时常驻，切换模式时自动释放
- 音频输出设备由浏览器选择，不影响系统其他程序
- 延迟：本机 5 个用例从说完到收到第一块译文音频，当前默认（VAD fast + MT context=2）
  复测 P50 **729 ms**、P90 **742 ms**；同一真人用例由历史 923.8ms 降至 **742.6ms**。
  历史 0.87s / 0.92s 基线与用例重建说明见 [docs/performance.md](docs/performance.md)
- 网关启动时会在后台预热 ASR、MT 和 audio.cpp TTS（整段与流式），减少首次使用
  时的冷启动等待（级联 profile）
- **多人轮流用**：每个模式/bundle 同一时间 1 个活跃会话 + FIFO 排队；排队显示位置/可取消，
  轮到时自动进入；有会话或队列时禁止切 profile；详见 [多人排队模式](docs/multi-user.md)
- **多卡门户增补**：页面右上角「多卡调度」面板显示 GPU 池、bundle 热/冷/加载、TTL 剩余、
  队列、调度事件与手动预加载/卸载；`GET /api/multi-gpu/status`、`POST /api/multi-gpu/{prewarm,unload}`。
  可选 `SIMUL_USER_TOKENS=alice:tokenA,bob:tokenB` 启用每用户 token/身份；命名用户跨模式最多
  `SIMUL_USER_MAX_SESSIONS`（默认 1）个活跃/排队会话，共享 token 视为管理员不限；详见
  [多卡弹性门户（P1）](docs/multi-gpu.md)。
- **模式说明/后端图示**：翻译设置的模式下拉下方有一句话摘要，点击「模式说明」打开抽屉，展示
  五种模式的后端流程图、模型组成、首音、语言与代价；当前模式高亮。用户不需要了解内部实现
  也能选对模式。
- **P2 共享推理层（opt-in）**：设置 `SIMUL_SHARED_INFRA=1` 后，Ollama/MT/audio.cpp TTS 抽成
  7.5GB 的共享 `infra`，cascade/stream/cosy 只保留各自 ASR/Seamless/Cosy 与网关，支持同卡
  共置；预算上 3 张 24GB 卡可容纳全部四套后端（单卡实测 stream+cosy 同时 active，约 21.1GB），
  空闲 infra 按 `SIMUL_INFRA_TTL_SECONDS` 卸载；详见 [docs/multi-gpu.md](docs/multi-gpu.md)。
- 观测接口：`/api/health`（组件状态 + `queue` + 门户 bundle/GPU 池）、`/api/ready`（就绪探针）、
  `/metrics`（Prometheus）。传统路径含会话/排队/阶段延迟/首音/错误/GPU 指标；门户额外暴露
  `simul_multi_gpu_bundle_state`、`simul_multi_gpu_bundle_gpu`、`simul_multi_gpu_allowed_gpus` 等
- 远程部署默认通过 **Caddy HTTPS + 应用内访问令牌** 暴露：登录页使用 HttpOnly
  会话 cookie，API 和 WebSocket 都受保护；所有 profile 网关统一加载
  `~/.config/simul-interpreter.env`，模式切换不会丢失认证；非回环地址未设置令牌时
  拒绝启动；登录失败有限流，WebSocket 握手校验 Origin；详见
  [docs/deployment.md](docs/deployment.md)
- 已用开源数据建立 ASR / MT / TTS 评测基线，评测集和结果见
  [docs/evaluation.md](docs/evaluation.md)
- 本轮 A/B：ASR 1.7B 宏平均主指标 0.0638 → 0.0446；MT 7B chrF 45.83 → 47.49；
  COMET 0.8751 → 0.8849。TTS 100 句/语言、生产 ASR 1.7B 回听：Qwen3-TTS 0.6B
  宏平均 **0.0280**，1.7B 为 0.0364；0.6B 在 en/zh/fr 更低，1.7B 在 ja 更低。
  最终默认 TTS 取 0.6B（1.7B 可通过配置切换）
- 术语表遵循（IFMTBench 938 条 / 4,985 术语）：20.76% → 76.27%；术语表接口
  默认关闭，需显式配置
- 端到端模式：SeamlessStreaming 自动识别源语言，支持 36 种目标语音；仅字幕为译文，
  不提供级联的源语言/音色选择。详见 [端到端模式](docs/e2e-mode.md)
- 流式级联：可选 cascade-stream profile；Confucius4-R2T2 流式 ASR + 按标点/稳定前缀
  增量 MT + 流式 TTS，首音可在说话结束前出现；保留 10 目标语言、9 音色、术语/上下文。
  主要优化中英文，其他方向未系统验证；权重为 NetEase 许可。详见
  [流式级联模式](docs/cascade-stream-mode.md)
- 端到端 SimulS2ST-Omni：仅中英双向，目标语言决定方向，使用现有网页面板/耳机选择/
  流式播放；网关用 VAD 分段，长静音不会送入模型；Simul profile 不加载级联 ASR/TTS，
  3090 实测约 15GB（网关+模型）。详见
  [SimulS2ST-Omni 模式](docs/simuls2st-mode.md)
- 级联（方言 / 音色克隆）：可选 CosyVoice3 profile；支持 9 种标准语言（无葡语）+
  17 种中文方言输出、用第一段源语音做音色克隆；独立 profile 不加载 Seamless/audio.cpp。
  详见 [CosyVoice3 模式](docs/cosyvoice-mode.md)

## 文档

- [实时性能实测](docs/performance.md)：方法、分用例结果、原始数据
- [开源数据评测](docs/evaluation.md)：FLEURS ASR、FLORES-200 MT、TTS 回听和模型 A/B
- [生产化优化方案](docs/production-plan.md)：质量、速度、准确率、显存和部署路线
- [复现指南 REPRODUCING.md](REPRODUCING.md)：分层复现步骤、自检脚本、audio.cpp 构建、外部资产与仍存缺口
- [模型来源与仅 ModelScope 方案](docs/model-sources.md)：各权重/代码从哪下载、哪些不在 ModelScope、离线打包与内部镜像流程
- [第三方许可与模型版本归档](THIRD_PARTY_LICENSES.md)：固定 revision、许可文本归档（`licenses/`）、分发限制
- [远程服务器部署](docs/deployment.md)：Caddy、访问令牌、就绪探针、排障，以及**完全复现的环境/模型/库版本/许可边界（§9）**
- [多卡弹性门户（P1）](docs/multi-gpu.md)：GPU 池/动态允许卡、bundle 租约、LRU 压力驱逐、空闲 TTL、队列/loading、3/8 卡与验收
- [代码评审修复记录（2026-12-24）](docs/code-review-fixes-2026-12-24.md)
- [Caddy + token 远程形态验收（2026-12-25）](docs/remote-caddy-acceptance-2026-12-25.md)
- [模型、许可与路径清单（2026-12-25）](docs/model-manifest.md)
- [CI、ruff / mypy 与前端冒烟](docs/ci.md)
- [多人轮流用：FIFO 排队模式](docs/multi-user.md)
- [博文素材：部署、设计与工程亮点（2026-12-25）](docs/blog/2026-12-25-project-deployment-design-highlights.md)
- [2026-12-21 生产验收记录](docs/acceptance-2026-12-21.md)：本轮结论、A/B 摘要和验证记录
- [端到端 SeamlessStreaming 模式](docs/e2e-mode.md)：模式切换、适配链路、36 个目标和限制
- [端到端 SimulS2ST-Omni 模式](docs/simuls2st-mode.md)：中英双向链路、3090 显存、
  systemd profile 切换和验证记录
- [CosyVoice3 方言 / 音色克隆模式](docs/cosyvoice-mode.md)：可选 profile、26 个目标、
  源音色克隆、首音/显存、启动和限制
- [流式级联模式](docs/cascade-stream-mode.md)：Confucius4-R2T2 增量提交、首音、停止收尾、
  显存、许可和限制
- [级联方案升级调研](docs/cascade-upgrade-research-2026-12-23.md)：CosyVoice3、
  Index-Translate、FireRedASR2 与流式化路径
- [级联方案升级结果（P0/P1）](docs/cascade-upgrade-results-2026-12-24.md)：
  组件 A/B、流式原型、VAD/上下文/TTS 规范化和同集模式对比
- [SeamlessStreaming 复现与测试记录](docs/e2e-reproduction-2026-12-22.md)：环境、推理结果、页面集成、日语失败与复核命令
- [技术博文：从 2.6 秒到 0.8 秒](docs/blog/2026-12-18-local-simultaneous-interpretation.md)：本次实验的完整复盘

## 使用

1. 在本机用 **Chrome / Chromium** 打开 <http://127.0.0.1:8765>。
   Firefox 116+ 通常也能用；如果页面提示不支持 16 kHz 采集，请改用 Chrome / Chromium。
2. 点击右上角「刷新设备」，在浏览器提示时允许麦克风并查看设备名称。
   - 第一次授权前只能看到「系统默认」和编号，授权后才会显示真实设备名。
3. 在「麦克风」中选择耳机麦克风，在「耳机输出」中明确选择你的耳机。
   - 当前系统默认输出是 **xiaodu-A26-52E7** 蓝牙音箱，不是耳机。
   - 这台机器上同时存在 USB Audio、GA102 HDMI、xiaodu 三个输出，请按耳机实际连接选择。
   - 点「试听」可以立即验证目标语言音色和所选输出。
4. 在「翻译设置」顶部选择翻译模式：
   - **级联**：选择源语言、目标语言和合成音色。默认「自动识别」即可。
   - **端到端 SeamlessStreaming**：选择 36 个目标语言之一；源语言由模型自动识别，
     界面隐藏音色和源语言控件。
   - **端到端 SimulS2ST-Omni（中英）**：选择目标「英语（中文→英语）」或
     「中文（英语→中文）」；源语言由目标语言决定，界面同样隐藏音色和源语言控件。
5. 点「开始同传」。说话时停顿约 0.55 秒，系统就会把这一段识别、翻译，并在翻译
   完成后立即开始流式播放译文。
6. 点「停止同传」会先处理完排在队列里的语音。舞台下方的「停止播放」只停止播放，
   不影响字幕和历史。

小提示：

- 说话尽量自然，句间停顿一下即可。每段最长约 5.5 秒，超过会强制切段。
- 默认是「合成语音」开启；关闭后只显示原文和译文，不生成语音。
- 页面每次开始新会话时会清空上一条会话的字幕；浏览器本地只保存设备和语言选择。
- 同一时间只允许一个同传会话，避免两个标签页同时占用 GPU 和耳机。
- VAD 档位可通过 `SIMUL_VAD_PROFILE=fast|balanced|accurate` 调整；默认 `fast`
  （静音确认 400 ms，最大片段 5.5 s）。`balanced` 为 550 ms，`accurate` 为 700 ms / 8 s。
  16 条短音频回归中 fast 未见过度切分，约省 0.15–0.16s；详见
  [级联方案升级结果](docs/cascade-upgrade-results-2026-12-24.md)。
- 可选质量功能：`SIMUL_MT_CONTEXT_TURNS` 传入跨句背景（默认 **2**）；
  `SIMUL_MT_GLOSSARY_FILE` 传入术语表，`SIMUL_TTS_LEXICON_FILE` 传入 TTS 发音词典。
  文件格式和示例见 [docs/deployment.md](docs/deployment.md) 与 `config/`。
- 流式 TTS 路径的页面条目会显示「语音 / 识别 / 翻译 / 首音 / 合成 / 总计」。
  其中「首音」是 audio.cpp TTS 的第一个音频包时间，「总计」是分段后的处理时间，
  不含 VAD 静音确认（默认 0.40 秒，可用 `SIMUL_VAD_PROFILE` 调整）；完整定义见
  [docs/performance.md](docs/performance.md)。
- 实时流式播放依赖浏览器的 Web Audio `MediaStream` 输出和 `setSinkId`。浏览器
  不支持时会自动回退到整段 WAV 播放，功能仍然可用，只是延迟更高。

## 语言和方言

| 环节 | 覆盖 |
|---|---|
| ASR | 界面开放 23 个常用源语言 + 自动识别；模型本身支持 30 种语言 |
| 中文方言识别 | 22 种，包括粤语（香港口音）、粤语（广东口音）、四川话、吴语（含上海话）、闽南话、东北话、河南话、陕西话、天津话、山东话、云南话、浙江话、福建话、湖北话、湖南话、江西话、安徽话、河北话、山西话、甘肃话、贵州话、宁夏话 |
| 翻译 | Hy-MT2 7B / 1.8B 支持 33 个语种互译及 5 种民汉/方言变体；界面按 ASR 可用语言做了交集 |
| TTS | 标准级联：中文、英文、日文、韩文、法文、德文、西班牙文、意大利文、葡萄牙文、俄文；可选 CosyVoice3：9 种标准语言（无葡语）+ 17 种中文方言 + 源音色克隆 |

语音输出的中文音色中有北京口音（Dylan）和四川口音（Eric）可选，但**不是完整方言
语音合成**：目前只支持上面 10 种标准语言，方言主要覆盖在“识别”一侧。粤语等方言
可以作为输入，输出为普通话或其他目标语言。

一个注意点：

- 源语言选「中文（普通话 / 方言）」时模型会被强制为 `Chinese`。对于粤语，模型往
  往仍会输出粤语字词。如果想把粤语转成普通话，源语言请选择「粤语」或「自动识别」。
  如果只是把粤语翻译成英文、日文等，自动识别或直接选「粤语」都可以。
- 如果选择「自动识别」且识别到上面列表之外的语言（例如瑞典语），界面会提示当前
  翻译语言表未包含该语言，不会假装翻译成功。

## 延迟与质量

> 2026-12-25 当前口径：默认 **Qwen3-ASR-1.7B + audio.cpp Qwen3-TTS-0.6B 流式 +
> Hy-MT2-7B Q4 + VAD fast(400ms) + MT context=2**；5 用例首音 P50 **729 ms** /
> P90 **742 ms**，同源真人用例 923.8 → **742.6 ms**。完整数据与用例重建说明见
> [docs/performance.md](docs/performance.md)。下面 829.8 / 865.2 等数字是 2026-12-21
> 阶段（TTS 1.7B/旧 VAD 默认）的对照，保留用于说明演进。

2026-12-21 阶段的默认是 **Qwen3-ASR-1.7B + audio.cpp Qwen3-TTS + Hy-MT2-7B Q4**；
当时端到端首音基准是在 **TTS 1.7B 质量档**下测得的：同一组 5 个用例从最后一个
语音采样到浏览器收到第一块译文音频的中位数约 **865.2 毫秒**，P90 约 923.8 毫秒；
最终 0.6B TTS 的首音块更低（18.2 ms 对 21.2–21.9 ms），显存也更低。下面是
2026-12-18 的 0.6B 对照基线，保留用于说明流式 TTS 的收益：

| 路径 | 中位数 | P90 |
|---|---:|---:|
| 改造前：Python Qwen3-TTS 整段合成后返回 WAV | 2574.7 ms | 3326.5 ms |
| 改造后：audio.cpp Qwen3-TTS 流式 PCM | 829.8 ms | 929.0 ms |

端到端时间包含 VAD 静音确认等待（上表历史值为 0.55 秒；当前默认 `fast` 为 0.40 秒）。
改造后，ASR 约 0.13～0.21 秒，
Hy-MT2 约 0.11～0.24 秒，audio.cpp TTS 首音在预热后通常约 17～27 毫秒，整段
TTS 合成约 0.59～0.76 秒。改造前 TTS 整段合成约 1.56～2.46 秒，是主要瓶颈。

如果 audio.cpp 服务不可用，网关会自动回退到 Python Qwen3-TTS，整段合成后再播放；
功能不受影响，但从说完到第一段语音会回到约 2.4～3.3 秒。详细方法和原始数据见
[docs/performance.md](docs/performance.md)。

这是“短句级”准实时同传，不是逐字流式语音翻译：**标准级联**等一段话说完后才识别、
翻译并在字幕中成段出现；流式化的是 TTS 音频输出。优点是翻译和语音稳定，代价是
句间仍有 VAD 和整段识别/翻译的延迟。**流式级联（cascade-stream）**进一步用
Confucius4-R2T2 增量识别、按标点/稳定前缀提交，首音可在说完前出现（见
[cascade-stream-mode.md](docs/cascade-stream-mode.md)）；CosyVoice 模式首音更慢
（TTS 首块约 1.3–1.6s，见 [cosyvoice-mode.md](docs/cosyvoice-mode.md)）。

## 工程结构

```
simul-interpreter/
├── app/
│   ├── main.py            FastAPI 网关、WebSocket、静态页面
│   ├── auth.py            可选访问令牌、登录页和会话 cookie
│   ├── session.py         单个音频会话：VAD → ASR → MT → TTS（支持流式 audio.cpp）
│   ├── e2e_session.py     SeamlessStreaming Socket.IO 适配器
│   ├── simul_session.py   SimulS2ST-Omni WebSocket 适配器（中英 E2E）
│   ├── engine.py          Qwen3-ASR / Python Qwen3-TTS 封装（回退使用）
│   ├── mt_server.py       Hy-MT2 翻译服务（Ollama 7B 或 transformers 1.8B）
│   ├── vad.py             Silero 流式 VAD 分段
│   ├── metrics.py         Prometheus 指标
│   ├── tts_text.py        TTS 文本清理和发音词典
│   ├── languages.py       语言、音色、方言数据
│   └── static/            本地网页（原生 HTML/CSS/JS，无外部 CDN）
├── config/
│   ├── audiocpp-server.json  audio.cpp TTS 服务配置
│   ├── glossary.example.json 术语表示例
│   └── tts-lexicon.example.json 发音词典示例
├── deploy/
│   ├── Caddyfile.example  公网 HTTPS 反向代理
│   └── Caddyfile.internal.example  内网/自签 HTTPS
├── docs/
│   ├── performance.md     实时性能实测方法与结果
│   ├── evaluation.md      开源评测
│   ├── deployment.md      远程服务器部署
│   └── benchmarks/        原始测量 JSON
├── tests/                 单元测试
├── models/                下载的本地模型权重
├── scripts/
│   ├── download_models.py 从 ModelScope 下载模型
│   ├── install_envs.sh    重建两个虚拟环境
│   ├── install_services.sh 安装并启动 systemd 用户服务
│   ├── install_ollama_mt.sh 把 7B GGUF 导入 Ollama
│   ├── acceptance_check.sh 一键检查服务/就绪/指标/测试
│   ├── stop_services.sh   停止并禁用服务
│   ├── use_simul_stack.sh 切换到 SimulS2ST-Omni 栈（24GB 单卡）
│   ├── use_cascade_stack.sh 切回级联/Seamless 栈
│   ├── install_eval_env.sh 安装评测依赖
│   ├── install_comet_env.sh 安装独立 COMET 环境
│   ├── fetch_eval_data.py 下载 FLEURS / FLORES / OPUS
│   ├── fetch_ifmtbench.py 下载 IFMTBench 指令遵循数据
│   ├── eval_asr.py        FLEURS ASR 评测
│   ├── eval_mt.py         FLORES-200 MT 评测
│   ├── eval_tts.py        TTS 首音与 ASR 回听评测
│   ├── eval_comet.py      COMET 语义评分
│   ├── eval_glossary.py   IFMTBench 术语表遵循评测
│   ├── benchmark_pipeline.py  WebSocket 实时性能基准
│   └── ws_client.py       不经过浏览器的音频文件测试客户端
├── systemd/               用户级服务模板（Ollama 为系统级服务）
└── README.md
```

为什么有多个进程：

- Qwen3-ASR 和 Python Qwen3-TTS 需要 `transformers==4.57.x`，Hy-MT2 的
  transformers 后端需要 `transformers>=5.6`，所以网关和 MT 分开；
- MT 当前由 `simul-interpreter-mt.service` 作为 HTTP 适配器，后端是系统级
  `ollama.service` 中的官方 Hy-MT2-7B Q4_K_M；可通过 `SIMUL_MT_BACKEND=transformers`
  切回 1.8B Python 后端。Ollama 让 7B 量化模型以 4.6 GB 级 GGUF 常驻 24 GB GPU；
- TTS 又拆出一个独立的 C++ audio.cpp 服务，通过 CUDA 直接流式生成 PCM；Python
  Qwen3-TTS 0.6B 保留为回退，因此链路不会互相阻塞，也不依赖 Python 的
  音频生成速度。audio.cpp 使用同一组本地 Qwen3-TTS 权重，不需要 GGUF。

外部目录 `~/Audio/audio.cpp` 是单独克隆的第三方仓库，不在本仓库的版本控制中；
本项目的配置和 systemd 单元引用它的构建产物。

## 服务管理

```bash
cd ~/Audio/simul-interpreter

# 状态
systemctl --user status \
  simul-interpreter.service \
  simul-interpreter-mt.service \
  simul-interpreter-audiocpp.service \
  simul-interpreter-seamless.service \
  simul-interpreter-simul.service \
  simul-interpreter-simul-gateway.service
systemctl status ollama
ollama ps

# 日志
journalctl --user \
  -u simul-interpreter.service \
  -u simul-interpreter-mt.service \
  -u simul-interpreter-audiocpp.service -f
# Simul 栈日志
journalctl --user -u simul-interpreter-simul-gateway -u simul-interpreter-simul -f

# 健康检查
curl http://127.0.0.1:8765/api/health
curl http://127.0.0.1:8002/health
curl http://127.0.0.1:8093/health
curl http://127.0.0.1:8000/

# 一键验收（自动读取 ~/.config/simul-interpreter.env 或 SIMUL_ENV_FILE 中的令牌）
./scripts/acceptance_check.sh

# 停止
./scripts/stop_services.sh

# 页面会自动切换模式；以下脚本用于手动切换运行栈
./scripts/use_simul_stack.sh
./scripts/use_cascade_stack.sh
# 手动切换并设为开机默认（页面切换时也会自动持久化所选 profile）
./scripts/use_simul_stack.sh --enable
./scripts/use_cascade_stack.sh --enable
# 切到 Simul 栈时会执行 ollama stop 卸载 MT 7B，避免双占显存

# 重新安装/重启
./scripts/install_ollama_mt.sh
./scripts/install_services.sh
```

主服务会在每次会话开始时检查 audio.cpp 服务；如果它不可用，该会话回退到
Python Qwen3-TTS。audio.cpp 如果在一次会话中途退出，当前正在进行的流式合成会
报错；只要它仍不可用，下一次会话会继续回退，恢复服务后新会话会自动回到流式路径。

服务是用户级的，登录后自动启动。如果要在未登录时也运行，可自行开启
`loginctl enable-linger`。服务里设置了 `HF_HUB_OFFLINE=1`，运行期不会尝试联网。
MT 7B 由系统级 `ollama.service` 承载；重装/换机器后先执行
`./scripts/install_ollama_mt.sh` 导入 `simul-hy-mt2-7b-q4`，再启动服务。

## 观测、认证和远程访问

- `/api/health`：组件级健康信息，包含 `ready` / `degraded`；
- `/api/ready`：就绪探针，未就绪时返回 503；
- `/metrics`：Prometheus 指标（会话、排队深度/等待、阶段延迟、首音、TTS 模式、错误等）；
  `/api/health` 含 `queue` 字段（等待人数/上限/超时/单次会话上限）。

默认不启用认证，适合本机使用。远程部署时在 `~/.config/simul-interpreter.env`
设置 `SIMUL_ACCESS_TOKEN`；所有四个网关单元都会加载同一个文件，切换级联 / Simul /
CosyVoice / 流式模式后认证不会丢失。访问 `/` 会先看到令牌登录页；登录后使用
HttpOnly 会话 cookie，API 和 WebSocket 都带认证。`/api/ready` 为编排器保持匿名，
其余受保护接口也支持 `Authorization: Bearer <token>`。`/api/health` 在启用认证后
未登录返回 401；`/logout` 仅接受 POST（`/api/logout` 同）。登录按 IP 与全局限流
（默认 5 次/60s/IP、全局 30 次/60s，可用 `SIMUL_LOGIN_*` 调整）；WebSocket 校验
浏览器 `Origin`（同源或 `SIMUL_ALLOWED_ORIGINS` 白名单）。绑定非回环
`SIMUL_HOST` 且未设置令牌时网关拒绝启动。

Caddy 在这里只负责 TLS 和反向代理，不负责访问控制；完整远程部署、登录、健康
探针和 Prometheus 示例见 [docs/deployment.md](docs/deployment.md)。

## 重建环境 / 重新下载模型

当前环境已经可用，以下命令仅供需要时复现：

```bash
cd ~/Audio/simul-interpreter
./scripts/install_envs.sh
.venv/bin/python scripts/download_models.py all --verify   # 按 config/model_revisions.json 固定 revision 并校验
.venv/bin/python scripts/prepare_external.py --list-sources # 外部权重/代码来源与 ModelScope 可用性
.venv/bin/python scripts/prepare_external.py --only cosy,confucius,seamless  # 可在 ModelScope 下载的部分
./scripts/build_audiocpp.sh                        # 首次/换卡时构建 audio.cpp
./scripts/install_ollama_mt.sh
./scripts/preflight_check.sh --level cascade       # 逐项自检
```

`install_envs.sh` 会复用系统 Python 中已有的 CUDA PyTorch 和音频依赖（两个 venv
都带 `--system-site-packages`），并安装 `modelscope==1.15.0` 以及构建 audio.cpp 用的
`cmake==4.5.1`、`ninja==1.13.2`。GPU 需要驱动和 CUDA 正常。
**新机器/同事复现前请先读 [REPRODUCING.md](REPRODUCING.md) 与
[docs/deployment.md §9](docs/deployment.md#9-完全复现的边界环境模型下载库版本与外部资产)**：
其中列出分层步骤、自检脚本、未随仓库提供的模型/外部工作区、库版本、数据与许可缺口。
**如果目标服务器只能连 ModelScope**：项目模型 + CosyVoice3/Confucius/Seamless 权重可直接从
ModelScope 固定 revision 下载；**SimulS2ST-Omni 权重、四个代码仓库、Python/PyTorch/CUDA 依赖
不在 ModelScope**，需用 `scripts/pack_external_bundle.sh` 打包带入或上传到内部 ModelScope 仓库，
Python 环境走内部 PyPI/离线 wheels；完整对照表与步骤见
[docs/model-sources.md](docs/model-sources.md)。

网关的端到端适配器额外使用 `python-socketio`/`aiohttp`，已写入
`scripts/install_envs.sh`。SeamlessStreaming 服务位于独立工作区
`~/Audio/e2e-repro/seamless_streaming`，其 Python 3.9 环境和模型不在本仓库中。

下载脚本现在包含 0.6B 和 1.7B 的质量档模型组：
`asr_quality`、`tts_quality`、`mt_quality`；`all` 会一并下载。7B GGUF 需要通过
Ollama 导入，首次执行 `install_ollama_mt.sh` 即可。

### audio.cpp（可选，低延迟 TTS）

audio.cpp 不在本仓库内。本次构建位于 `~/Audio/audio.cpp`，提交 `11937ed`，TTS
服务直接加载现有的 safetensors 权重，不需要 GGUF。构建需要 GCC 13、CMake 4.x、
Ninja 和 CUDA 12.8；本次在 RTX 3090（`sm_86`）上构建。**推荐直接用脚本**（自动探测
显卡架构/CUDA/编译器，默认包含流式所需的 `confucius4_r2t2`）：

```bash
cd ~/Audio/audio.cpp
cmake -S . -B build/cuda-rel -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DENGINE_ENABLE_CUDA=ON \
  -DCMAKE_CUDA_ARCHITECTURES=86 \
  -DCUDAToolkit_ROOT=/usr/local/cuda-12.8 \
  -DCMAKE_CUDA_COMPILER=/usr/local/cuda-12.8/bin/nvcc \
  -DCMAKE_C_COMPILER=/usr/bin/gcc-13 -DCMAKE_CXX_COMPILER=/usr/bin/g++-13 \
  -DCMAKE_CUDA_HOST_COMPILER=/usr/bin/g++-13 \
  -DAUDIOCPP_MODEL_SET=custom -DAUDIOCPP_MODELS=qwen3_asr,qwen3_tts \
  -DAUDIOCPP_DEPLOYMENT_BUILD=ON -DENGINE_BUILD_TESTS=OFF -DENGINE_BUILD_EXAMPLES=OFF
cmake --build build/cuda-rel --target audiocpp_server -j"$(nproc)"
```

等价脚本（推荐）：

```bash
git clone https://gitcode.com/gh_mirrors/au/audio.cpp.git ~/Audio/audio.cpp
git -C ~/Audio/audio.cpp checkout 11937ed
./scripts/build_audiocpp.sh                # TTS + 流式 ASR；--tts-only 只构建 TTS
./scripts/build_audiocpp.sh --dry-run      # 只打印构建计划
```

如果显卡架构不是 `sm_86`，脚本会自动按当前 GPU 的 compute capability 设置；也可以
`--arch 89`（4090）等。手动构建时请相应调整 `CMAKE_CUDA_ARCHITECTURES`，且流式级联必须把
`confucius4_r2t2` 加进 `-DAUDIOCPP_MODELS`（脚本默认已包含）。`config/audiocpp-server.json`
里指向模型目录和端口。本项目只启用其中的 TTS 模型；ASR 仍由 Python 网关运行。
如果不需要低延迟 TTS，可以不构建或停止 audio.cpp（长期关闭可用
`systemctl --user disable --now simul-interpreter-audiocpp.service`），网关会回退到
Python Qwen3-TTS。

模型约占用 21 GB 磁盘（`download_models.py all` 会同时下载 0.6B、1.7B 和 7B MT）：

- `Qwen/Qwen3-ASR-0.6B`：约 1.8 GB
- `Qwen/Qwen3-ASR-1.7B`：约 4.4 GB
- `Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice`：约 2.4 GB（含内部的 speech tokenizer）
- `Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice`：约 3.6 GB（含内部的 speech tokenizer）
- `Tencent-Hunyuan/Hy-MT2-1.8B`：约 3.9 GB
- `Tencent-Hunyuan/Hy-MT2-7B-GGUF`（Q4_K_M）：约 4.6 GB

当前 systemd 单元通过 `SIMUL_ASR_MODEL` 使用 1.7B ASR；Python TTS 回退仍使用
0.6B（`SIMUL_TTS_MODEL`）；MT 单元使用 `SIMUL_MT_BACKEND=ollama` 指向 Ollama
7B，设回 `transformers` 可切回 1.8B。audio.cpp 主路径的模型路径在
`config/audiocpp-server.json` 里单独配置，不跟随 `SIMUL_TTS_MODEL`；该配置使用
相对配置目录的路径，便于换机器部署。默认是 0.6B；要试 TTS 1.7B 质量档，可用
`config/audiocpp-server.1.7b.json` 替换默认配置并重启 audio.cpp 服务。

## 不使用浏览器的测试

```bash
cd ~/Audio/simul-interpreter
.venv/bin/python scripts/ws_client.py ../samples/zh_test.mp3 \
  --source auto --target en --speaker Ryan
```

它会连接运行中的 WebSocket 服务，打印原文和译文，并把合成语音保存到
`tests_output/`。输出设备仍然是浏览器负责的部分；这个客户端不请求流式音频，
因此会走整段 WAV 路径（audio.cpp 可用时用 audio.cpp，否则 Python），用于验证
VAD → ASR → MT → TTS 链路。

实时性能基准使用 `scripts/benchmark_pipeline.py`；它会请求流式音频，并记录从
语音结束到第一块音频的时间以及 ASR / MT / TTS 分段耗时。测试方法和复测命令见
[docs/performance.md](docs/performance.md)。

## 模型来源

- [Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR)（Apache-2.0）
- [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS)（Apache-2.0）
- [Tencent Hunyuan Hy-MT2](https://github.com/Tencent-Hunyuan/Hy-MT2)（模型卡标注 Apache-2.0）
- [audio.cpp](https://github.com/0xShug0/audio.cpp)（Apache-2.0）
- [Silero VAD](https://github.com/snakers4/silero-vad)

Qwen3-ASR 的 22 种中文方言、Hy-MT2 的 33 个语种及 5 种民汉/方言变体，均来自
对应模型卡的覆盖说明；实际准确率会随口音、噪声和领域术语变化。

补充说明（2026-12-24 级联研究）：
- TTS 输入会做保守的中英文日期、时间、百分比、单位、货币和常见缩写展开；数字
  保留阿拉伯数字，其他语言不改写，详见
  [级联方案升级结果](docs/cascade-upgrade-results-2026-12-24.md)。
- 默认已改为 VAD `fast` 与 MT 上下文 2（2026-12-24 起）；16 条短音频回归中 fast
  未见过度切分，约省 0.16s；MT 上下文在带术语表时约 +2.17 chrF、+160ms p50。
  如需更保守的停顿判定或最低单句延迟，可用 `SIMUL_VAD_PROFILE=balanced` 和
  `SIMUL_MT_CONTEXT_TURNS=0` 覆盖。

## 已知限制

- 同一时间只有 1 个活跃会话、1 人说话；多人可 **FIFO 排队轮流**（见
  [多人排队模式](docs/multi-user.md)），不支持同时说话/说话人分离/重叠语音；
  认证仍是共享 token，没有每用户账号和独立配额。
- 句子级同传，没有逐字流式字幕，也没有边识别边增量翻译；流式的是 TTS 音频。
- 级联模式目标语言只有 10 种，受本机 TTS 模型能力限制；端到端模式支持
  SeamlessStreaming 的 36 个语音目标，但没有源文字幕和可选择音色，中文方言仅支持
  粤语源语。端到端权重的 CC-BY-NC-4.0 许可仅适用于内部研究。
- 端到端模式的**日语目标在当前权重上不可用**：会输出 `<unk>`、重复词或混合语言；
  中译日请使用级联模式（同句实测级联可正确得到日文，端到端不行）。
- SimulS2ST-Omni 模式只支持中/英双向；不提供源语言自动识别、音色选择、仅字幕或源文字幕。
  模型在长静音/自条件历史下会复读，因此网关按 VAD 分段、每段独立开模型会话并发送
  EOS；连续说话超过 5.5 s 会被切段，段间不共享上下文。外放扬声器的声学回声仍可能
  被再次识别，建议使用耳机。24GB 单卡不能同时加载完整级联/Seamless 与 Simul；
  页面选择模式会自动切换并释放旧模型，但跨 profile 切换会重新加载页面（约 10–30 秒），
  当前会话需先停止。
- 方言识别不等于方言翻译和方言语音合成；非粤语方言通常先转成普通话文本再翻译。
- TTS 的 9 个音色母语分别是中文、英语、日语和韩语；法语、德语、西班牙语、意大利语、
  葡萄牙语和俄语使用可跨语言音色，可能带口音。
- CosyVoice3 模式：标准语言不含葡语；方言目标是“中文译文 + 方言语音”，不是方言
  书面翻译；音色克隆只取第一段源语音、只支持单说话人，首音约 1–1.6s；该 profile
  不加载 Seamless；克隆参考音频只在单次请求期间写入私有临时文件（目录 0700、文件
  0600），请求结束即删除；请确保已获说话人同意。详见
  [CosyVoice3 模式](docs/cosyvoice-mode.md)。
- 流式级联：实验模式，主要优化中英文；按标点/0.55s 稳定切分，译文可能较碎；没有
  稳定前缀重译/字幕修订；建议耳机避免 TTS 回采；Confucius4-R2T2 权重为 NetEase
  Model Use License；其他目标语言未系统验证。详见
  [流式级联模式](docs/cascade-stream-mode.md)。
- 浏览器必须支持 16 kHz `AudioContext` 和 `AudioWorklet`。不支持 `setSinkId` 的
  浏览器只能使用系统默认输出；不支持 Web Audio `MediaStream` 输出的浏览器会回退到
  整段 WAV 播放。
- 低延迟依赖外部 `audio.cpp` 服务的构建产物；如果它缺失或异常，会自动回退到较慢的
  Python Qwen3-TTS。
- 页面已移除全屏模糊/`backdrop-filter` 等重渲染效果，但 Chrome 若退化为软件渲染
  （GPU 进程带 `--use-gl=disabled`，占满一个 CPU 核），页面仍会卡顿；完全退出并
  重开 Chrome 可恢复硬件加速，检查 `chrome://gpu`。详见
  [SimulS2ST-Omni 模式](docs/simuls2st-mode.md)。
- 为了保留回退路径，Python Qwen3-TTS 和 audio.cpp TTS 会同时加载同一组权重，
  显存占用高于只运行一条 TTS 路径。
- 每段语音输入最多约 5.5 秒，超过会强制切段；这会影响长句的翻译完整性。
- 默认只绑定本机回环地址；共享 token + FIFO 排队面向小团队轮流使用，不是公网多租户
  服务（无每用户账号/配额/审计，也不支持同时说话）。

> 修复状态：P0/P1 已修复，P2 高价值项已处理；见
> [code-review-fixes-2026-12-24.md](code-review-fixes-2026-12-24.md)。

# 同传项目代码质量评审（2026-12-24）

范围：`app/`（Python 网关 + 4 个会话适配器 + 原生前端）、`tests/`、`scripts/`、`deploy/`、`systemd/`、`config/`、`docs/`。
不含第三方仓库 `audio.cpp` 与模型权重。评审方式：通读代码 + 运行测试 + 对关键路径做定向验证。
本次评审未修改任何源码。

## 总体结论

| 维度 | 评价 |
|---|---|
| 功能完整度与文档 | 9/10：五种模式、实测数据、限制说明都很扎实，文档与实现基本一致 |
| 架构设计 | 6/10：方向正确，但共性未下沉、模式信息多副本、控制面与数据面混在网关进程 |
| 代码组织/可维护性 | 6/10：会话层重复较多，`main.py` 偏大，同一语义在多处判断 |
| 正确性/健壮性 | 5.5/10：主链路可用，但边界、超时、恢复路径有若干缺口 |
| 并发与资源管理 | 5/10：单会话门闸有 TOCTOU，任务清理偶有悬挂风险 |
| 安全性 | 5/10：本机默认安全；按文档做远程部署时存在一个实质性认证缺口 |
| 可测试性 | 4.5/10：36 个测试全绿且很快，但网关/认证/主流水线几乎没有覆盖 |

总体：**这是一个完成度高、实验记录严谨的原型级工程；主要风险集中在“网关与部署层”，而不是模型与音频处理本身。**建议先补安全与网关集成测试，再做会话层收敛。

已验证：`.venv/bin/python -m pytest tests -q` → 36 passed（约 0.9 s）。

---

## 架构评审

### 结构概览

```
浏览器（app.js：全局 state + 统一 WSS 协议）
   │  start / audio(pcm) / stop  ↔  ready / source / translation / tts_start / pcm / tts_end
FastAPI 网关 main.py
   ├─ auth 中间件 / HTTP API / /api/config / /api/mode / WS 路由
   ├─ LiveSession ─────── VAD → 线程池 ASR(Qwen) → httpx MT → TTS(python|audiocpp|cosyvoice)
   ├─ CascadeStreamSession ─ curl 子进程 ⟶ audio.cpp 流式 ASR(SSE) → MT → 流式 TTS
   ├─ E2ESession ──────── Socket.IO ⟶ SeamlessStreaming
   └─ SimulSession ────── 二进制 WebSocket ⟶ SimulS2ST
模式切换：网关 → systemd-run → use_*_stack.sh → 停/启对应 profile 的 systemd 单元
```

整体思路是“统一浏览器协议 + 每个模式一个上游适配器 + 多进程隔离模型栈”。进程拆分的理由清楚
（`transformers` 版本冲突、24GB 显存约束），浏览器侧协议也在五种模式间保持一致，这是架构上
最合理的部分。主要问题集中在共性没有下沉、模式信息没有单一来源、部署控制逻辑进入了业务进程。

### 架构优点

- 进程边界与模型依赖冲突、显存约束相匹配，拆分有明确依据。
- 浏览器协议统一，异构上游（Socket.IO、二进制 WS、SSE、HTTP）被封在各自适配器内。
- 纯逻辑模块（`languages`、`cosyvoice_catalog`、`tts_text`、`vad`）不依赖 IO，边界清晰。
- 观测（会话、阶段延迟、首音、错误、GPU）在各层一致接入，`/api/health` 与 `/api/ready` 分离。
- 原生前端无构建链；回环绑定、离线运行、systemd 用户服务与使用场景匹配。

### 架构问题（按严重度）

**高 — 模式/能力/部署信息没有单一来源。**
同一份“模式”信息至少出现在五处：`MODE_PROFILE`/`MODE_SWITCH_SCRIPTS`（`app/main.py:91-104`）、
`/api/config` 的 modes 段（`app/main.py:698-714`）、WebSocket 五模式分支（`app/main.py:939-1308`）、
各 `use_*_stack.sh` 的单元列表、前端 `modeReady()`（`app/static/app.js:186-193`），外加 systemd
单元与文档。这不是单纯的重复：`/api/health`、`/api/config`、`mode_available()` 与 WS 入口各自
判断可用性，已经产出不一致（见 P1-3）；profile 切换更换网关进程、各网关单元环境契约不一致，
则产出认证缺口（见 P0-1）。

**高 — 网关进程同时承担数据面与控制面。**
`app/main.py` 共 1327 行：加载模型、创建 HTTP 客户端、注册路由、在五个模式的 WS 分支里实例化
会话，还通过 `systemd-run` 启停 systemd 单元（`app/main.py:787-873`）。业务进程直接管理系统
服务生命周期，使部署逻辑无法独立验证，也让任何模式相关改动都落进同一个大文件。

**高 — 四个会话类缺少公共基座。**
`LiveSession`、`CascadeStreamSession`、`E2ESession`、`SimulSession` 各自实现 `_send`/发送锁、
收包循环、`stop`/`ping`/`start` 处理和错误封装；`session.py` 与 `stream_session.py` 之间的
`_mt_context`、`_error_detail`、SSE 解析、流式 TTS 转发近乎逐行重复。还存在反向依赖：
`stream_session.py:28` 为 `StartConfig` 导入 `session.py`。共性职责没有中立位置。

**中 — 配置与能力检测在 import 期固化，缺少测试缝。**
环境变量、模型文件存在性、profile 常量都在模块导入时求值（`app/main.py:59-147`），
`auth.ACCESS_TOKEN` 也是模块级全局（`app/auth.py:13`）。结果是 `app.main` 很难在测试中加载或
注入替身，这直接对应"`main.py`、认证中间件、主流水线没有测试"的现状。

**中 — 上游接入策略不统一。**
流式 ASR 走 `curl` 子进程和管道（`app/stream_session.py:148-170`），其余上游分别走 `httpx`、
Socket.IO、`websockets`。进程生命周期、取消语义、错误可观测性和测试方式因此不一致。

**中 — 前端是单文件全局状态机，模式语义泄漏进客户端。**
`app/static/app.js` 2247 行，`state`、DOM 引用、模式判断、WebSocket、音频队列和流式调度都在
同一作用域。客户端必须知道"`tts_mode === "stream"` 才走流式 PCM"，而服务端在 `cosyvoice`
模式实际也发 PCM；这个语义泄漏正是 P1-2 静音问题的根源。

**中 — 前后端消息是没有契约的 dict 字面量。**
发送端和接收端各自手写同一套事件字段，没有共享类型或校验；字段语义漂移没有保护，例如
`app/stream_session.py:418` 把处理耗时填进了 `speech_ms`。

**低 — 单会话流水线按段串行。**
`LiveSession` 的一个 worker 依次等待 ASR→MT→TTS 完成（`app/session.py:106-128`），下一段的处理
要等上一段的 TTS 结束。单说话人场景可以接受，但存在队头阻塞；流式级联会话沿用了同样的串行
worker。

**低 — 外部依赖路径耦合运行环境。**
audio.cpp 二进制路径、流式 ASR 配置、模型目录都写死在 `app/main.py:77` 和 config 中。

**架构结论**：方向正确，但实现还没有形成统一的模块骨架。当前风险不是方向性错误，而是同一份
信息有多个副本、职责集中在大文件里；问题 1–3 与 P0-1、P1-3 是同一结构根因在不同层次的表现。

---

## P0（公网部署前必须修）

### P0-1 切换 profile 后，访问令牌认证会静默失效

- 部署文档只给 `simul-interpreter.service` 写了 `EnvironmentFile` drop-in（`docs/deployment.md:232-242`）。
- 另外三个网关单元没有任何环境文件/token：`systemd/simul-interpreter-simul-gateway.service`、`systemd/simul-interpreter-cosyvoice-gateway.service`、`systemd/simul-interpreter-stream-gateway.service`。
- 页面切换模式会启动 `use_*_stack.sh`，脚本启动对应的另一个网关（如 `scripts/use_simul_stack.sh:44-45`），且 `POST /api/mode` 只给临时单元传 `PATH`/`HOME`（`app/main.py:837-848`）。
- 认证仅在 `SIMUL_ACCESS_TOKEN` 存在时启用（`app/auth.py:13-19`）。

结果：远程按要求启用认证后，第一次从级联切到 Simul / CosyVoice / cascade-stream，8765 上换成的新网关就变成**无认证**，而 Caddy 仍在公网代理同一个域名。

修复：给所有 `simul-interpreter-*-gateway` 单元统一加 `EnvironmentFile=-%h/.config/simul-interpreter.env`（或一个共享 drop-in），并加一条验收：每个 profile 下未认证访问 `/api/health` 必须返回 401。建议在绑定非回环地址且未设置 token 时启动即告警/拒绝。

---

## P1（重要正确性或安全问题）

### P1-1 无 Origin 校验；登录接口无速率限制

- `/ws/stream` 先 `accept()` 再校验 cookie/header，且全程不校验 `Origin`（`app/main.py:939-948`、`app/auth.py:67-74`）。
- `/api/login` 无尝试次数、延迟、锁定或失败审计（`app/main.py:600-613`）。令牌比较本身是 timing-safe 的（`app/auth.py:45-48`），文档也生成 32 字节随机 token，但这不能替代限流。
- `SameSite=Strict` 已缓解绝大多数浏览器 CSRF，但 WebSocket 握手与反向代理场景应做纵深防御。

修复：按 `Host` 生成 Origin 白名单并校验握手；登录按 IP/全局令牌桶限流并记录失败（不记录 token）；`/logout` 改为只接受 POST。

### P1-2 CosyVoice 模式在浏览器里正常路径就会静音（流式播放器被暂停后不会恢复）

- CosyVoice 网关上报 `tts_mode: "cosyvoice"`（`app/main.py:1096`、`app/session.py:683`），但服务端实际发送的是 PCM 流（`app/session.py:587-607`）。
- 启动会话时，只要 `ttsMode !== "stream"` 就会调用 `suspendStreamPlayer()`（`app/static/app.js:2064-2066`）。该函数会 `pause()` 隐藏的 `<audio>` 元素并挂起 AudioContext（`:1447-1457`）。
- 之后 PCM 到达，`scheduleStreamChunk()` 只调用 `sp.ctx.resume()`，从不恢复 `<audio>` 的播放（`:1511-1512`）；`<audio>` 的 `srcObject` 正是 MediaStreamDestination 的出口（`:1400-1414`）。结果是音频图在跑，但出口元素一直 paused，**没有声音**。

另外，即使不走上面的暂停路径，若 `prepareStreamPlayer()` 失败也只 `console.warn` 后继续（`:2034-2043`），而必需检查只覆盖 `state.ttsMode === "stream"`（`:2061-2063`）；`scheduleStreamChunk()` 在没有 streamPlayer 时静默返回（`:1485-1488`），同样得到“有字幕、无声音、无报错”。

注：`docs/cosyvoice-mode.md:127-133` 的页面验证只检查了 UI 状态和跨 profile 切换；音频验证是绕过浏览器的 WebSocket 端到端测试，因此这个前端缺陷没有被覆盖。

修复：把“会流式送 PCM 的模式”作为统一属性（服务端在 ready 里显式下发，或前端按 `tts_mode ∈ {stream, cosyvoice}` 判断）；启动时不暂停这个播放器；`scheduleStreamChunk()` 在恢复 context 的同时确保 `<audio>` 处于播放状态；初始化失败应报错并阻止启动。建议加一个浏览器回归：首个 `pcm` 之后断言音频元素未 paused、context 为 running。

### P1-3 就绪判定、模式能力和 WebSocket 校验三套逻辑不一致

- `/api/health` 的 `ready` 直接并入不区分 profile 的 `simul_available()`（`app/main.py:652`），可能在高 profile 处于切换/残留状态时误报就绪。
- `/api/config` 的 `modes.*.available` 受 profile 约束（`app/main.py:700-714`），但 WebSocket 的 cascade 分支只检查 `engine.ready`（`app/main.py:1207`），cosyvoice/cascade-stream 却检查 `mode_available()`（`app/main.py:1057`、`1139`）。同样在 CosyVoice profile 下，前端 `modeReady()` 对 cascade 退回 `modelReady()`，只看 engine/MT（`app/static/app.js:186-193`）。

结果：UI 可能显示“就绪”并允许开始，而服务端配置说该模式不可用；或反过来，一个 profile 能启动其他 profile 的会话。建议把“模式是否可启动”收敛成服务端一个函数/一个字段，前端只读配置，WebSocket 只调用同一个函数。

### P1-4 单会话门闸存在检查与获取之间的竞态；模式切换期间不阻止新会话

- `if gate.locked(): reject` 后 `await gate.acquire()`（`app/main.py:949-960`）。两个并发连接可能都通过检查，第二个不会收到 1013，而是在第一个会话结束后被放行并悄悄开始。
- `switch_mode` 只检查一次锁（`app/main.py:804-818`），切换期间新 WebSocket 仍可开始会话，随后进程被替换。

修复：把检查+获取做成无等待的原子操作（例如 `gate.acquire_nowait()`，失败返回 409/1013）；维护一个 `switching` 标志并在 WS 入口拒绝新会话。

### P1-5 克隆参考音频长期留在共享 `/tmp`，且与 README 表述矛盾

- 参考音频按内容哈希缓存到 `/tmp/simul-cosyvoice-prompts`，目录默认权限创建、文件按进程 umask 写入（通常 0644），无过期/清理（`app/cosyvoice_server.py:55-58, 101-111`）。
- README 写“克隆参考音频仅用于本会话”（`README.md:453`），模式文档承认有 `/tmp` 缓存。

这是可识别声音的留存，属于隐私问题。修复：改为 per-run `mkdtemp` 或放在 `0700` 的私有目录、文件 `0600`，会话结束/启动时清理；同时修正文档。

### P1-6 cascade-stream 的 `speech_ms` 语义错误

`app/stream_session.py:418` 把“从本次提交处理开始到现在”的耗时填进了 `speech_ms`（约 0–1 ms），而前端把它作为“语音时长”展示（`app/static/app.js:1215`）。级联路径填的是真实音频时长（`app/session.py:213`）。修复：按已提交文本对应的音频时长/分片时长统计后发送，或干脆不下发该字段。

### P1-7 前端音频队列的异常路径会丢弃所有排队译文并泄漏资源

- `playNextAudio()` 任何一次 `play()` 失败都会清空整个队列（`app/static/app.js:1356-1362`），且未 dispose 剩余条目（对象 URL 未 revoke），与正常的 `stopAudioQueue()`（`app/static/app.js:1541-1543`）不一致。
- `onerror` 已经挂在每个排队条目上；若在它成为当前项前触发，`finishCurrentAudio()` 会提前返回，留下坏条目，之后触发上面的清空。

修复：只丢弃并 dispose 失败的那一项，继续下一项；清空队列时统一走 dispose/revoke。

### P1-8 PCM 奇数长度分块会丢字节

- 前端 `Math.floor(bytes.byteLength / 2)` 直接丢弃尾部奇数长度字节，且跨消息没有 carry-over（`app/static/app.js:1495-1497`）。
- CosyVoice 端用 `response.aiter_bytes()` 转发任意 HTTP 分块（`app/session.py:587-603`），不保证按采样对齐。

结果：每次边界丢一个字节，产生爆音/不连续。修复：按 entry id 缓存 1 字节余量拼到下一块，或服务端按 2 字节对齐转发。

### P1-9 TTS 规范化存在可触发的崩溃和错误改写

- 英文日期正则不校验月份范围，`normalize("2026-99-99", "en")` 会在 `months[99]` 抛 `IndexError`（`app/tts_text.py:69-73`）；中文路径也会把非法日期原样改写成“2026年13月45日”（`:47-51`）。
- `€`/`£` 正则漏了千分位逗号，`"€1,234.50"` 会变成 `"1 euros,234.50"`（`:83-85`）。
- Markdown 标题处理在换行折叠之后，`"a\n# b"` 的标题不会被去掉（`:100-107`）。

修复：校验 1–12/1–31（或非法即跳过）；货币正则复用同一模式；先处理行首语法再折叠空白；补回归测试。

### P1-10 MT 请求缺少输入上限和硬超时；模型加载与健康语义不统一

- `TranslateRequest.text` 只有 `min_length` 没有 `max_length`（`app/mt_server.py:44-49`）。
- 推理在进程级锁内同步执行、无法取消（`:224-225`、`:331-335`）；网关 120 s 放弃后，锁可能仍被占着（`app/main.py:497-500`）。
- transformers 后端 `load()` 不捕获异常（`:149-166`），坏模型会 systemd 反复重启；Ollama 后端失败时保持运行但 `info()` 不暴露错误原因（`:242-256`、`:277-288`）。

修复：为文本/语言字段加上限与 token 预算；加每请求截止时间（或把生成放进可终止的 worker）；加载失败记录错误并反映到 `/health`。

---

## P2（维护性、可复现性与工程化）

1. **会话协议重复**：`session.py`/`stream_session.py`/`e2e_session.py`/`simul_session.py` 各自实现发送锁、`_send`、`_status`、主收包循环、`stop/start/ping` 处理和错误封装；`_error_detail`、`_mt_context`、SSE 解析和 TTS 流式转发在 `session.py` 与 `stream_session.py` 间近乎复制。建议抽一个 `BaseSession`（发送/收包/生命周期）和共享的 MT/TTS 客户端。
2. **`main.py` 1327 行且模式判断分散**：`/api/config`、`/api/health`、`mode_available()`、`/ws/stream` 各自维护五模式分支。P1-3 就是这种漂移的结果。建议用一个模式注册表（能力、profile、启动方式、健康检查、会话工厂）。
3. **语言元数据多头维护**：`SOURCE_CODES`/`TARGET_CODES`/`TARGET_LABELS` 与 `LANGUAGES` 重复；ASR 方言列表和 CosyVoice 方言列表手工维护。建议由元数据推导并加导入期不变量断言。
4. **无 CI、无 lint/类型检查、无前端测试**：仓库没有 `pyproject.toml`/配置，也没有格式化、静态检查、类型检查。建议至少加 ruff + mypy（或 pyright）+ 把 pytest 挂到 CI；前端加一个最小的模式/协议单测。
5. **测试盲区**：`app/main.py`（认证中间件、登录、cookie 属性、`/api/ready`、模式切换、WebSocket 门闸）、`app/vad.py`、`app/session.py` 主流程、`app/engine.py` 均无直接测试。现有 36 个测试集中在纯函数与两个协议适配器，质量不错但覆盖不到最易出问题的网关层。建议先补：TestClient 的认证开/关、登录成功失败、401/匿名 ready、WS 未授权与单会话门闸；VAD 分段/最大长度/停止 flush；LiveSession 用 fake engine/MT/TTS 跑通 ASR→MT→TTS、失败继续、mt 重试。
6. **`install_envs.sh` 不可从干净机器复现**：没有安装 `modelscope`（`download_models.py` 需要它，`scripts/download_models.py:6`），`.venv-mt` 不装 transformers、依赖系统 site-packages（`scripts/install_envs.sh:29-45`），其余依赖基本未固定版本。
7. **模型供应链**：`snapshot_download` 不固定 revision（`scripts/download_models.py:48-51`），MT 后端 `trust_remote_code=True`（`app/mt_server.py:154-162`）。建议固定 revision + 校验文件哈希，并审查远程代码。
8. **硬编码路径**（**2026-12-25 已修**：stream 配置改为相对路径；`scripts/research/*.py` 改为 env/默认；仍可用 `SIMUL_STREAM_ASR_CONFIG`/`SIMUL_AUDIOCPP_BIN` 覆盖；见 [REPRODUCING.md](../REPRODUCING.md)）：原 `config/audiocpp-stream-asr.json` 里是 `/home/zhouchenghao/...`；`app/main.py:77` 硬编码 audio.cpp 二进制路径（README 称 TTS 配置用相对路径便于迁移，流式 ASR 配置却是绝对路径）。建议改为环境变量/模板。
9. **profile 脚本状态不一致**：`stop_services.sh` 没有停 `simul-interpreter-seamless.service`；`use_cosyvoice_stack.sh --enable` 没有禁用 stream 两个单元，可能与 stream profile 同时 enable。建议所有脚本从同一张 profile→units 表生成。
10. **脚本健壮性细节**：`use_simul_stack.sh` 轮询需要认证的 `/api/config`（认证开启后永远 401，最后仍打印成功）；其余 `use_*` 超时也不返回非零。`acceptance_check.sh` 用固定 `/tmp` 文件名，并把 token 放进 curl argv（`scripts/acceptance_check.sh:8-11,56,86`）。
11. **README 与实现漂移**：README 说 `/metrics` 包含“回退”指标，`app/metrics.py` 中没有 fallback 计数器。
12. **前端细节**：`fetch` 均无超时/取消（`app/static/app.js:898,1065,1598`）；启动中无法取消权限等待；`setSinkId` 失败不修正选中的输出设备（`:1281-1315`）；E2E 关闭了 `echoCancellation`（`:1670`）却没有耳机提示；转写记录无上限且每 100 ms 全量扫描；存在少量死状态（`hasSource`/`hasTranslation`/`currentSpeakingId`）。
13. **e2e 文本拼接**：E2E 固定用空格拼接翻译分片（`app/e2e_session.py:108`），中文目标会出现多余空格；Simul 适配器已经按目标语言处理（`app/simul_session.py:112-125`），可复用同一策略。
14. **非 ASCII token 会导致 500**：`hmac.compare_digest(str, str)` 对非 ASCII 会抛 `TypeError`（`app/auth.py:45-48`），改为按 bytes 比较即可。

---

## 做得好的地方

- **文档与实测诚实且可复核**：延迟、精度、显存、失败案例、已知限制都有记录和原始数据，这在个人项目中少见。
- **音频链路设计清晰**：VAD 预卷/尾部裁剪、最大片段、流式 ASR 的稳定前缀提交、E2E 的 200 ms 合帧等都有明确理由和注释。
- **错误隔离到位**：会话 worker 按段落捕获异常并保持会话；TTS/MT 失败有用户可见错误事件；MT 控制 token 清洗有针对量化模型的专门处理。
- **认证基础正确**：HMAC 签名会话、HttpOnly/Strict/Secure cookie、timing-safe 比较、cookie 与 Bearer 双通道。
- **前端安全性好**：所有模型/服务端文本都用 `textContent`/DOM API；`innerHTML` 只用于静态常量，未发现 XSS 面。
- **资源清理正常路径完整**：对象 URL、音轨、AudioContext、worklet、WebSocket 处理器在停止/失败时都有释放。
- **测试快且确定**：36 个测试无网络、无模型依赖，约 1 秒，mock 方式合理。

## 建议修复顺序

1. P0-1（所有网关统一加载 token）+ P1-1（Origin/限流）。
2. P1-2（CosyVoice 静音，功能级缺陷）+ 补 `main.py` 认证/门闸的集成测试；这两项一起做收益最大。
3. P1-3/P1-4（模式能力与并发收口）。
4. P1-6～P1-9（数据正确性修复，成本低）。
5. P1-5/P1-10（隐私与输入上限）。
6. P2 的结构性整理：先抽会话基类与模式注册表，再加 CI/lint，最后补安装与模型固定。

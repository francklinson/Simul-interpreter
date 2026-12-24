# 代码评审修复记录（2026-12-24）

对应评审：[code-review-2026-12-24.md](code-review-2026-12-24.md)。本轮修复了全部
**P0 与 P1**，并处理了高价值 P2；结构性 P2 明确列为后续工作。

测试：`.venv/bin/python -m unittest discover -s tests` → **52 passed**（原 36 个）。
验收：`./scripts/acceptance_check.sh` 在四个 profile（cascade / simul / cosyvoice /
cascade-stream）均通过；其中启用临时 `SIMUL_ACCESS_TOKEN` 时，四个 profile 均验证
未认证 `/api/health` = 401、`/api/ready` 匿名 200、认证后 200、跨 profile 切换认证
不丢失。测试后已移除临时 token，当前为无认证的本机 `cascade-stream` profile。

## P0

| 项 | 状态 | 修复与证据 |
|---|---|---|
| P0-1 切 profile 后认证失效 | 已修复 | 四个网关单元（`simul-interpreter.service`、`simul-interpreter-simul-gateway.service`、`simul-interpreter-cosyvoice-gateway.service`、`simul-interpreter-stream-gateway.service`）均加 `EnvironmentFile=-%h/.config/simul-interpreter.env`；新增 `deploy/simul-interpreter.env.example`；`use_*` 脚本读取同一 env；非回环 `SIMUL_HOST` 无 token 时启动拒绝（`main()` 返回 2，已实测）。上表验收在四个 profile 均通过。 |

## P1

| 项 | 状态 | 修复与证据 |
|---|---|---|
| P1-1 Origin/限流/logout | 已修复 | `/ws/stream` 在 `accept()` 前校验 Origin 与认证；Origin 默认同源、`SIMUL_ALLOWED_ORIGINS` 可加白名单；无 Origin 的 CLI 客户端允许。登录失败限流（IP 默认 5 次/60s、全局 30 次/60s，429+`Retry-After`），失败日志只记 IP；`/logout` 改为 POST-only（GET 405，POST 303；`/api/logout` 保留）。实测：无 cookie/错 Origin 的 WS 返回 HTTP 403；正确 Origin+cookie 返回 101。测试见 `tests/test_auth.py`、`tests/test_gateway_security.py`。 |
| P1-2 CosyVoice 静音 | 已修复 | 会送 PCM 的会话 `ready` 显式下发 `pcm_stream: true`（CosyVoice/stream/E2E/Simul）；前端 `pcmStreamMode()` 优先读该字段，CosyVoice 启动不再 `suspendStreamPlayer()`；`scheduleStreamChunk()` 恢复 AudioContext 同时确保隐藏 `<audio>` 播放；`prepareStreamPlayer()` 失败对 PCM 模式改为报错阻止启动；无 streamPlayer 时不再静默返回。CDP 回归：先 `suspendStreamPlayer()` 再送 PCM，`<audio>.paused=false`、AudioContext=`running`；CosyVoice WS `ready` 含 `pcm_stream: true`。 |
| P1-3 就绪/模式/WS 不一致 | 已修复 | `/api/health` 的 `simul` 与 `ready` 按当前 profile；WS 入口统一调用 `mode_available(mode)`，再进入各分支；前端 `modeReady()` 直接读服务端 `modes.<mode>.available`（不再按 engine/MT 推导）。实测 stream profile 下 WS 请求 cascade/cosyvoice/e2e 均返回“不支持或未就绪”。 |
| P1-4 门闸竞态/切换期间 | 已修复 | 新增 `app/gate.py: SessionGate`，`try_acquire()`/`begin_switch()` 为同步原子操作；`/api/mode` 用 `begin_switch()`，切换成功保留 switching 状态让旧网关拒绝新会话；WS 在会话/切换中拒绝 1013/错误。实测：会话中第二个 WS 收到 1013、`POST /api/mode` 返回 409；停止后同 profile 模式调用 200。单测见 `tests/test_session_gate.py`。 |
| P1-5 克隆音频留存 | 已修复 | CosyVoice 服务不再把 prompt 按 hash 缓存在共享 `/tmp`；每次请求在私有 `0700` 临时目录写 `0600` 文件，合成结束/异常/断开即 unlink，服务退出清理目录。实测：请求期间文件 `0600`、目录 `0700`；请求结束后文件数为 0。文档已更新。 |
| P1-6 stream `speech_ms` | 已修复 | 删除 `cascade-stream` 的 `source` 事件中错误的 `speech_ms`（不再伪装成语音时长）；前端 `updateMeta` 对缺失字段已兼容。 |
| P1-7 音频队列错误丢弃所有条目 | 已修复 | `playNextAudio()` 播放失败只 dispose 当前项并继续下一项；新增 `failAudioItem()` 处理当前/排队项的 `onerror`，排队项从队列移除并 revoke URL；不再清空整个队列。 |
| P1-8 PCM 奇数分块 | 已修复 | 服务端 CosyVoice 转发按 2 字节对齐并保留余量；前端按 entry id 维护 1 字节 carry 拼到下一块，并改为逐字节解码避免对齐问题；`tts_end`/停止/重置清空。CDP 验证 3 字节+1 字节分块：carry 1→0、两次均调度成功。 |
| P1-9 TTS 规范化 | 已修复 | 中英文日期校验实际日历日期（非法原样保留，不再 `IndexError` 或错误改写）；时间校验 0–23/0–59；€/£/¥ 与 $ 共用千分位正则；Markdown 行首标题在空白折叠前处理。回归见 `tests/test_text_pipeline.py`。 |
| P1-10 MT 输入上限/超时/健康 | 已修复 | `TranslateRequest` 文本上限默认 8000、语言字段/上下文/术语上限；语言代码校验；Ollama 请求超时（默认 60s）→ 504；transformers 用逐 token `StoppingCriteria` 截止时间 → 504；加载异常捕获并写入 `/health.error`（transformers/Ollama），不再因坏模型反复崩溃；`SIMUL_MT_MAX_CHARS`/`SIMUL_MT_TIMEOUT_SECONDS`/`SIMUL_MT_MAX_NEW_TOKENS` 可配。实测无效语言 400、超长 422、正常翻译通过。测试见 `tests/test_mt_validation.py`。 |

## P2 已处理

- **P2-9**：`stop_services.sh` 增加 seamless（`simul-interpreter-seamless.service`）；`use_cosyvoice_stack.sh --enable` 会禁用 stream 两个单元。
- **P2-10**：`scripts/lib_env.sh` 统一加载 env；`use_*_stack.sh` 轮询带认证并在超时后 `exit 1`；`use_simul_stack.sh` 改轮询匿名 `/api/ready`；`acceptance_check.sh` 使用 `mktemp -d`、curl 配置文件（token 不进入 argv）、断言未认证 `/api/health` 401。
- **P2-11**：README 去掉不存在的“回退”指标描述。
- **P2-13**：E2E 中文/日文/韩文目标分片不再插入空格；测试覆盖中文。
- **P2-14**：`verify_token`/`verify_session` 按 bytes 比较，非 ASCII token 不再 500；测试覆盖。
- **P2-8（部分）**：`SIMUL_AUDIOCPP_BIN`、`SIMUL_STREAM_ASR_CONFIG` 可覆盖；`config/audiocpp-stream-asr.json` 的权重路径仍是绝对路径（部署时需按机器修改）。
- **P2-5（部分）**：新增认证/登录限流/logout、WS Origin 辅助、会话门闸、MT 校验、TTS 规范化、E2E 拼接测试；网关 WS 门闸已做实时验证。未补 VAD 分段与 `LiveSession` fake 端到端单测。

## 仍待后续（结构性 P2）

- P2-1 抽会话基类/共享 MT/TTS 客户端；P2-2 模式注册表收口 `main.py`；P2-3 语言元数据单一来源；
- P2-4 CI + ruff/mypy + 前端单测；
- P2-6 `install_envs.sh` 可复现性、P2-7 模型 revision/哈希与 `trust_remote_code` 审查；
- P2-12 前端 fetch 超时/取消、`setSinkId` 失败回选、E2E 耳机提示、转写记录上限等。

这些不影响本轮 P0/P1 的修复结论，建议作为下一阶段工程化工作。

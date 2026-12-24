# 多人轮流用：FIFO 排队模式（2026-12-25）

当前版本已支持**多人轮流使用**：同一时间仍然只有 **1 个活跃同传会话**（单卡 24GB 下
这是有意的约束），其他用户通过 WebSocket 进入 FIFO 等待队列；当前用户停止或断开后，
队首自动获得会话并开始。**这不是多人同时说话的真并发**，真并发方案见
[性能分析](#与真并发的边界)。

## 使用方式

1. 多人用同一个访问令牌登录（认证仍为共享 token；每人 token/账号尚未实现）。
2. A 开始同传；B、C 再点「开始同传」时不会报错，而是显示：
   - 右上角状态「排队中」；
   - 主按钮变为「取消排队」；
   - 提示「排队中：前面还有 N 人…」/「即将轮到您，请准备…」；
   - 麦克风未开启（排队期间不申请/不占用麦克风，轮到时才请求权限）。
3. A 点击「停止同传」或关闭标签页后，B 自动收到 `ready`，开始请求麦克风并采集；
   B 停止后轮到 C。
4. 队列位置变化会推送给等待者（有人取消/断开后，后面的人前移）。
5. 排队中点击「取消排队」会关闭连接并移出队列，不留下活跃会话。

## 行为与限制

| 项 | 行为 |
|---|---|
| 活跃会话 | 始终只有 1 个；`SESSIONS_ACTIVE` 仍为 0/1 |
| 队列顺序 | FIFO；每次释放会话后自动提升队首 |
| 队列上限 | `SIMUL_QUEUE_MAX`（默认 **8**）；满时返回错误「排队人数已达上限」，不占用连接 |
| 等待超时 | `SIMUL_QUEUE_TIMEOUT_SECONDS`（默认 **900s**）；超时发 error 并关闭 |
| 单次会话上限 | `SIMUL_MAX_SESSION_SECONDS`（默认 **0=不限**）；建议多人轮流时设 `600`，到时发 error 并自动结束，轮到下一位 |
| 模式 | 排队期间固定使用当前 profile/mode；有活跃会话或排队用户时 `POST /api/mode` 返回 409，**不允许切 profile** |
| 取消/断开 | 主动取消或连接断开都会移出队列；当前会话断开也会释放并提升下一位 |
| 前端 | 排队时按钮「取消排队」、状态「排队中」、麦克风「排队中」；轮到时自动进入正常采集/同传 |
| 协议 | `queued`（position/ahead/queue_size/max_queue/timeout_seconds）、`cancelled`、原有 `ready`/`error` |
| 观测 | `/api/health` 新增 `queue: {waiting, max, timeout_seconds, max_session_seconds}`；指标 `simul_queue_depth`、`simul_queue_wait_seconds` |
| 认证 | 仍为共享 `SIMUL_ACCESS_TOKEN`；没有每用户账号/独立配额/审计。多人共用时都能看到同一页面和队列；如需每人独立 token/限额，需要后续扩展 |

### 不在本轮范围

- **多人同时说话**：服务层 `AppEngine._lock`、MT `_lock`、CosyVoice `VAULT_LOCK` 仍是
  串行的；audio.cpp ASR/TTS 多路并发未压测；24GB 下 cascade 只剩约 5GB 余量。
- 排队持久化（网关重启后队列清空）、队列优先级/公平配额、按用户显示名字、按模式的
  多队列、每人独立 token。
- 排队期间切 profile（会 409；需要等队列清空）。

## 配置

```bash
# 典型多人轮流部署（写在 ~/.config/simul-interpreter.env）
SIMUL_QUEUE_MAX=8
SIMUL_QUEUE_TIMEOUT_SECONDS=900
SIMUL_MAX_SESSION_SECONDS=600   # 可选：单次最多 10 分钟，避免一人长期占用
```

其他：`SIMUL_SWITCH_TIMEOUT_SECONDS=30`（旧网关切换状态自动过期，见部署文档）。
队列状态只存在于当前网关进程内；切换 profile/重启服务会清空队列。

## 验证记录（2026-12-25）

- 单测：`tests/test_session_gate.py` 新增 FIFO 顺序/提升、取消后位置更新、容量与切换
  阻塞、切换期间拒绝入队；全量 **64 tests** 通过。
- 实机 WS（3 个客户端）：A active；B 排队 position=1、C position=2；
  `/api/health.queue.waiting=2`；此时 `POST /api/mode` 返回 409「同传会话或排队用户」；
  B 发送 stop → `cancelled`，C 收到 position=1 更新；A 停止 → C 收到 `ready`；C 停止 →
  `done`；结束后 `queue.waiting=0`。
- 实机限流/边界（临时网关 `SIMUL_QUEUE_MAX=2`、`SIMUL_QUEUE_TIMEOUT_SECONDS=3`、
  `SIMUL_MAX_SESSION_SECONDS=4`）：第 3 位排队被「排队人数已达上限」拒绝；B 等待 3s
  超时收到 error；A 到 4s 收到「单次会话已达到 4 秒上限」并自动结束；最终队列归零。
- 浏览器（Playwright + 假麦克风，`scripts/frontend_queue_smoke.py`）：A active；B 点击
  开始 → 显示「排队中/取消排队」、`queue=1`、麦克风未开；B 取消 → 回到 idle；B 再排队；
  A 停止 → B 自动变为 active（「停止同传」「正在采集」）；B 停止 → idle；无 console/
  page errors。`FRONTEND_QUEUE_SMOKE_OK`。
- 原有 `scripts/acceptance_check.sh`、CI 检查继续通过。

## 与真并发的边界

排队模式不需要放开模型服务锁，风险低、可在当前 24GB 机器上稳定工作。若需要 2–4 人
**同时**说话，需要另做：有界并发（优先 stream profile）、MT/Ollama 并行、audio.cpp
ASR/TTS 多路压测、每用户会话/配额、固定 profile 等；当前未实现，见性能分析建议。

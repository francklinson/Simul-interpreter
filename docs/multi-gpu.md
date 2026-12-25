# 多卡弹性门户（P1）

> 状态：**P1 已实现并在单卡 RTX 3090 上实测**；3 卡/8 卡调度逻辑由单元测试和模拟 GPU 池验证，
> **尚未在真实 8×4090 / 3 卡服务器上验收**。传统单卡 profile 切换路径（`use_*_stack.sh`）
> 与五模式行为保持不变。
>
> 2026-12-25 增补：**管理面板/状态 API、调度事件与统计、TTL 剩余显示、手动预加载/卸载、
> 每用户 token/会话配额与公平排队**（见 §5.5、§6）；**P2 共享推理层 + 同卡共置**
> （`SIMUL_SHARED_INFRA=1`，见 §5.6）与**页面模式说明/后端图示**（见 §6.4）。
> 更细粒度的 worker 池、每模式副本/并发仍未实现。

目标：在 8×4090（或只允许使用其中 3 张卡）的服务器上，让五种模式**同时出现在一个页面里**，
按需在可用 GPU 上启动，显存不足时驱逐空闲模式，闲时自动卸载；不再要求用户切 profile、
等页面重载。核心是 **GPU 池 + bundle 租约 + 压力驱逐 + 空闲 TTL + 每模式队列**。

## 1. 它解决什么

| 单卡 profile 切换（传统路径） | 多卡门户 P1（本页） |
|---|---|
| 一个 8765 网关只有一个 profile；切模式停旧栈、启新栈、页面重载（6–20s） | 一个 8765 门户；五种模式同一页面，切模式不重载 |
| 同一时间只能加载一个模式 | 每个可用 GPU 可运行一个模式 bundle；不同模式可同时服务 |
| 无闲时回收；整栈一直占显存 | 无 active/排队需求超过 TTL 自动卸载；新请求放不下时压力驱逐空闲 bundle |
| 24GB 单卡只能放一个栈 | 8 卡可同时热 4 个 bundle；3 卡可热 3 个 bundle，第 4 个等待/驱逐 |

**P1 的粒度是 bundle**：每个模式（级联/Seamless 共用一套、stream、cosy、simul）是一套**自包含**的
bundle（自带 gateway、Ollama、MT、TTS/ASR 等），绑定一张 GPU。一个 GPU 只放一个 bundle。
这样可以用现有 profile 后端而不改模型服务锁；代价是每个 bundle 自带一份 Ollama/MT/TTS，
比"共享 MT/TTS"多用显存（见 §8 资源账本与 P2）。

## 2. 架构

```mermaid
flowchart LR
    B["浏览器<br/>同一页面 / 五种模式 / 队列 / loading"] --> P["Portal 8765<br/>auth / config / mode / preview / WS 代理 / 队列"]
    P --> S["BundleScheduler<br/>允许 GPU 池 / 租约 / LRU 压力驱逐 / TTL / 等待队列"]
    S --> C["cascade bundle<br/>cascade + e2e"]
    S --> T["stream bundle<br/>cascade-stream"]
    S --> Y["cosy bundle<br/>cosyvoice"]
    S --> M["simul bundle<br/>simul"]
    C --> G0["GPU A"]
    T --> G1["GPU B"]
    Y --> G2["GPU C"]
    M --> G3["GPU D"]
    C --> L["logs/multi-gpu/<bundle>-<service>.log"]
```

- **Portal**（`app/portal.py`）：保留原前端、鉴权、cookie、登录限流、Origin 校验、队列协议、
  PCM 流式播放；`/api/config` 把五种模式都标为可冷启动；`/api/mode` 只做**预热点**（`switched:false`，
  页面不重载）；`/api/preview` 代理到级联 bundle；`/ws/stream` 先做每 bundle 队列，再向
  scheduler 申请 lease，随后把 WebSocket 透传到该 bundle 的 gateway。
- **Scheduler**（`app/multi_gpu/scheduler.py`）：纯状态机（不依赖 FastAPI/进程），
  负责 GPU 池、lease/refcount、IDLE TTL、压力驱逐、每 bundle 等待、动态允许卡。
- **Runtime**（`app/multi_gpu/runtime.py`）：真正启动/停止 bundle 进程，按序等待
  Ollama→MT→TTS/ASR→Seamless/Cosy/Simul→gateway 健康；所有进程用 `CUDA_VISIBLE_DEVICES`
  绑卡，端口全部 `127.0.0.1`。
- **Specs**（`app/multi_gpu/specs.py`）：bundle 端口、服务集合、显存预算、TTL、模式映射、
  GPU 池解析；启动时校验端口不冲突且不碰旧栈端口。

## 3. Bundle、端口与显存

| bundle | 模式 | 服务（按启动顺序） | 端口（gateway / 其他） | 显存预算 | TTL 默认 |
|---|---|---|---|---|---:|---:|
| cascade | cascade、e2e | ollama → mt → audiocpp → seamless → gateway | 8861 / 8881、8871、8891、8898 | 21.5GB | 600s |
| stream | cascade-stream | ollama → mt → audiocpp → stream_asr → gateway | 8862 / 8882、8872、8892、8894 | 14GB | 600s |
| cosy | cosyvoice | ollama → mt → cosyvoice → gateway | 8863 / 8883、8873、8895 | 15.5GB | 600s |
| simul | simul | simul → gateway | 8864 / 8896 | 16.5GB | 600s |

- 端口范围与旧栈（8765/8002/11434/8093/8094/8095/8000/8766）完全分离，可同时保留旧安装。
- 每个 bundle 自带一个**用户级 Ollama**（`ollama serve`，独立端口、`CUDA_VISIBLE_DEVICES=<gpu>`），
  模型存储 `~/.local/share/simul-multi-gpu/ollama`（首次自动从本地 GGUF 导入；本机已有导入）。
- bundle 日志：`logs/multi-gpu/<bundle>-<service>.log`；portal 日志：`journalctl --user -u simul-interpreter-portal`。
- 显存预算可在 env 覆盖：`SIMUL_CASCADE_MEMORY_MB`、`SIMUL_STREAM_MEMORY_MB`、
  `SIMUL_COSY_MEMORY_MB`、`SIMUL_SIMUL_MEMORY_MB`；scheduler 只把 bundle 放到总显存 ≥ 预算的卡上
  （默认未知卡按 24576MB 估算；每卡预留约 2GB 余量）。

## 4. GPU 池：允许列表与动态变化

允许卡不假设 `0..7`，也不要求连续：

- **`SIMUL_GPU_POOL=0,2,5`**：显式允许列表；
- **`SIMUL_GPU_POOL_FILE=/path/gpus.txt`**：文件内容为逗号分隔 GPU 编号；scheduler 在每次
  acquire / reaper tick（默认 5s）重新读取，**无需重启 portal**；
  - 空文件 = 暂时不允许任何卡（`/api/ready` 返回 503，空闲 bundle 被卸载）；
  - 文件缺失时回退 `SIMUL_GPU_POOL`/初始探测；两者都没有时自动探测 `nvidia-smi` 全部卡；
- 允许列表变化时：
  - 被移除卡上的**空闲** bundle 立即 `gpu_removed` 停止；
  - 有活跃会话的 bundle **不会被强杀**：等最后一个 lease 释放后停止（drain）；
  - 新加入的卡在下一次 acquire / prewarm 时可用；
  - 新请求不会分配到不在允许列表的卡。
- `/api/ready` 要求"有支持的模式且允许列表非空"；排队/加载中不会让 ready 变 false。

**3 卡/8 卡的容量直觉**（P1 粗粒度，一卡一 bundle）：

- 3 张卡：最多 3 套热 bundle；第 4 套请求时，若存在空闲 bundle 则压力驱逐它并加载；若 3 套都有
  active/排队，则请求等待直到有人结束或超时。**不能**在 P1 下把 4 套都常驻 3 卡。
- 8 张卡：4 套可同时热；剩余 4 张在 P1 不自动做副本/并发（P2/P3 范围）。
- 只有 3 卡又要求"任意模式随时秒开"：要么接受从未使用模式的冷启动（约 6–20s，见 §7），
  要么走 P2 的细粒度共享/共置（未实现）。

## 5. 调度语义（租约、驱逐、TTL、队列）

### 5.1 租约与状态

- bundle 状态：`stopped → loading → ready → stopping → stopped`，启动失败进入 `failed`（下一次请求会重试一次）。
- 会话开始 `acquire(bundle)` 得到 lease（refcount+1），结束/断开 release；空闲 TTL 只在
  `refcount == 0` 且 `demand == 0` 时计时。
- `demand` = 该 bundle 的排队人数 + 是否有活跃会话（由 portal 在 gate 变化时同步），用于保护
  "已有用户排队/正在加载"的 bundle，避免被另一个模式驱逐。
- 同一 bundle 内仍是一个活跃会话 + FIFO 排队；**不同 bundle 可同时活跃**（受 GPU 数量限制）。

### 5.2 压力驱逐（先于 TTL）

新 bundle 需要 GPU 且卡都被占用时：

1. 选**空闲**（refcount=0、demand=0）bundle 中 LRU 的一只驱逐（`stopping`）；
2. 等它真正停止、释放 GPU 后，启动新 bundle；
3. 若没有空闲 bundle（所有卡都是 active/排队），请求等待；任何 release/demand 变化会唤醒；
4. 等待超过 `SIMUL_QUEUE_TIMEOUT_SECONDS`（默认 900s）→ 返回超时错误；
5. **活跃/排队 bundle 永不驱逐**；GPU 被移出允许列表时也只做 drain。

### 5.3 空闲 TTL 与卸载

- `SIMUL_IDLE_TTL_SECONDS`（默认 600s）设置所有 bundle 的默认 TTL；`SIMUL_CASCADE_TTL_SECONDS`、
  `SIMUL_STREAM_TTL_SECONDS`、`SIMUL_COSY_TTL_SECONDS`、`SIMUL_SIMUL_TTL_SECONDS` 可按 bundle 覆盖。
- `SIMUL_GPU_REAPER_SECONDS`（默认 5s）是 reaper 周期；实际卸载时间 = 空闲开始 + TTL + 最多一个周期。
- 卸载 = 杀掉该 bundle 的全部进程（gateway→ASR/TTS→…→MT→Ollama），验证显存释放；
  不保留半加载状态；下一次请求重新冷启动。
- 空闲定义：没有 lease、没有排队需求；加载中/排队中不算空闲；队列等待使 idle 计时暂停/重置。
- 与 Ollama `keep_alive=-1` 的关系：每个 bundle 的 Ollama 是 portal 的子进程，bundle 停止时进程退出，
  不依赖系统 Ollama 的 keep_alive；系统级 Ollama 在门户路径不使用。

### 5.4 队列与 loading

- 每 bundle 一个 FIFO `SessionGate`（`SIMUL_QUEUE_MAX` 默认 8、`SIMUL_QUEUE_TIMEOUT_SECONDS` 默认 900）；
  `SIMUL_MAX_SESSION_SECONDS`（默认 0）透传给 backend gateway 做单次会话上限。
- 同模式 B 在 A 活跃时排队（`queued` 位置）；A 结束/断开后 B 自动拿到 lease 并进入 active；
  B 可取消；排队期间不申请麦克风。
- 不同模式不共享队列：若 GPU 不足，C 的请求先收到 `loading`（"正在加载/等待可用 GPU"），
  由 scheduler 等待/驱逐；用户可点「取消启动」或关闭 WS，**portal 会取消等待中的 acquire**，
  并释放 gate/demand（不会占着队列卡 900s）。
- 冷启动/加载中：portal 在 ready 前发送 `{"type":"loading"}`；前端显示「加载中」、按钮变
  「取消启动」，并清掉 30s 连接超时计时器；ready 后进入正常会话。
- 队列/加载状态在页面、`/api/health.queue`、`/metrics` 可见；队列满、超时、启动失败都返回
  明确 error，不静默卡死。

### 5.5 管理面板、事件与每用户配额（2026-12-25 增补）

**管理面板**：多卡门户页面右上角出现「多卡调度」按钮（仅 `profile=multi-gpu` 时显示），
打开右侧抽屉，每 2s 刷新；显示：

- GPU 池：允许卡、预算显存/已分配/余量、等待数（**预算口径**，不是 `nvidia-smi` 实时占用）；
- 四个 bundle：状态（未加载/加载中/就绪/停止中/失败）、GPU、显存预算、活跃/排队人数、
  空闲 TTL 剩余（使用中/有排队时显示 TTL 暂停）、上次卸载原因；
- 每个 bundle 的「预加载」「卸载」按钮（活跃/排队/加载中禁用；服务端 409 也会兜底）；
- 用户与配额：当前身份、`SIMUL_USER_TOKENS` 名单及 active/queued 计数；
- 最近调度事件：时间、类型、bundle、GPU、原因（压力驱逐/空闲超时/GPU 移出/手动卸载等）。

**管理 API**（都受现有 token/cookie 鉴权保护）：

| 接口 | 说明 |
|---|---|
| `GET /api/multi-gpu/status` | GPU 池/显存预算、bundle 状态与 TTL、队列、用户配额、事件、统计、当前用户 |
| `POST /api/multi-gpu/prewarm` | `{"bundle":"stream"}` 或 `{"mode":"cascade-stream"}`；后台预加载 |
| `POST /api/multi-gpu/unload` | `{"bundle":"stream"}`；仅空闲可卸载；有活跃/排队/加载中返回 409 |
| `GET /api/config` | 新增 `user` 字段（当前身份）；健康/队列不变 |
| `POST /api/login` | 返回 `user`（`shared` 或用户名）；cookie 带身份签名 |

**调度事件/统计/指标**：

- Scheduler 保留最近 200 条事件（`load_started`、`bundle_ready`、`load_failed`、
  `unload_started`、`bundle_stopped`、`gpu_pool_changed`、`acquire_timeout`、
  `prewarm_requested`、`failed_cleared`）与累计统计（loads/load_failures/stops/evictions/
  ttl_unloads/gpu_removed/manual_unloads/timeouts/prewarm_requests）。
- Prometheus 新增：`simul_multi_gpu_events_total{type,bundle,reason}`、
  `simul_multi_gpu_bundle_loads_total{bundle,result}`、
  `simul_multi_gpu_bundle_unloads_total{bundle,reason}`、
  `simul_multi_gpu_bundle_ttl_remaining_seconds`、`simul_multi_gpu_gpu_allocated_mb`；
  原有 allowed/waiting/state/gpu/idle/queue 指标保留。
- `GET /api/multi-gpu/status` 返回 `ttl_remaining_seconds`、`gpu_allocated_mb`、
  `gpu_free_mb`、`events`、`stats`。

**每用户 token、配额与公平排队**：

- 默认仍是共享 `SIMUL_ACCESS_TOKEN`（管理员）或无认证本机模式；共享/匿名身份**不限制**会话数
  （方便管理员与自动化）。
- 配置 `SIMUL_USER_TOKENS=alice:tokenA,bob:tokenB` 后：登录用各自的 token；响应/cookie/日志
  带用户名（不记录 token）；`/api/config` 与状态 API 返回 `user`；旧共享 token 仍可用。
- 每个命名用户跨所有模式最多 `SIMUL_USER_MAX_SESSIONS`（默认 1）个**活跃或排队**会话：
  在另一模式已有活跃/排队时再开会被拒绝（提示"每人最多 1 个…"）；排队中的用户取消/断开
  即释放配额。共享 token 不受此限。
- 每 bundle 仍是 FIFO 队列；命名用户一人最多一个 ticket，避免单账号占满队列；这是 P1 的
  **公平排队**边界。没有优先级/VIP/按模式分队列；没有按使用时长/GPU 分钟配额。
- 配额在 WebSocket 开始阶段检查并预留；取消、加载失败、acquire 超时、正常结束都会释放；
  状态 API/面板显示每个用户的 active/queued。
- cookie 格式：共享身份沿用旧 `expires.sig`；命名用户使用 `expires.<user_b64>.sig`（HMAC 签名，
  12h）；`SIMUL_SESSION_SECRET` 可独立轮换（未设置且只有 user tokens 时由 token 集合派生）。
- 安全边界：`/api/multi-gpu/*` 需鉴权；`/api/ready` 仍最小匿名；用户 token 只从 env 读取；
  登录失败限流仍按 IP/全局；没有管理员角色区分（共享 token 可视作管理员，命名用户为普通用户）。

### 5.6 P2 共享推理层与同卡共置（`SIMUL_SHARED_INFRA=1`）

P1 一卡一 bundle 的代价是每个模式重复加载 Ollama/MT/TTS；**P2 把这三项抽成共享推理层
`infra`**，cascade/stream/cosy 只保留各自的 ASR / Seamless / CosyVoice 与网关，scheduler
支持**同卡共置**（按预算装箱）与 infra 预留显存。

| 层/bundle | 服务 | 预算 | 端口 |
|---|---|---:|---|
| **infra** | Ollama + MT 适配器 + audio.cpp TTS | **7.5GB** | ollama 8852 / mt 8851 / audio 8853 |
| cascade | Seamless + gateway（进程内 Qwen3-ASR 1.7B + Python TTS 回退） | 14GB | 复用 infra MT/TTS；8861/8898 |
| stream | stream ASR + gateway | 5.2GB | 复用 infra MT/TTS；8862/8894 |
| cosy | CosyVoice + gateway（进程内 ASR 0.6B） | 8.8GB | 复用 infra MT；8863/8895 |
| simul | SimulS2ST + gateway | 16GB | 不使用 infra；8864/8896 |

- 开启：`SIMUL_SHARED_INFRA=1`（写到 `~/.config/simul-interpreter.env`）；端口/预算/服务由
  `app/multi_gpu/specs.py` 定义，`SIMUL_<BUNDLE>_MEMORY_MB` 可覆盖。默认不开启，P1 路径不变。
- 容量规则：`bundle.memory_mb + 已分配 + infra 预留 + 2048MB 余量 <= 单卡总显存`；bundle 可同卡
  共置，best-fit 选卡；放不下时按 P1 规则 LRU 驱逐空闲 bundle（可能连续驱逐多个）。
- **3 卡预算上可容纳全部四套**：infra 预留在 GPU0 后，GPU0 可放 stream+cosy
  （7.5+5.2+8.8=21.5GB），GPU1 放 cascade（14GB），GPU2 放 simul（16GB）；scheduler 单元测试
  验证 4 个 lease 全 ready、无驱逐。3 卡全热是预算推算，**真实 3 卡仍待验收**。
- **单卡实测**（`SIMUL_SHARED_INFRA=1 SIMUL_GPU_POOL=0`）：
  - stream（5.67s ready）与 cosy（16.12s ready）**同时 active**，共用 infra；`nvidia-smi` 约
    21.1GB；health `infra.ready=true, gpu=0`、GPU `allocated=14000/reserved=7500/free=3076/
    available=1028`（MB）；管理面板显示 5 张卡（含 infra）。
  - cascade 共享路径 16.95s ready，`allocated=14000/reserved=7500`，会话正常结束。
  - TTL（测试 bundle 30s、infra 20s）：stream/cosy 按 TTL 停止后约 20s infra 停止，GPU 回到
    约 1.3GB（仅桌面）。
- **infra 生命周期**：第一个 dependent bundle 启动时懒启动（Ollama→MT 预热→TTS）；bundle 停止
  不会停 infra；portal infra reaper 在所有 dependent bundle 停止且无排队后等
  `SIMUL_INFRA_TTL_SECONDS` 再停；新请求会重新启动。infra 预留显存在停止后仍保留（稳定 3 卡
  排布），不随 TTL 释放。
- **动态允许卡**：P2 假定 infra GPU 稳定。若 `SIMUL_GPU_POOL_FILE` 把 infra GPU 移出允许列表：
  dependent bundle 先按 scheduler drain；待 cascade/stream/cosy 全停且无排队后 reaper 停 infra，
  把预留迁到容量足够的允许卡；迁移期间 dependent 请求收到"共享推理层所在 GPU 暂不可用，请稍后
  重试"（simul 不受影响）。建议空闲时改允许卡。
- 限制：只共享 Ollama/MT/TTS；ASR/Seamless/Cosy/Simul 仍每 bundle 独立；每 bundle 仍单活跃；
  infra 无独立管理按钮；没有 worker 级共享/每模式副本；真实多卡未验收。

## 6. 部署与使用

### 6.1 前置条件

- 与单卡相同：Linux + NVIDIA GPU、Python 3.12、Ollama CLI/模型、audio.cpp、Seamless/Simul/Cosy
  外部工作区、`~/.config/simul-interpreter.env`（可选，含 token）。**门户路径不要求系统级
  `ollama.service` 正在运行/常驻**；但需要 `ollama` CLI 能启动用户级 `ollama serve`。
- 不再需要 `SIMUL_PROFILE`/`use_*_stack.sh`；portal 自己管理 bundle 进程。

### 6.2 启动

```bash
cd ~/Audio/simul-interpreter
# 推荐在 env 文件中固定允许卡与 TTL（按服务器实际可用卡）：
#   SIMUL_GPU_POOL=0,1,2
#   SIMUL_GPU_POOL_FILE=$HOME/.config/simul-gpus.txt   # 二选一；文件可动态改
#   SIMUL_IDLE_TTL_SECONDS=600
#   SIMUL_QUEUE_TIMEOUT_SECONDS=900
./scripts/use_multi_gpu_stack.sh            # 启动门户（不改变开机默认）
./scripts/use_multi_gpu_stack.sh --enable   # 设为开机默认（禁用旧 profile 单元）
```

- 启动脚本会停掉旧 gateway/模型单元（它们共用 8765/旧端口），启动 `simul-interpreter-portal.service`，
  等待 `/api/ready` 200。
- 打开 <http://127.0.0.1:8765>：五种模式都在一个下拉里；选择模式只触发预热点（`/api/mode` 返回
  `switched:false`），不刷新页面；点开始后若该 bundle 未加载，先显示「加载中」，加载完成自动 active。
- 切回传统单卡 profile：

```bash
./scripts/use_stream_stack.sh --enable    # 会停止 portal 并禁用 portal 开机启动
./scripts/use_cascade_stack.sh --enable
./scripts/use_cosyvoice_stack.sh --enable
./scripts/use_simul_stack.sh --enable
./scripts/stop_services.sh                # 全部停止（含 portal）
```

### 6.3 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `SIMUL_GPU_POOL` | 自动探测 | 显式允许卡，如 `0,1,2` |
| `SIMUL_SHARED_INFRA` | 0 | 设为 `1` 开启 P2 共享推理层（Ollama/MT/TTS 共用）与同卡共置；默认 P1 自包含 |
| `SIMUL_INFRA_MEMORY_MB` | 7500 | 共享推理层显存预算（预留） |
| `SIMUL_INFRA_TTL_SECONDS` | 继承 `SIMUL_IDLE_TTL_SECONDS` | 无 dependent 模式/排队时，共享推理层空闲卸载 TTL |
| `SIMUL_GPU_POOL_FILE` | 空 | 动态允许列表文件；优先于 `SIMUL_GPU_POOL`；reaper/acquire 时重读 |
| `SIMUL_IDLE_TTL_SECONDS` | 600 | 空闲卸载 TTL（秒） |
| `SIMUL_<BUNDLE>_TTL_SECONDS` | 继承 | 按 bundle 覆盖：`CASCADE`/`STREAM`/`COSY`/`SIMUL` |
| `SIMUL_<BUNDLE>_MEMORY_MB` | 见 §3 | 显存预算；只放到容量足够的卡 |
| `SIMUL_GPU_REAPER_SECONDS` | 5 | reaper 周期 |
| `SIMUL_QUEUE_MAX` | 8 | 每 bundle 排队上限 |
| `SIMUL_QUEUE_TIMEOUT_SECONDS` | 900 | 排队/等待 GPU 超时 |
| `SIMUL_MAX_SESSION_SECONDS` | 0 | 单次会话上限（透传 backend） |
| `SIMUL_PREVIEW_TIMEOUT_SECONDS` | 240 | 试听等待 bundle 冷启动的上限 |
| `SIMUL_ACCESS_TOKEN` 等 | 见部署文档 | portal 使用同一套 auth；bundle 网关不再单独鉴权 |
| `SIMUL_USER_TOKENS` | 空 | 可选：`alice:tokenA,bob:tokenB`；启用每用户身份/配额/登录审计（共享 token 仍可作管理员） |
| `SIMUL_SESSION_SECRET` | 空 | 可选：只配 user tokens 时签名 cookie 的密钥（未设时由 token 集合派生） |
| `SIMUL_USER_MAX_SESSIONS` | 1 | 每个命名用户跨所有模式的活跃+排队上限（共享 token/匿名不限） |
| `SIMUL_MULTI_GPU_OLLAMA_MODELS` | `~/.local/share/simul-multi-gpu/ollama` | 用户级 Ollama 模型目录 |
| `SIMUL_AUDIOCPP_BIN`/`SIMUL_SEAMLESS_HOME`/`SIMUL_SIMUL_HOME`/`SIMUL_COSYVOICE_HOME` | 同旧路径 | 外部工作区覆盖 |

> 注意：portal 把允许卡/TTL 配置放在 `~/.config/simul-interpreter.env` 时，`use_multi_gpu_stack.sh`
> 会通过 `lib_env.sh` 加载它，systemd 单元也加载同一文件；不要把 `SIMUL_PROFILE` 写进去。

### 6.4 页面模式说明与后端图示

翻译设置里模式下拉下方显示当前模式一句话摘要，旁边「模式说明」按钮打开抽屉：

- 每种模式一张卡片：**流程图**（浏览器 PCM → VAD/ASR/MT/TTS 或端到端模型 → 耳机）、后端组成、
  首音、语言/音色、适合场景、代价/限制；当前模式高亮；
- 顶部说明五种模式共用页面/麦克风/耳机/队列，区别在后端模型与出音方式；多卡门户下按需加载；
  开启共享推理层时额外说明"cascade/stream/cosy 共用 Ollama/MT/TTS"布局；
- 纯 DOM + CSS 流程 chip，不依赖外部图片/JS 库；Esc/关闭按钮关闭；
- `frontend_portal_smoke.py` 验证 5 张卡片、流程步骤、当前模式、关键字与共享布局文案。

## 7. 实测记录（2026-12-25，单卡 RTX 3090）

本机只有 1 张 3090，真实多 GPU 并行未验证；以下为门户单卡上逐模式冷启动/队列/驱逐/TTL 实测：

| 项目 | 结果 |
|---|---|
| 门户启动 + `/api/ready` | 就绪；五种模式全部列出，初始全部 `stopped`（冷） |
| 冷启动 stream（cascade-stream） | **6.1s**（首次 ready）；会话首音/译文正常；GPU 约 13.97GB |
| 冷启动 cascade（级联+Seamless） | **17.1s**；压力驱逐空闲 stream 后加载；GPU 约 20.2GB |
| 冷启动 CosyVoice | **17.8s**；WS 会话正常进入/退出；GPU 约 14.6GB |
| 冷启动 SimulS2ST | **14.7s**；中文→英文翻译/PCM 正常；GPU 约 15.1GB |
| 空闲 TTL（测试设 25s） | stream 在 30s 内变为 `stopped`、原因 `ttl`；GPU 回到约 1.2GB（仅桌面） |
| 压力驱逐 | A 用 stream；C 请求 cascade 等待；A 停止后 stream 被 `pressure` 驱逐，cascade 加载完成 |
| 同模式排队 | A active；B `queued position=1`；A 停止后 B 自动 `ready` 并进入 active；可取消 |
| 动态允许卡 | 文件 `0` → 空：`/api/ready` 变 503，空闲 stream `stopped/reason=gpu_removed`；改回 `0` 后 ready 恢复 |
| 试听代理 | `/api/preview?lang=en&speaker=Vivian&mode=cascade` 冷启动后返回 24kHz WAV |
| 浏览器（Playwright） | 五模式全部可选、切模式不重载；加载中显示「取消启动」且可取消；stream 可 active/stop |
| 队列浏览器冒烟 | 现有 `scripts/frontend_queue_smoke.py` 对门户通过（A active/B 排队/取消/轮转） |
| 管理面板/API | 4 个 bundle 卡片、GPU 预算、TTL、事件、统计正常；手动预加载/卸载（`manual`）实测通过 |
| 每用户 token/配额 | `alice`/`bob` 登录成功；alice 活跃时二次启动被拒（"每人最多 1 个"）；bob 同模式排队，alice 停止后 bob 自动 active；未认证 `/api/health`=401、`/api/ready`=200 |
| 模式说明/图示 | 5 张模式卡片、流程步骤、当前模式高亮、共享布局文案通过浏览器冒烟 |
| P2 共享推理层（单卡） | stream 5.67s + cosy 16.12s 同时 ready 共置；约 21.1GB；cascade shared 16.95s；TTL 后 infra 停止、GPU 约 1.3GB；管理面板 5 卡（含 infra） |
| P2 3 卡装箱（模拟） | infra+stream+cosy 于 GPU0、cascade GPU1、simul GPU2；4 lease 全 ready 无驱逐；单卡共置+多驱逐测试通过 |
| 自动化 | **131 tests**（scheduler 25、specs 17、runtime 7、portal 8、quota 6、auth 12 等）；ruff/mypy/前端 stub/门户冒烟通过 |
| 真实 8×4090 / 3 卡 | **未实测**；3 卡/8 卡调度由 scheduler 单测（模拟 3 卡、动态删卡、LRU、TTL、超时）覆盖 |

冷启动时间包含进程启动 + 健康检查 + 预热（cascade 含 Seamless、ASR/TTS 与 gateway 预热）；
具体值随机器/磁盘/模型缓存变化；`logs/multi-gpu/` 有每个服务的日志。

## 8. 安全、观测与验收

- **只有 portal 8765 需要暴露**；bundle 的 gateway（8861–8864）、模型端口（8871–8898、Ollama）
  **只监听 127.0.0.1，且没有单独鉴权**——绝不能通过 Caddy/防火墙暴露；远端只反代 8765。
- 认证沿用 `SIMUL_ACCESS_TOKEN` + HttpOnly/Secure/Strict cookie + Origin/限流；可选
  `SIMUL_USER_TOKENS` 提供每用户身份/配额（见 §5.5）；`/api/ready` 是**最小匿名探针**（只含
  ready/mode/queue/supported_modes/allowed GPUs），详细 bundle 错误、GPU 信息、用户计数与管理
  接口都在需要认证的 `/api/health`、`/api/multi-gpu/*`；`/api/config`、`/metrics` 也走鉴权。
- 参数/日志安全：bundle 进程从干净 env 启动（不带入 portal 的 `SIMUL_ACCESS_TOKEN`）；token 不写
  argv；日志不含音频/文本内容（backend 日志按原行为）。
- 观测：
  - `/api/health`：`mode=multi-gpu`、`supported_modes`、`gpus.allowed/memory_mb/waiting`、
    `bundles`（state/gpu/refcount/demand/idle_seconds/error/last_stop_reason）、`queues`；
  - `/metrics`：`simul_multi_gpu_allowed_gpus`、`simul_multi_gpu_waiting`、
    `simul_multi_gpu_bundle_state{bundle,state}`、`simul_multi_gpu_bundle_gpu`、
    `simul_multi_gpu_bundle_idle_seconds`、`simul_multi_gpu_queue_waiters`，以及原有
    `simul_sessions_active`/`simul_queue_depth` 等；
  - 日志：portal journal + `logs/multi-gpu/<bundle>-<service>.log`。
- 验收：

```bash
./scripts/acceptance_check.sh                       # 自动识别 portal/旧 profile
CHROME_BIN=/opt/google/chrome/chrome \
  .venv/bin/python scripts/frontend_queue_smoke.py  # 队列（门户也适用）
CHROME_BIN=/opt/google/chrome/chrome \
  .venv/bin/python scripts/frontend_portal_smoke.py # 多卡门户 UI/loading/取消/模式切换
```

`acceptance_check.sh` 对门户检查：portal unit active、ready、五模式支持、允许 GPU 非空、
健康/指标、131 tests。前端 `frontend_smoke.py` 仍验证无模型 stub 下的 PCM/播放器回归；
`frontend_portal_smoke.py` 还验证模式说明图示、管理面板、手动卸载与统计。

## 9. 已知限制（P1/P2）

- **P1 一卡一 bundle**：3 卡最多 3 套热；4 套全热要 4 卡；每 bundle 自带 Ollama/MT/TTS。
- **P2 共享推理层（opt-in）**：只共享 Ollama/MT/TTS；ASR/Seamless/Cosy/Simul 仍每 bundle 独立；
  同卡共置按预算而非实时显存；infra 预留在停止后仍占用；infra GPU 迁移要求 dependent 全部
  空闲；3 卡全热是预算推算 + 单卡共置实测，**真实 3 卡/8 卡未验收**；没有每模式副本/worker 池
  或按 GPU 分钟配额。
- **每 bundle 仍单活跃**：同一模式不能 2 人同时说话；P2/P3 才做每模式并发/副本。
- 8 卡里多出来的卡目前闲置（不做自动副本/负载均衡）。
- GPU 总显存按 `nvidia-smi` 静态值判断，不检查其他进程占用；不做 MIG（4090 不支持）/
  MPS/time-slicing；**不要把门户和别人的 GPU 任务混跑**。
- `SIMUL_GPU_POOL` 自动探测时不重读新卡；动态增删卡请用 `SIMUL_GPU_POOL_FILE`。
- 不检测 OOM；启动/运行失败走失败路径；`SIMUL_<BUNDLE>_MEMORY_MB`/`SIMUL_INFRA_MEMORY_MB`
  是预算不是精确峰值。
- 共享 token 模式无每用户身份；可选 `SIMUL_USER_TOKENS` 提供命名用户与**会话数**配额
  （默认每人 1 个活跃/排队），但无按 GPU 分钟/时长/优先级配额、无角色区分；共享 token 不限。
  公平排队是"每人最多一个 ticket + FIFO"，不是加权/轮转调度。
- portal 单进程（重启清空队列/租约/事件）；冷启动 6–20s；loading 不显示预计剩余秒数；
  管理面板显存是预算口径，不是实时 NVML；事件仅内存 200 条、无审计持久化。
- 试听仅支持级联；E2E 走 cascade bundle；门户进程不经过 systemd 单服务管理，排查用日志/health。
- 真实多卡时建议按 §6 确认每卡放置并观察 `nvidia-smi`。

## 10. 下一步（P2/P3）

1. **P2 收尾**：共享推理层已实现；下一步拆 ASR/Cosy/Seamless 等 worker、每模式副本/并发、
   去掉/改造 `_lock`、按实时 NVML 显存共置；真实 8 卡/3 卡验收（动态增删卡、OOM、显存释放）。
2. **P3 平台化**：管理面板/事件/每用户会话配额已补；后续加 TTL 配置编辑、事件持久化/审计、
   每用户 GPU 分钟/优先级配额、角色权限；启动失败退避与运行中 OOM 重启；跨节点再评估
   Kubernetes/Slurm。
3. **真实 8×4090/3 卡验收**：用 `SIMUL_GPU_POOL_FILE` 反复增删卡，验证 drain、OOM、显存释放；
   加入 Prometheus 抓取与告警（TTL 抖动、卸载失败、等待超时）。
4. **更强的失败处理**：启动失败重试退避、运行中 OOM 自动重启、显存探测采用 NVML 实时值。

## 11. 文件与入口

- `app/portal.py`：门户（auth/config/health/mode/preview/WS 代理/队列/loading）。
- `app/multi_gpu/specs.py`：bundle/端口/显存/TTL/GPU 池解析。
- `app/multi_gpu/scheduler.py`：租约、LRU 压力驱逐、TTL、动态允许卡、等待/超时（纯状态机，可单测）。
- `app/multi_gpu/runtime.py`：bundle 进程启动/健康检查/停止；共享 infra 启停与 dependent 绑定
  （Ollama/MT/audio.cpp/Cosy/Seamless/Simul/gateway）。
- `app/multi_gpu/metrics.py`：门户 Prometheus 指标。
- `systemd/simul-interpreter-portal.service`、`scripts/use_multi_gpu_stack.sh`。
- `scripts/frontend_portal_smoke.py`（含模式说明/管理面板）、`scripts/acceptance_check.sh`（门户分支）、
  `scripts/publish_github.sh`。
- 测试：`tests/test_multi_gpu_specs.py`、`tests/test_gpu_scheduler.py`、
  `tests/test_multi_gpu_runtime.py`、`tests/test_portal.py`、`tests/test_portal_auth.py`、
  `tests/test_user_quota.py`（以及扩展的 `tests/test_auth.py`、`tests/test_gpu_scheduler.py`）。

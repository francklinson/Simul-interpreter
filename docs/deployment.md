# 远程服务器生产部署指南

本指南把当前单机同传系统部署到一台可远程访问的 Linux + NVIDIA GPU 服务器。
> 多卡/弹性调度（8×4090、仅 3 张卡可用、空闲 TTL 卸载）见
> [多卡弹性门户（P1）](multi-gpu.md)；本页描述传统单卡 profile 切换路径。
>
> **完全复现前必读**：本页 §9 列出环境、模型下载、库版本、外部工作区、数据与许可等
> 复现边界。结论：**代码/测试/CI 可完全复现；单卡标准级联与多卡门户 P1/P2 按本页 +
> README 可复现（需自行准备资产并改少量路径）；五种模式全量与精确性能数字不能只靠
> 仓库一键复现。** 操作手册见 [REPRODUCING.md](../REPRODUCING.md)，自检脚本：
> `./scripts/preflight_check.sh --level code|cascade|all|multi-gpu`。
目标形态：

```
用户浏览器（HTTPS，麦克风/耳机在客户端）
        │  wss / https
        ▼
Caddy（公网 TLS；应用内访问令牌）
        │  127.0.0.1
        ▼
网关 127.0.0.1:8765
  ├── Qwen3-ASR / Python TTS 回退（网关进程内）
  ├── Hy-MT2 7B 适配器 127.0.0.1:8002
  │      └── Ollama 127.0.0.1:11434（常驻 Hy-MT2-7B Q4_K_M）
  └── audio.cpp Qwen3-TTS 127.0.0.1:8093
```

当前版本同一时间只允许一个**活跃**同传会话；多人可以通过 FIFO 排队**轮流使用**
（见 [多人排队模式](multi-user.md)），但不是多人同时说话的并发。它适合一台服务器供
一个人或少量人**依次**使用；多人同时使用的 worker 池、并发调度和配额属于后续容量改造。

## 1. 服务器前置条件

- Linux + 可用的 NVIDIA 驱动和 CUDA（当前验证环境：RTX 3090 24 GB、CUDA 12.8）；
- Python 3.12、GCC 13、CMake 4.x、Ninja；构建 audio.cpp 时需要这些工具；
- **Ollama**（系统服务，端口 11434），用于常驻 Hy-MT2-7B Q4_K_M；
- 如果要访问公网：一个解析到服务器的域名，以及开放的 80/443 端口；
- 如果要只用内网/私有网络：使用 `tls internal` 的 Caddy 配置，或者用 VPN/SSH 隧道。
- 浏览器端需要 **HTTPS 或 localhost** 才能使用麦克风（`getUserMedia` 的安全上下文
  要求），因此远程部署不要直接暴露明文 HTTP 页面。

不要在公网上直接暴露 `8765 / 8002 / 8093 / 11434`。下面的 Caddy 只代理网关的 8765，
模型服务继续只监听回环地址。

Ollama 可按官方安装方式安装（见 <https://ollama.com/download>）；部署前确认
`systemctl is-active ollama` 为 `active`。`install_ollama_mt.sh` 只负责把已下载的
官方 GGUF 导入现有 Ollama，不安装或启动 Ollama 本身。

## 2. 在服务器上安装服务

先按 [README](../README.md) 准备模型、两个 Python 虚拟环境和 audio.cpp。服务器
上必须具有可用的 NVIDIA GPU；客户端浏览器只负责麦克风采集和耳机播放，不需要
GPU。

推荐的远程服务器路径与当前项目一致：

```text
~/Audio/simul-interpreter
~/Audio/audio.cpp
```

```bash
cd ~/Audio/simul-interpreter
.venv/bin/python scripts/download_models.py all
./scripts/install_envs.sh
# 需要先安装并启动 Ollama；随后把官方 7B GGUF 导入 Ollama：
./scripts/install_ollama_mt.sh
# audio.cpp 的构建命令见 README；构建产物应在
# ~/Audio/audio.cpp/build/cuda-rel/bin/audiocpp_server
./scripts/install_services.sh
```

如果服务器使用非交互用户运行服务，需要为服务用户开启 linger，使退出登录后用户
级 systemd 服务仍然运行：

```bash
loginctl show-user "$USER" -p Linger
sudo loginctl enable-linger "$USER"
```

启动后先在本机验证：

```bash
systemctl --user is-active \
  simul-interpreter.service simul-interpreter-mt.service \
  simul-interpreter-audiocpp.service
systemctl is-active ollama
ollama ps
curl http://127.0.0.1:8765/api/ready
```

`/api/ready` 返回 200 且 `ready=true` 才表示真实会话可以开始；如果 `degraded=true`，
说明 audio.cpp 不可用，系统正在使用 Python TTS 回退，可以工作但延迟会更高。
如果 `ready=false` 且 `mt` 不可用，检查 `ollama ps` 和
`journalctl --user -u simul-interpreter-mt.service`；常见原因是 Ollama 服务未运行
或没有导入 `simul-hy-mt2-7b-q4`。

### 2.1 SimulS2ST-Omni profile（24GB 单卡）

新增的 SimulS2ST-Omni 中英端到端模式运行在独立栈中，不与完整级联/Seamless 栈
同时常驻（RTX 3090 24GB 放不下两者）。它复用同一网页和 8765 网关，但使用
`simul-interpreter-simul-gateway.service` 作为网关 profile：

五种模式都保留在页面中，选择模式时会自动切换 profile 并释放旧模型：
级联/Seamless 在级联 profile 内即时切换；Simul、CosyVoice、cascade-stream 与它们
互切时由 `POST /api/mode` 调用对应脚本、停止旧栈并启动新栈，页面轮询到就绪后
自动重载（约 10–20 秒）。最后一次选择会作为开机默认 profile。

```bash
cd ~/Audio/simul-interpreter
# 先确认 Simul 工作区、权重和模拟服务存在
ls ~/Audio/e2e-repro/simuls2st/repo/demo/server.py
./scripts/use_simul_stack.sh          # 只切换当前运行栈
# 或 ./scripts/use_simul_stack.sh --enable  # 同时改为开机默认
```

Simul profile 启动：

- `simul-interpreter-simul.service`：8766，模型服务；
- `simul-interpreter-simul-gateway.service`：8765，复用前端/鉴权/会话锁；设置
  `SIMUL_SKIP_CASCADE=1`，不加载级联 Qwen3-ASR/TTS，整栈约 15GB 显存；页面仍
  保留级联/Seamless 选项，选择时自动切回级联 profile；
- 原 `simul-interpreter.service` 与 MT/audio.cpp/Seamless 单元不变，但需要停止。

切回：

```bash
./scripts/use_cascade_stack.sh
# 或 ./scripts/use_cascade_stack.sh --enable  # 改为开机默认级联/Seamless
```

Simul profile 下 `/api/ready` 在 `simul=true` 时返回 200；`cascade_ready=false`
表示级联引擎/MT 未加载（`engine.ready=false`、`asr=disabled (Simul profile)`）。
完整说明见
[SimulS2ST-Omni 模式](simuls2st-mode.md)。

### 2.2 CosyVoice3 方言/克隆 profile（可选）

可选的第四个模式「级联（方言 / 音色克隆）」使用独立 `cosyvoice` profile：
Qwen3-ASR + Hy-MT2 + CosyVoice3 TTS，不加载 Seamless/audio.cpp。页面保留全部五种
模式；从其他模式选择它、或从它选回其他模式时，`POST /api/mode` 会调用
`use_cosyvoice_stack.sh` / `use_cascade_stack.sh` / `use_simul_stack.sh` 切换。
实测整栈约 14.5GB 显存，适合 3090 24GB。

```bash
cd ~/Audio/simul-interpreter
./scripts/use_cosyvoice_stack.sh          # 只切换当前运行栈
./scripts/use_cosyvoice_stack.sh --enable # 设为开机默认
```

启动单元：

- `simul-interpreter-cosyvoice.service`：CosyVoice3 TTS，8095；首次加载约 8s；
- `simul-interpreter-cosyvoice-gateway.service`：8765 网关，环境 `SIMUL_PROFILE=cosyvoice`；
- `simul-interpreter-mt.service`：共享 Hy-MT2 适配器。

就绪判断：`/api/ready` 在 `cosyvoice_ready=true` 时返回 200；`/api/config` 中
`modes.cosyvoice.available=true`、`tts_backend=cosyvoice`。CosyVoice 服务依赖
`~/Audio/cascade-research` 下的环境/代码/权重；缺失时页面会禁用该模式，不影响
其他四种模式。详见 [CosyVoice3 模式](cosyvoice-mode.md)。

### 2.3 cascade-stream 流式级联 profile（可选）

第 5 个模式「级联（流式同传 · 实验）」使用 `cascade-stream` profile：
Confucius4-R2T2 流式 ASR（8094）+ Hy-MT2 + audio.cpp TTS（8093）；不加载
Seamless/Python 级联引擎/CosyVoice。实测约 13GB 显存。

```bash
cd ~/Audio/simul-interpreter
./scripts/use_stream_stack.sh          # 只切换当前运行栈
./scripts/use_stream_stack.sh --enable # 设为开机默认
```

启动单元：

- `simul-interpreter-stream-asr.service`：audio.cpp + Confucius4-R2T2，8094；
- `simul-interpreter-stream-gateway.service`：8765 网关，`SIMUL_PROFILE=cascade-stream`；
- `simul-interpreter-audiocpp.service`：Qwen3-TTS，8093（与标准级联共享）；
- `simul-interpreter-mt.service`：共享 Hy-MT2。

`/api/ready` 在 `cascade_stream_ready=true` 时返回 200；`/api/config` 中
`modes["cascade-stream"].available=true`、`tts_backend=audiocpp`。该模式依赖
`~/Audio/cascade-research/weights/Confucius4-R2T2` 和含 `confucius4_r2t2` 家族的
audio.cpp 二进制；缺失时自动禁用。模型权重为 NetEase Model Use License，详见
[流式级联模式](cascade-stream-mode.md)。

## 3. Caddy：HTTPS 与 WebSocket

### 3.1 公网域名（推荐）

复制 [Caddyfile.example](../deploy/Caddyfile.example) 为服务器上的 `Caddyfile`，
替换域名和邮箱。然后安装系统 Caddy（例如通过发行版软件包或官方二进制）并启动；
Caddy 会自动申请和续期 TLS 证书，并自动转发 WebSocket。

如果服务器已有 80 端口被其他服务占用，或者你不想使用 ACME，可使用
[Caddyfile.internal.example](../deploy/Caddyfile.internal.example)：它在 8443 端口
使用 Caddy 管理的内部 CA，客户端需要信任该 CA 或显式接受证书。该示例中的
`interpreter.internal` 要替换成客户端能解析的主机名或 IP；Caddy 需要站点地址中
有主机名才能为它签发内部证书。

### 3.2 Docker 方案

如果服务器使用 Docker，可使用 [compose.caddy.yaml](../deploy/compose.caddy.yaml)。
它使用 host network 以便代理回环地址上的网关；将 `Caddyfile` 放在 compose 文件
同目录：

```bash
docker compose -f deploy/compose.caddy.yaml up -d
```

注意：Docker Hub 的镜像拉取、`network_mode: host` 与宿主防火墙规则需要按服务器
环境检查。无论使用二进制还是容器，Caddy 都不应该直接访问模型服务的 8002/8093
端口；只需要代理 8765。

### 3.3 不能使用域名时

- 使用 WireGuard、Tailscale、ZeroTier 等 VPN，只允许受信设备访问；
- 或使用内网 Caddy 的 `tls internal`；
- 或通过 SSH 本地端口转发访问，同时在浏览器端使用 localhost（仅适合个人调试）。

### 3.4 应用访问令牌

HTTP 访问保护由应用自身完成，而不是 Caddy Basic Auth。原因是浏览器加载页面后，
前端 `fetch` 和 WebSocket 对 Basic Auth 凭据的复用并不可靠；本服务使用
`SIMUL_ACCESS_TOKEN` + HttpOnly 会话 cookie，页面会先显示登录框。这样 API、WS
和静态页面使用同一套认证，令牌也不会进入 URL。

多卡门户（P1）还支持可选的**每用户 token**：在 env 文件写
`SIMUL_USER_TOKENS=alice:tokenA,bob:tokenB`（可与 `SIMUL_ACCESS_TOKEN` 并存；共享 token
视作管理员，不受会话数限制）。命名用户登录后 cookie 带身份，`/api/config` 返回 `user`，
并在 `/api/multi-gpu/status`/管理面板显示；每个命名用户跨模式最多
`SIMUL_USER_MAX_SESSIONS`（默认 1）个活跃/排队会话。口令/用户名不要含逗号；token 只从
env 读取、不进日志。只配置 user tokens 时建议同时设置 `SIMUL_SESSION_SECRET` 以便独立轮换
会话密钥。详见 [multi-gpu.md](multi-gpu.md)。

示例文件见 [deploy/simul-interpreter.env.example](../deploy/simul-interpreter.env.example)。
在服务器上生成并写入环境文件（不要提交到 Git）：

```bash
mkdir -p ~/.config
umask 077
printf 'SIMUL_ACCESS_TOKEN=%s\n' "$(openssl rand -hex 32)" \
  > ~/.config/simul-interpreter.env
chmod 600 ~/.config/simul-interpreter.env
```

**所有 profile 网关单元**（`simul-interpreter.service`、
`simul-interpreter-simul-gateway.service`、`simul-interpreter-cosyvoice-gateway.service`、
`simul-interpreter-stream-gateway.service`）都已内置
`EnvironmentFile=-%h/.config/simul-interpreter.env`，不需要再为每个服务手工写 drop-in。
切换模式后新网关会加载同一个 token，认证不会静默失效。写入后执行：

```bash
systemctl --user daemon-reload
systemctl --user restart simul-interpreter.service  # 或当前 profile 的网关
```

如使用自定义路径，可用 `SIMUL_ENV_FILE` 覆盖（`use_*_stack.sh` 和
`acceptance_check.sh` 会读取同一变量与默认文件）。

访问 `https://interpreter.example.com/` 会看到令牌登录页；登录后 cookie 默认有效
12 小时。退出登录使用 `POST /logout`（或 `POST /api/logout`）；GET `/logout` 返回
405。未配置 `SIMUL_ACCESS_TOKEN` 时不启用认证，只适合本机/受信网络调试，
**不要这样暴露到公网**；若 `SIMUL_HOST` 绑定非回环地址且没有设置 token，网关会
拒绝启动。

安全细节：

- 登录失败按客户端 IP 与全局限流（默认 5 次/60s/IP、全局 30 次/60s；环境变量
  `SIMUL_LOGIN_WINDOW_SECONDS`、`SIMUL_LOGIN_MAX_FAILURES`、
  `SIMUL_LOGIN_GLOBAL_MAX_FAILURES`），超限返回 429 + `Retry-After`；失败日志只记录
  IP，不记录 token。
- `X-Forwarded-For` 只在直连来源是回环地址（本文推荐的 Caddy 本机反代）或显式设置
  `SIMUL_TRUST_PROXY=1` 时才用于每 IP 限流；否则使用 TCP 对端地址，避免直连客户端
  伪造 XFF 绕过每 IP 上限（全局上限仍生效）。如果反代不在本机，请设
  `SIMUL_TRUST_PROXY=1` 并确保只有反代能访问 `SIMUL_HOST`。
- `/ws/stream` 在 accept 前校验认证与浏览器 `Origin`：默认要求与请求 `Host` 同源；
  反向代理改写 Host 或使用额外域名时，可通过 `SIMUL_ALLOWED_ORIGINS`
  （逗号分隔，如 `https://interpreter.example.com`）显式放行。无 `Origin` 的原生/
  CLI 客户端允许连接。
- 单活跃会话 + FIFO 等待队列（默认最多 8 人等待、等待 900s、单次会话不限；可用
  `SIMUL_QUEUE_MAX` / `SIMUL_QUEUE_TIMEOUT_SECONDS` / `SIMUL_MAX_SESSION_SECONDS` 调整）。
  会话进行中或排队期间禁止切换 profile；排队/取消/超时/轮转行为见 [多人排队模式](multi-user.md)。
- 单会话门闸与模式切换使用原子状态；会话进行中或模式切换中拒绝新会话。模式切换
  成功后旧网关保持 switching；若切换脚本在停掉旧网关前失败，该状态默认 30 秒后
  自动过期（`SIMUL_SWITCH_TIMEOUT_SECONDS` 可调），避免旧网关永久拒绝新会话。
- `/api/ready` 保持匿名给编排器；`/api/health`、`/metrics`、`/ws/stream` 等受保护
  接口需要登录或 Bearer 令牌；未认证访问 `/api/health` 返回 401。

`/api/ready` 为了给编排器做就绪探针而保持匿名；其他 API、`/metrics` 和
`/ws/stream` 都需要登录或 Bearer 令牌。Prometheus 可用：

```yaml
scrape_configs:
  - job_name: simul-interpreter
    authorization:
      credentials: "与 SIMUL_ACCESS_TOKEN 相同的值"
    static_configs:
      - targets: ["127.0.0.1:8765"]
```

## 4. 远程验收

从客户端机器执行：

```bash
# 登录页可访问；未登录访问受保护 API 应返回 401
curl -I https://interpreter.example.com/
curl -o /dev/null -w '%{http_code}\n' https://interpreter.example.com/api/health

# 就绪探针匿名可用；ready 应为 true
curl https://interpreter.example.com/api/ready

# 用令牌登录、拿到会话 cookie，再访问受保护 API
curl -c /tmp/simul.cookies \
  -H 'Content-Type: application/json' \
  -d '{"token":"你的 SIMUL_ACCESS_TOKEN"}' \
  https://interpreter.example.com/api/login
curl -b /tmp/simul.cookies https://interpreter.example.com/api/health

# 指标接口需要 Bearer 令牌
curl -H "Authorization: Bearer 你的 SIMUL_ACCESS_TOKEN" \
  https://interpreter.example.com/metrics | head
```

服务端可运行一键验收（会自动读取 `~/.config/simul-interpreter.env` 或
`SIMUL_ENV_FILE` 中的令牌；也可临时导出 `SIMUL_ACCESS_TOKEN`）：

```bash
./scripts/acceptance_check.sh
```

启用认证时，验收会额外断言未认证访问 `/api/health` 返回 401；`/api/ready` 保持
匿名可访问。每次切换 profile（级联 / Simul / CosyVoice / 流式）后都应重跑一次。

然后用 Chrome/Chromium 打开 `https://interpreter.example.com/`，确认：

1. 浏览器允许访问麦克风（HTTPS 安全上下文）；
2. 页面里的设备下拉能看到麦克风和耳机；
3. 选择真实耳机输出后点「试听」；
4. 点「开始同传」，说话并确认浏览器收到译文和 TTS 音频；
5. 第二个标签页点击开始时显示「排队中：前面还有 N 人…」且按钮为「取消排队」；
   停止第一个会话后第二个自动进入 active；或直接测试「取消排队」。

本地验证记录（2026-12-21）：用 Caddy 2.11.9 的 `tls internal` 站点、临时
`SIMUL_ACCESS_TOKEN` 和 headless Chrome 假麦克风走完整链路；登录页、会话 cookie、
WebSocket、2 个 VAD 分段、13 个 PCM 块，以及原文/译文/TTS 均成功，浏览器没有
JS/网络错误。验证后移除了临时令牌，生产本地访问恢复为无认证模式。

## 5. 观测、就绪与排障

| 接口 | 用途 |
|---|---|
| `GET /api/health` | 组件级健康信息，包含 `ready`/`cascade_ready`/`simul`/`degraded` |
| `GET /api/ready` | 编排器/负载均衡就绪探针；未就绪返回 503 |
| `POST /api/mode` | 切换模式/服务 profile；`{"mode":"cascade|e2e|simul"}`，自动释放旧模型 |
| `GET /metrics` | Prometheus 指标 |

`/metrics` 提供：

- 会话开始/结束/拒绝计数；
- 活跃会话数；
- ASR、MT、TTS 分段耗时直方图；
- 从分段处理开始到第一块音频的耗时直方图（不含 VAD 等待）；
- TTS 模式计数、错误计数、ASR 空结果计数、流式 PCM 块计数；
- `simul_gpu_memory_used_mib` / `simul_gpu_memory_total_mib` /
  `simul_gpu_utilization_percent`（由 `nvidia-smi` 每 5 秒刷新）。

说明：`simul_first_audio_processing_seconds` 从分段处理开始计数，**不包含**
VAD 静音确认；完整的“从说完到首音”请看 [performance.md](performance.md) 中的
WebSocket 基准。

日志与指标中不应出现完整原文/译文；当前模型服务日志也不主动记录文本。若后续
增加调试日志，应默认脱敏或关闭。

## 6. 生产配置项

| 环境变量 | 取值 | 说明 |
|---|---|---|
| `SIMUL_ASR_MODEL` | 本地目录 | 例如 `models/Qwen3-ASR-1.7B`；切换后用 `/api/ready` 和评测验证 |
| `SIMUL_TTS_MODEL` | 本地目录 | Python TTS 回退模型；默认 0.6B |
| `SIMUL_TTS_BACKEND` | `audiocpp`/`python` | 生产默认 `audiocpp`；`python` 时整段合成 |
| `SIMUL_AUDIOCPP_URL` | URL | audio.cpp 服务地址 |
| `SIMUL_AUDIOCPP_MODEL` | model id | audio.cpp config 中的模型 id |
| `SIMUL_VAD_PROFILE` | `fast`/`balanced`/`accurate` | 400/550/700 ms 静音确认；最大分段 5.5/5.5/8 s |
| `SIMUL_MT_CONTEXT_TURNS` | 整数 | 0 关闭；2 表示把最近两段原文/译文作为背景 |
| `SIMUL_MT_GLOSSARY_FILE` | JSON 路径 | 术语表，格式见下 |
| `SIMUL_MT_BACKEND` | `ollama`/`transformers` | 生产默认 `ollama`；`transformers` 可切回 1.8B Python 后端 |
| `SIMUL_MT_OLLAMA_URL` | URL | Ollama 地址，默认 `http://127.0.0.1:11434` |
| `SIMUL_MT_OLLAMA_MODEL` | model 名称 | 默认 `simul-hy-mt2-7b-q4` |
| `SIMUL_TTS_LEXICON_FILE` | JSON 路径 | TTS 发音词典，格式见下 |
| `SIMUL_ACCESS_TOKEN` | 字符串 | 远程部署必须设置的共享访问令牌（管理员）；未设置且无 user tokens 则不认证；非回环 `SIMUL_HOST` 下缺失会拒绝启动 |
| `SIMUL_USER_TOKENS` | 字符串 | 可选每用户 token：`alice:tokenA,bob:tokenB`（多卡门户配额/身份；共享 token 仍可用） |
| `SIMUL_SESSION_SECRET` | 字符串 | 可选会话签名密钥（仅 user tokens 时建议设置；否则由 token 集合派生） |
| `SIMUL_USER_MAX_SESSIONS` | 整数 | 每个命名用户跨模式活跃+排队上限，默认 1；共享/匿名不限 |
| `SIMUL_ALLOWED_ORIGINS` | 逗号分隔 URL | 额外允许的 WebSocket Origin；默认同源（与请求 Host 比对） |
| `SIMUL_LOGIN_WINDOW_SECONDS` | 整数 | 登录失败限流窗口，默认 60 |
| `SIMUL_LOGIN_MAX_FAILURES` | 整数 | 每 IP 窗口内失败上限，默认 5 |
| `SIMUL_LOGIN_GLOBAL_MAX_FAILURES` | 整数 | 全局窗口内失败上限，默认 30 |
| `SIMUL_HOST` | 地址 | 默认 `127.0.0.1`；绑定非回环地址必须同时设置 token |
| `SIMUL_MT_MAX_CHARS` | 整数 | MT 单次请求文本上限，默认 8000 |
| `SIMUL_MT_TIMEOUT_SECONDS` | 秒 | MT 每请求截止时间（Ollama 超时 / transformers 逐 token 检查），默认 60 |
| `SIMUL_MT_MAX_NEW_TOKENS` | 整数 | MT 生成上限（transformers `max_new_tokens` 与 Ollama `num_predict` 共用），默认 1024 |
| `SIMUL_TRUST_PROXY` | `1`/`0` | 是否信任 `X-Forwarded-For`；默认仅在直连回环地址时信任（Caddy 本机反代） |
| `SIMUL_SWITCH_TIMEOUT_SECONDS` | 秒 | 模式切换后旧网关 switching 状态自动过期时间，默认 30 |
| `SIMUL_QUEUE_MAX` | 整数 | 轮流排队最大等待人数，默认 8；满则拒绝 |
| `SIMUL_QUEUE_TIMEOUT_SECONDS` | 秒 | 排队最长等待时间，默认 900；超时发 error 并关闭 |
| `SIMUL_MAX_SESSION_SECONDS` | 秒 | 单次会话最长时间，默认 0（不限）；多人轮流建议设 600 |
| `SIMUL_SIMUL_URL` | WebSocket URL | SimulS2ST-Omni 服务地址，默认 `ws://127.0.0.1:8766` |
| `SIMUL_SKIP_CASCADE` | `1`/`0` | Simul profile 置 `1`：不加载级联 ASR/TTS，释放约 6.4GB 显存；模式选项保留，选择级联/Seamless 时自动切回级联 profile |
| `SIMUL_COOKIE_SECURE` | `1`/`0` | 可选；默认根据 HTTPS/`X-Forwarded-Proto` 判断 |

术语表示例：

```json
[
  {"source": "API", "target": "API"},
  {"source": "rate limit", "target": "速率限制"}
]
```

也可以使用简单映射 `{"API": "API"}`。术语表是全局的；生产上应先在小规模对话集上
验证不会引入误替换。

TTS 发音词典示例：

```json
{
  "en": {"API": "A P I", "SQL": "sequel"},
  "zh": {"API": "A P I"}
}
```

这些配置可通过 systemd drop-in、`systemctl --user edit` 或服务单元的环境段设置。
默认值保持当前行为；启用前应复测质量、延迟和显存。

MT 回退：把 `SIMUL_MT_BACKEND` 设为 `transformers` 并重启
`simul-interpreter-mt.service`，会加载已下载的 Hy-MT2-1.8B；切换到 Ollama 时
请确认 `ollama ps` 中模型为 `UNTIL Forever`，网关的 MT 健康状态应指向
`simul-hy-mt2-7b-q4`。

## 7. 安全清单

- [ ] 仅开放 80/443（或 VPN 端口）；8765/8002/8093/11434 只在 `127.0.0.1` 监听。
- [ ] 设置强随机的 `SIMUL_ACCESS_TOKEN`；不要提交到 Git；定期轮换。
- [ ] 支持时启用安全响应头、访问日志和 TLS 自动续期。
- [ ] 限制服务器访问来源（防火墙/安全组/VPN）；不允许任意公网 IP 直连。
- [ ] 模型和第三方许可证做清单；audio.cpp、Qwen3、Hy-MT2 的版本固定。
- [ ] 不把用户音频/文本保存到磁盘；不要开启含原文的调试日志。
- [ ] 备份模型/配置文件，但不要把模型权重放进镜像层或 Git。


## 8. 当前限制与下一步

- 单活跃会话：同一时间只有 1 人说话；多人通过 FIFO 排队轮流（[多人排队模式](multi-user.md)）。
  真正的并发多用户仍需 worker 池、GPU 调度、服务层并发化/压测；不能简单去掉锁。
- 克隆参考音频不跨请求缓存；合成结束即删除临时文件（单次请求期间会短暂落盘）。
- 远程网络会增加 RTT；本机当前默认基准首音 P50 0.73 秒（历史基线 0.87 秒），远程应以 1–2 秒预算验收。
- 默认只有共享访问令牌；多卡门户可选 `SIMUL_USER_TOKENS` 提供命名用户和会话数配额，
  但仍没有细粒度权限/角色、审计持久化、按 GPU 时长或优先级配额；适合小规模
  个人/团队。要做完整账号体系需要额外认证层。
- 评测、模型 A/B 与质量改进的路线见 [production-plan.md](production-plan.md)。

## 9. 完全复现的边界：环境、模型下载、库版本与外部资产

本节面向需要在**新机器/新同事**上复现本项目的人。先给结论，再逐项列缺口；大量细节
与 `docs/model-manifest.md`、`README.md` 和 `docs/multi-gpu.md` 交叉引用。

### 9.1 复现等级与结论

| 等级 | 目标 | 结论 |
|---|---|---|
| **A. 代码/测试/CI** | clone 后跑单测、ruff、mypy、前端 stub 冒烟 | **完全可复现**；GitHub Actions 已通过；131 tests，无模型/无 GPU 时 2 项自动 skip |
| **B. 单卡标准级联 + 门户 P1** | 24GB NVIDIA 卡上跑级联/流式级联/Simul/Cosy/P1 多卡门户 | **按本页 + README 可复现，但非一键**：需自备模型、audio.cpp、Ollama、可选外部工作区，并处理外部路径/版本差异 |
| **C. 五种模式全量** | 同时具备 cascade/stream/Cosy/Seamless/Simul 及 P2 共享层 | **不能仅靠本仓库**：Seamless/Simul/Cosy/Confucius 的代码、环境、权重在研究外部工作区，需按文档手工重建并确认许可 |
| **D. 8×4090 / 3 卡真实多卡** | P1/P2 多卡共置、动态删卡、OOM | **未验证**；只有单卡 3090 实测 + 3/8 卡调度/装箱模拟测试；3 卡全热为预算推算 |
| **E. 精确历史数字** | 逐毫秒/逐条复现 2026-12-21 基准与评测 | **不能保证**；受 GPU/驱动/模型 revision/负载影响；部分原始非真人音频已丢失（现有为重建） |

### 9.2 已验证环境与目标环境

当前验证环境（2026-12-25）：

| 项 | 已验证值 |
|---|---|
| GPU / 驱动 | NVIDIA GeForce RTX 3090 24GB，驱动 **570.211.01**，CUDA **12.8** |
| CPU/OS 工具 | Python **3.12.3**；系统默认 GCC 9.5，audio.cpp 用 **gcc-13 13.3.0**；`install_envs.sh` 在 `.venv` 安装 **CMake 4.5.1 + Ninja 1.13.2**（`build_audiocpp.sh` 会自动找到） |
| Ollama | **0.11.7**（系统服务，7B GGUF 导入为 `simul-hy-mt2-7b-q4`） |
| Caddy | 远程验收时版本 **2.11.9**（当前 shell PATH 未找到 caddy；按 Caddy 官方安装即可） |
| 多卡 | 本机**仅 1 张 3090**；8×4090 / 3 卡未实测；4090 为 `sm_89`，audio.cpp 需按架构重建 |

硬性要求/假设：

- **24GB 单卡**是当前 profile 实测下限（cascade+Seamless 约 19–21GB；stream 约 13GB；
  Cosy 约 14.5GB；Simul 约 15GB）；P2 共享层预算 3×24GB 可放 4 套，但未在真实 3 卡验证。
- 所有单元/脚本默认 `~/Audio/simul-interpreter`、`~/Audio/audio.cpp`、
  `~/Audio/cascade-research`、`~/Audio/e2e-repro/...` 的目录布局；换用户名/路径需整体
  调整（见 §9.5）。
- 4090 无 NVLink；项目不做跨卡 tensor parallel；P1 一卡一 bundle，P2 同卡按预算共置。
- 浏览器麦克风需 HTTPS 或 localhost；远程部署的 Caddy 公网 ACME 尚未真实验收（只验证
  localhost `tls internal` + 令牌）。

### 9.3 模型、权重与外部工作区下载矩阵

**项目模型（`models/`，约 21GB）**由 `scripts/download_models.py` 从 ModelScope 下载：

| group | 模型 | 大小（约） | 仓库是否提供下载脚本 |
|---|---|---:|---|
| `asr` / `asr_quality` | Qwen3-ASR-0.6B / 1.7B | 1.8 / 4.4GB | 是 |
| `tts` / `tts_quality` | Qwen3-TTS-12Hz-0.6B / 1.7B | 2.4 / 3.6GB | 是 |
| `mt` / `mt_quality` | Hy-MT2-1.8B / Hy-MT2-7B-GGUF（Q4_K_M） | 3.9 / 4.6GB | 是 |
| 全部 | `.venv/bin/python scripts/download_models.py all`（可加 `--revision <commit>`） | ~21GB | 是（支持 `--revision` + `models/download_manifest.json`） |

**获取外部资产的脚本（2026-12-25 新增）**：
- `scripts/prepare_external.py`：按 `config/model_revisions.json` 固定 revision 从 ModelScope
  下载 CosyVoice3 / Confucius4-R2T2 / SeamlessStreaming 并校验 key files；支持离线 `--code-bundle`/
  `--simul-bundle` 或内部 ModelScope `--code-model`/`--simul-model`；`--list-sources` 打印来源。
- `scripts/pack_external_bundle.sh`：打包 `external-code.tar.gz`（约 141MB）与
  `simul-weights.tar.gz`（约 18GB），用于仅 ModelScope 目标机。
- 权重/代码来源与“仅 ModelScope”可行性总表见 [model-sources.md](model-sources.md)；
  固定 revision 与许可归档见 `config/model_revisions.json`、`THIRD_PARTY_LICENSES.md`、`licenses/`。

**未覆盖的资产**（不在 `models/`、不在 Git；`download_models.py` 不会下载）：

| 资产 | 路径/来源 | 体积 | 现状/步骤 | 缺口 |
|---|---|---:|---|---|
| audio.cpp | `~/Audio/audio.cpp`，第三方仓库 commit `11937ed` | 构建后 76MB 二进制 | README 有构建命令；stream 需 **`-DAUDIOCPP_MODELS=qwen3_asr,qwen3_tts,confucius4_r2t2`**（见 `scripts/research/README.md`）；TTS 用 `qwen3_asr,qwen3_tts` | 仓库/二进制不入 Git；README 主构建命令未含 `confucius4_r2t2`；需按 GPU 架构改 `CMAKE_CUDA_ARCHITECTURES`（3090 为 86） |
| Confucius4-R2T2 | `~/Audio/cascade-research/weights/Confucius4-R2T2`，ModelScope `netease-youdao/...@master` | 3.9GB | 需手动下载并放入路径；`cascade-stream` 模式依赖 | 无仓库下载脚本；**NetEase Model Use License**（非 Apache），不能随意再分发 |
| CosyVoice3 + CosyVoice 仓库 | `~/Audio/cascade-research/{envs/cosyvoice,repos/CosyVoice,weights/Fun-CosyVoice3-0.5B-2512}` | 5.1GB 权重 + env | 需按 `docs/cosyvoice-mode.md` 与 `patches/cosyvoice/local.patch` 手工建环境 | 无自动安装脚本；权重目录无独立 LICENSE；固定 `transformers==4.51.3` |
| SeamlessStreaming | `~/Audio/e2e-repro/seamless_streaming` | 15GB | Python 3.9 + fairseq2 独立环境；见 `docs/e2e-reproduction-2026-12-22.md` | 不在仓库；需手动安装环境/权重；代码/权重 **CC-BY-NC-4.0（非商用）** |
| SimulS2ST-Omni | `~/Audio/e2e-repro/simuls2st` | 19GB | 官方 demo server；见 `docs/simuls2st-mode.md` | 不在仓库；需手动准备环境/权重；仅中英 |
| 研究候选权重 | FireRedASR2-AED（4.5GB）、Index-Translate-2B（4.3GB） | 8.8GB | 当前未使用，可清理 | 同样不在仓库；下载脚本不覆盖 |
| Ollama + 7B 模型 | 系统 `ollama.service` + `simul-hy-mt2-7b-q4` | 4.6GB 副本 | 传统路径：`scripts/install_ollama_mt.sh`（需系统 Ollama 已安装/运行）；门户 P2：从本地 GGUF 自动导入用户级 Ollama | Ollama 本身需另装；系统级服务需管理员/手动配置 |
| 评测数据集 | `data/eval/`（FLEURS/FLORES/IFMTBench 等） | 数 GB | `scripts/fetch_eval_data.py` 等重新下载；manifest 记录 revision/许可 | 不在 Git；无数据则无法复跑评测 |
| 基准素材 | `scripts/fixtures/benchmark/`（5 WAV + cases.json） | 676KB | **已入库** | 原 2026-12-21 非真人用例音频已丢失、现为重建；真人源 `~/Audio/samples/zh_test.mp3` 不在仓库 |
| 凭据/配置 | `~/.config/simul-interpreter.env`、GPU 池文件、Caddy 域名/证书、token | — | 按 §3/§4/`docs/multi-gpu.md` 自行创建 | 有意不入 Git（安全） |

### 9.4 库与运行时版本（已验证）

`scripts/install_envs.sh` 用 `python3 -m venv --system-site-packages` 复用**系统 PyTorch +
系统 site-packages**；不是完整 lockfile。当前验证值：

| 环境 | Python | 关键库 |
|---|---|---|
| 网关 `.venv` | 3.12.3 | **torch 2.7.1+cu128**、transformers **4.57.6**、qwen-asr **0.0.6**、qwen-tts **0.1.1**、accelerate **1.12.0**、silero-vad **6.3**、fastapi **0.136.1**、httpx **0.28.1**、websockets **16.0**、python-socketio **5.9.0**、aiohttp **3.13.5**、prometheus-client **0.27.0**、numpy **2.2.6**、pydantic **2.13.3** |
| MT `.venv-mt` | 3.12.3 | torch 2.7.1+cu128、transformers **5.6.2**（transformers 后端回退用 1.8B 时需要；默认 Ollama 后端不加载）、accelerate 1.16.0、safetensors 0.6.2、sentencepiece 0.2.3；`install_envs.sh` 对这几项**未固定版本** |
| CosyVoice 外部 env | 3.12.3 | **transformers 4.51.3**（5.x 乱码）；其余依赖随 `~/Audio/cascade-research/envs/cosyvoice`，仓库未锁定；`scripts/run_cosyvoice_server.sh` 还注入 `PYTHONPATH`/用户 site |
| Seamless 外部 env | **3.9.25** | torch 2.2.2+cu118、fairseq2 0.2.1；与网关 transformers 栈隔离 |
| Simul 外部 env | 3.12.3 | torch 2.7.1+cu128、transformers 4.52.3；官方推理环境 |
| 构建工具 | — | audio.cpp 需 GCC 13、CMake 4.x、Ninja、CUDA 12.8；`install_envs.sh` 安装 cmake 4.5.1/ninja 1.13.2 到 `.venv`；构建脚本也接受系统/`~/.local/bin` 的工具；驱动/CUDA 版本随机器，未在代码中校验 |
| CI | 3.12 | GitHub runner + CPU torch 2.7.1 + `requirements-ci.txt`（aiohttp/fastapi/httpx/numpy/pydantic/prometheus-client/python-socketio/silero-vad/websockets）+ `requirements-dev.txt`（ruff 0.17.8、mypy 2.5.0、playwright 1.66.1）；**无 GPU/模型**，只验证代码与 stub 前端 |

已知库版本风险：

- `install_envs.sh` 现已安装 `modelscope==1.15.0`；`download_models.py` 缺依赖时会给出明确提示，
  并支持 `--revision` 与 `models/download_manifest.json`（记录 repo/revision/时间；未固定时
  `revision_pinned=false`）。
- 网关/MT/Cosy/Seamless/Simul 各用独立环境，**没有统一 lockfile**；`pip install` 的结果
  可能随上游发布时间漂移；当前版本来自本机实际安装记录。
- `qwen-tts==0.1.1` 以 `--no-deps` 安装以保留 qwen-asr 的 transformers 4.57.6；换版本前
  需复测。
- Hy-MT2 加载使用 `trust_remote_code=True`，属供应链风险；模型 revision 未固定。
- 未固定 CUDA/驱动/PyTorch 组合；换卡（如 4090）需重装 CUDA 版 torch 并重建 audio.cpp。

### 9.5 配置、路径与系统假设

- **目录布局**：systemd 单元/脚本大量使用 `%h/Audio/...` 与 `$HOME/Audio/...`；换用户名、
  项目目录或工作区位置时，除 `SIMUL_*` env 外，还需改单元/脚本；不是全参数化。
- **`config/audiocpp-stream-asr.json` 的 `path` 已改为相对路径**
  `../../cascade-research/weights/Confucius4-R2T2`（相对 `config/` 解析，默认等价于
  `~/Audio/cascade-research/...`）：
  - 换机器/自定义工作区时，设 `SIMUL_STREAM_ASR_CONFIG` 指向自己的配置，或设
    `SIMUL_STREAM_ASR_HOME`/`SIMUL_STREAM_ASR_MODEL_PATH`；自检脚本会验证解析；
  - 门户 P2/P1 的 stream runtime 会用 `SIMUL_STREAM_ASR_MODEL_PATH`/默认 `~/Audio/...` 生成
    新配置，不直接用这个文件。
- **研究脚本绝对路径已清理**：`scripts/research/*.py` 使用 `SIMUL_PROJECT_ROOT` /
  `SIMUL_RESEARCH_ROOT` / `SIMUL_EVAL_DATA_ROOT`（默认 `~/Audio/...`）；历史研究报告中保留的
  本地路径仅为当时记录，不是运行依赖。`docs/benchmarks/*.json` 的历史路径已归一为 `~/Audio`。
- **`SIMUL_GPU_POOL` / `SIMUL_GPU_POOL_FILE`**：多卡允许列表/动态卡需在 env 或文件配置；
  默认 auto 探测；不在 Git。
- **认证/Caddy**：`SIMUL_ACCESS_TOKEN`、`SIMUL_USER_TOKENS`、`SIMUL_SESSION_SECRET`、
  `SIMUL_ALLOWED_ORIGINS`、Caddy 域名/邮箱/tls 均在部署时提供；`deploy/Caddyfile.*` 是
  示例，不是可直接用的生产配置。
- **`~/.config/simul-interpreter.env` 权限/内容**：含 token 与多卡参数，不入 Git；systemd
  用户单元加载；`use_*_stack.sh`/`use_multi_gpu_stack.sh` 通过 `scripts/lib_env.sh` 读取。
- **Ollama**：传统路径依赖系统级 `ollama.service`；门户 P2 用用户级 `ollama serve`，
  但 `ollama` 二进制仍需安装；`~/.local/share/simul-multi-gpu/ollama` 模型目录可移除后
  由首次启动自动导入（需 GGUF）。
- **音频设备/浏览器**：耳机选择用 `setSinkId`（建议 Chrome/Edge）；远程需 HTTPS；
  实际首音不含客户端/耳机输出与网络 RTT。

### 9.6 数据、基准与历史数字

- **评测**：FLEURS validation、FLORES-200 test、IFMTBench 等由 `scripts/fetch_eval_data.py`
  等下载到 `data/eval/`（不入 Git）；`data/eval/manifest.json` 记录 revision/许可；没数据
  只能读 `docs/benchmarks/*.json`，不能重跑。
- **基准**：`scripts/fixtures/benchmark` 5 条 WAV 已入库；`cases.json` 记录来源/重建说明。
  2026-12-21 原始非真人用例音频丢失，现有为重建；**旧基准 865.2/922.8ms 等是历史对照，
  不能与当前重建用例逐毫秒对齐**；真人同源用例可 A/B。
- **精确数字**：首音/显存/冷启动受驱动、GPU、模型 revision、系统负载、缓存影响；本页与
  `performance.md` 的数字是特定机器实测；换机器应重新跑 `acceptance_check.sh`、基准与
  `frontend_portal_smoke.py`，以本机结果为准。
- **多卡数字**：3 卡“可装四套”是预算推算 + scheduler 模拟测试；P2 单卡共置（stream+cosy）
  与 cascade shared 有实测；**不能把模拟结果当作 8×4090/3 卡验收结论**。

### 9.7 许可与分发限制

| 资产 | 许可/注意 | 可否随仓库/镜像分发 |
|---|---|---|
| Qwen3-ASR/TTS、Hy-MT2、audio.cpp | Apache-2.0（按清单） | 权重仍建议按上游条款/体积另行获取；audio.cpp 为第三方仓库 |
| CosyVoice 代码/权重 | 代码 Apache-2.0；权重目录无独立 LICENSE，需按上游模型卡复核 | 需合规确认后分发 |
| Confucius4-R2T2 | **NetEase Model Use License**（非 Apache；`license: other`） | **不可当作 Apache 随意再分发/商用**；上线前复核 |
| SeamlessStreaming | 代码/权重 **CC-BY-NC-4.0**（研究用途） | 非商用；对外使用需评估 |
| SimulS2ST-Omni | 代码 MIT、权重 Apache-2.0（按上游 README） | 按上游条款；工作区不入库 |
| 本仓库代码/文档 | 仓库当前未附项目级 LICENSE 文件；分发前需明确项目许可 | 第三方许可/模型卡已归档 `licenses/` + `THIRD_PARTY_LICENSES.md`；项目 LICENSE 待负责人选择 |
| 模型/数据集/用户 token/音频 | 用户数据不出机；token/Caddy/env 不入 Git | 禁止提交/镜像内置 |

### 9.8 按等级复现的推荐步骤

**A. 代码/测试/CI（任何开发机）**

```bash
git clone git@github.com:francklinson/Simul-interpreter.git
cd Simul-interpreter
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-ci.txt -r requirements-dev.txt
# 若只验证测试：CPU torch 即可（CI 使用 torch==2.7.1 CPU wheel）
python -m unittest discover -s tests       # 无模型时 131 tests，2 skipped
```

**B. 标准级联 + 单卡/门户 P1（24GB GPU）**

1. 装系统依赖：NVIDIA 驱动/CUDA（当前 12.8）、Ollama、Python 3.12、GCC 13。
2. `./scripts/install_envs.sh`（含 `modelscope==1.15.0`、cmake 4.5.1、ninja 1.13.2）。
3. `.venv/bin/python scripts/download_models.py all`（可加 `--revision <commit>`；写
   `models/download_manifest.json`）。
4. 构建 audio.cpp：克隆 audio.cpp 到 `~/Audio/audio.cpp` 并 checkout `11937ed`，运行
   `./scripts/build_audiocpp.sh`（默认含 TTS + `confucius4_r2t2`；`--tts-only` 可只要 TTS；
   自动探测架构；先 `--dry-run` 看计划）。
5. `./scripts/install_ollama_mt.sh`（系统 Ollama 已运行）；或门户 P2 首次启动自动导入用户级
   Ollama；回退 `SIMUL_MT_BACKEND=transformers` + Hy-MT2-1.8B。
6. 按 `~/Audio` 布局放模型/工作区；stream 配置已为相对路径，必要时设
   `SIMUL_STREAM_ASR_CONFIG`/`SIMUL_STREAM_ASR_MODEL_PATH`。
7. 传统单卡：`./scripts/install_services.sh` + `./scripts/use_cascade_stack.sh --enable`；
   门户：`./scripts/use_multi_gpu_stack.sh`；`./scripts/acceptance_check.sh` 验收。
8. 自检：`./scripts/preflight_check.sh --level cascade`（或 `--level all` / `multi-gpu`）。
7. 期望：`/api/ready`=200、`ready=true`；级联首音约 0.7s 级（本机）；131 tests 通过；无模型
   的 CI 不覆盖此级。

**C. 五种模式全量**：在 B 基础上：

```bash
.venv/bin/python scripts/prepare_external.py --list-sources
.venv/bin/python scripts/prepare_external.py --only cosy,confucius,seamless   # ModelScope 可直接下载
# 仅 ModelScope 目标机：打包机跑 ./scripts/pack_external_bundle.sh，目标机 --code-bundle/--simul-bundle
# 或上传内部 ModelScope 仓库后 --code-model/--simul-model（见 docs/model-sources.md）
```

再按 `docs/cosyvoice-mode.md`、`docs/cascade-stream-mode.md`、
`docs/e2e-reproduction-2026-12-22.md`、`docs/simuls2st-mode.md` 准备外部 Python env（不在
ModelScope，需内部 PyPI/离线 wheels/预置环境）；audio.cpp 重建用 `build_audiocpp.sh`（默认含
`confucius4_r2t2`）；逐模式跑 `acceptance_check.sh` 与 `frontend_portal_smoke.py`；确认许可。

**D. 多卡/P2**：`SIMUL_GPU_POOL` 或 `SIMUL_GPU_POOL_FILE` 配允许卡；
`SIMUL_SHARED_INFRA=1` 启用 P2 共享层；验证 3 卡/8 卡、动态删卡、OOM、显存峰值前，
请按 §9.9 的清单在目标机器做验收；没有 8×4090/3 卡不能声称已验证。

### 9.9 已知缺口清单与补齐优先级

| 优先级 | 缺口 | 影响 | 建议 |
|---|---|---|---|
**本次已修（2026-12-25，与 REPRODUCING.md/自检脚本/构建脚本一起）**

- `config/audiocpp-stream-asr.json` 改为相对路径；自检验证可解析；
- `scripts/research/*.py` 绝对路径改为 env/默认；`docs/benchmarks` 历史路径归一为 `~/Audio`；
- `install_envs.sh` 补 `modelscope==1.15.0`；`download_models.py` 支持 `--revision` + manifest；
- 新增 `scripts/build_audiocpp.sh`（audio.cpp 构建，自动架构/CUDA/编译器，TTS/全量，`--dry-run`）；
  已在独立目录实际构建 553 目标成功并加载 `confucius4_r2t2`（产物 sha256 `23ca2209…`，未覆盖现有二进制）；
- 新增 `scripts/preflight_check.sh`（code/cascade/all/multi-gpu 四级自检，接入 CI 的 code 级）；
- 新增 [REPRODUCING.md](../REPRODUCING.md)；
- 新增 `scripts/prepare_external.py` + `scripts/pack_external_bundle.sh`（ModelScope 优先的外部资产
  准备/离线打包；已实测 code bundle 打包/解包与 CosyVoice 补丁检测）；
- 新增 `config/model_revisions.json`（固定 revision + 关键文件 sha256）、`THIRD_PARTY_LICENSES.md`、
  `licenses/`（23 个许可/模型卡/清单），以及 `docs/model-sources.md`；本地权重哈希与 ModelScope
  固定 revision 文件哈希逐一比对通过；`download_models.py` 默认用锁文件 revision 并支持 `--verify`。

**仍需补齐（按优先级）**

| 优先级 | 缺口 | 影响 | 建议 |
|---|---|---|---|
| **P0** | SimulS2ST-Omni 权重不在 ModelScope（HF-only） | 仅 ModelScope 无法直接获取 | 用 `pack_external_bundle.sh` 离线带入或上传内部 ModelScope 镜像；脚本已支持 |
| **P0** | 四个代码仓库不在 ModelScope | 仅 ModelScope 无法 clone | `pack_external_bundle.sh` + `prepare_external.py --code-bundle/--code-model`；`--allow-git` 仅限能出公网 |
| **P0** | 外部 Python env（Cosy/Seamless/Simul）依赖不在 ModelScope；无完整 lockfile | 仅 ModelScope 无法从零 pip 安装；版本漂移 | 内部 PyPI/离线 wheels/预置 venv；导出各环境 lock；记录 CUDA/torch 组合 |
| **P1** | 官方 Confucius4-R2T2 `MODEL_LICENSE` 未归档 | 对外分发/合规风险 | 从可访问 GitHub 的机器带入 `licenses/Confucius4-R2T2.MODEL_LICENSE`；当前为 MISSING 说明 |
| **P1** | 项目自身 LICENSE 未定 | 分发/合规风险 | 项目负责人选择并补 LICENSE；第三方已归档 `licenses/` |
| **P1** | 基准原始用例丢失、历史数字不可逐毫秒复现 | 旧数字对照误导 | 固定 fixtures（已做）并标注历史口径；保留真人同源 A/B |
| **P2** | 无 GPU 集成 CI；多卡真实验收缺失 | 不能证明真实多卡/OOM | 增加可选 GPU runner 验收；记录 3/8 卡验收报告 |
| **P2** | 外部目录布局仍默认 `~/Audio`（部分脚本/systemd 假设） | 迁移成本 | 统一 `SIMUL_HOME`/路径 env 与配置模板 |

### 9.10 上机前自检清单

```bash
# 一键自检（推荐；逐项 PASS/WARN/FAIL，不打印 token）
./scripts/preflight_check.sh --level code        # 代码/Python
./scripts/preflight_check.sh --level cascade     # 单卡级联 + P1 资产
./scripts/preflight_check.sh --level all         # 五模式全量（含外部工作区）
./scripts/preflight_check.sh --level multi-gpu   # 3/8 卡目标（单卡会 FAIL）
./scripts/preflight_check.sh --level cascade --run-tests
.venv/bin/python scripts/prepare_external.py --list-sources   # 权重/代码来源与 ModelScope 可用性

# 等价手工核对（脚本已覆盖，便于排障）
nvidia-smi; nvcc --version; gcc-13 --version; cmake --version; ninja --version
ollama --version; systemctl is-active ollama || true
.venv/bin/python -c "import torch,transformers,modelscope; print(torch.__version__, transformers.__version__)"
.venv/bin/python -c "import json; print(json.load(open('models/download_manifest.json')))"
curl -fsS http://127.0.0.1:8765/api/ready
./scripts/acceptance_check.sh
curl -fsS http://127.0.0.1:8765/api/multi-gpu/status
```

逐项核对：模型/外部工作区是否齐全、库版本是否与本页 §9.4 一致或已重新验证、许可是否允许
使用/分发、目标 GPU 架构是否已重建 audio.cpp、测试/验收输出是否保存。自检通过后仍需跑
`acceptance_check.sh`、`frontend_smoke.py` / `frontend_portal_smoke.py` 与真实会话。

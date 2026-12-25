# 远程服务器生产部署指南

本指南把当前单机同传系统部署到一台可远程访问的 Linux + NVIDIA GPU 服务器。
> 多卡/弹性调度（8×4090、仅 3 张卡可用、空闲 TTL 卸载）见
> [多卡弹性门户（P1）](multi-gpu.md)；本页描述传统单卡 profile 切换路径。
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
python3 scripts/download_models.py all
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
- 远程网络会增加 RTT；本机基准为 P50 0.87 秒，远程应以 1–2 秒预算验收。
- 默认只有共享访问令牌；多卡门户可选 `SIMUL_USER_TOKENS` 提供命名用户和会话数配额，
  但仍没有细粒度权限/角色、审计持久化、按 GPU 时长或优先级配额；适合小规模
  个人/团队。要做完整账号体系需要额外认证层。
- 评测、模型 A/B 与质量改进的路线见 [production-plan.md](production-plan.md)。

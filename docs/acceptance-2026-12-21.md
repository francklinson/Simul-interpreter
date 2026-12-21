# 2026-12-21 生产验收记录

结论：本地生产已切换到 **Qwen3-ASR-1.7B + audio.cpp Qwen3-TTS-0.6B 流式 +
Hy-MT2-7B Q4（Ollama）**，质量、延迟和显存均通过本轮开源评测；远程 HTTPS、
应用访问令牌、登录 cookie、WebSocket、TTS PCM 和观测接口已通过本地链路验证。
其余生产化工作（多用户调度、实际远程服务器域名/证书切换）仍需要目标环境信息。

详细数据：[evaluation.md](evaluation.md)、[performance.md](performance.md)、
[deployment.md](deployment.md)。

## 生产配置

| 组件 | 当前配置 | 端口 |
|---|---|---|
| 网关 | Qwen3-ASR-1.7B；Python Qwen3-TTS-0.6B 回退 | 8765 |
| MT | `simul-interpreter-mt.service` → `simul-hy-mt2-7b-q4` → Ollama | 8002 / 11434 |
| TTS 主路径 | audio.cpp Qwen3-TTS-0.6B 流式 PCM；1.7B 可选质量档 | 8093 |
| 反向代理（远程） | Caddy TLS + 应用登录令牌；示例见 `deploy/` | 80/443 或 8443 |
| 就绪 | `/api/ready`；`ready=true`、`degraded=false` | — |

默认：VAD `balanced`（550 ms 静音确认、5.5 s 最大片段）；MT 上下文和术语表
可选但默认关闭；TTS 发音词典可选。当前本机访问未开启 `SIMUL_ACCESS_TOKEN`，
远程部署必须设置。

## 质量 A/B 摘要

| 项目 | 基线 | 新配置 | 结论 |
|---|---:|---:|---|
| ASR FLEURS 5 语言宏平均主指标 | 0.0638 | 0.0446 | -30.1% 相对误差 |
| MT chrF（FLORES-200，12 方向） | 45.83 | 47.49 | +1.66 |
| MT BLEU 宏平均 | 29.91 | 32.37 | +2.46 |
| MT COMET（1,200 句） | 0.8751 | 0.8849 | 12/12 方向提升 |
| 术语表遵循（IFMTBench 938 条 / 4,985 术语） | 20.76% | 76.27% | 术语表接口有效，但默认关闭 |
| TTS ASR 回听宏平均（100 句/语言，生产 ASR 1.7B） | 1.7B：0.0364 | 0.6B：0.0280 | 默认取 0.6B；1.7B 保留可选 |
| 本机端到端首音 P50 | 829.8 ms（0.6B 基线） | 865.2 ms（TTS 1.7B 质量档测得） | 仍在 1 秒内 |
| 端到端首音 P90 | 929.0 ms | 923.8 ms | 满足 1–2 秒远程预算 |
| 三服务显存合计 | 10,794 MiB | 13,642 MiB | 低于 20 GiB 目标 |

ASR 各语言、MT 各方向、COMET 置信区间、TTS 100 句细节、原始 JSON 均见
[evaluation.md](evaluation.md) 和 `docs/benchmarks/`。

## 生产化能力

- **观测**：`/api/health`、`/api/ready`、`/metrics`；会话/阶段延迟/首音/错误/
  TTS 模式/ASR 空结果/PCM 块和 GPU 显存/利用率（`nvidia-smi` 5 秒刷新）。
- **安全**：`SIMUL_ACCESS_TOKEN` 登录页、HMAC 会话 cookie、API Bearer、
  WebSocket cookie 认证；Caddy 只做 TLS/反向代理；无令牌时不启用认证，文档要求
  远程必须设置。
- **远程**：Caddyfile 公网/内网模板、Docker Compose（Caddy）、systemd 用户服务、
  Ollama 系统服务、就绪/排障和回退说明。
- **质量能力**：Hy-MT2 术语表/跨句背景接口、TTS 文本清理和发音词典、VAD 三档、
  TTS/ASR 质量档与回退、`/api/ready` 降级判断。
- **发布检查**：`./scripts/acceptance_check.sh`（服务、模型、就绪、指标、测试）。

## 已验证

- 13 个单元测试通过（文本清理、MT prompt、访问令牌、Ollama 后端控制 token 清理）；
- 三个用户服务 + Ollama 服务 active，`/api/ready` 返回 ready；
- 本机 5 用例 × 3 轮端到端基准（TTS 1.7B 质量档；最终 0.6B 首音更低）；
- FLEURS ASR A/B、FLORES-200 MT A/B（chrF/BLEU/COMET）、TTS 100 句回听 A/B；
- IFMTBench 术语表遵循：938 条、4,985 术语，20.76% → 76.27%；
- 用 Caddy 2.11.9 `tls internal` + 临时 `SIMUL_ACCESS_TOKEN` + headless Chrome
  假麦克风验证了登录、cookie、WebSocket、VAD 分段、TTS PCM 和浏览器帧，无 JS/网络
  错误；验证后移除了临时令牌；
- 临时 7B 模型曾与 1.8B 同时常驻做 A/B，最终只保留 7B，释放约 4.4 GiB；
- Ollama `keep_alive=-1` 使 7B 模型 `UNTIL Forever`。
- 停掉 audio.cpp 时 `/api/ready` 仍为 200、`ready=true/degraded=true`，WebSocket
  会话自动走 Python TTS 0.6B 并返回音频；停掉 MT 适配器时 `/api/ready` 返回
  503、恢复后回到 200。

## 已知限制

- 仍是单会话；多用户需要队列/worker/GPU 调度，本轮没有直接去掉会话锁。
- 没有内部业务数据，评测使用 FLEURS validation、FLORES-200 test、IFMTBench 和
  COMET；TTS 仍缺少人工 MOS。
- 远程服务器实际域名、DNS、证书和公网/内网切流需要目标服务器信息；本地验证
  不能替代真实网络 RTT 测试。
- MT 上下文提示已实现但默认关闭且尚未做对话域验证；术语表已通过 IFMTBench 验证，
  默认仍需显式配置。
- TTS 100 句/语言（生产 ASR 1.7B）回听宏平均：0.6B 0.0280 低于 1.7B
  0.0364，0.6B 在 en/zh/fr 更低、1.7B 在 ja 更低；句级配对 CI 仍跨 0，
  最终默认取 0.6B，1.7B 保留为可选质量档，人工听感仍待评测。

## 本机试用记录

- 2026-12-21 晚在本机浏览器试用当前默认配置，用户反馈整体效果良好。
- 当前仍是本机无令牌试用模式；远程试用需要先启用 `SIMUL_ACCESS_TOKEN` 和
  Caddy HTTPS。

## 复核命令

```bash
cd ~/Audio/simul-interpreter
./scripts/acceptance_check.sh
.venv/bin/python -m unittest discover -s tests
tail -n 30 docs/evaluation.md
```

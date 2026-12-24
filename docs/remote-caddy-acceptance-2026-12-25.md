# Caddy + token 远程形态验收（2026-12-25）

用本机 **Caddy v2.11.9**（`~/.local/bin/caddy`）做 TLS 终止与反向代理，验证修复后的
认证、cookie、WebSocket、Origin、限流、模式切换与流式链路在反代形态下工作正常。
这是 **localhost + `tls internal`** 的本地远程形态模拟，不是公网域名 / ACME 验收；
公网部署仍需按 [deployment.md](deployment.md) 使用真实域名并确认 CA 信任。

## 环境

- Caddy 配置（已沉淀为 [deploy/Caddyfile.local-8443.example](../deploy/Caddyfile.local-8443.example)）：

  ```caddyfile
  {
      admin off
      auto_https disable_redirects
  }
  https://localhost:8443 {
      tls internal
      reverse_proxy 127.0.0.1:8765
      encode zstd gzip
  }
  ```

- 网关：`cascade-stream` profile，临时 `SIMUL_ACCESS_TOKEN` 写入
  `~/.config/simul-interpreter.env`（`0600`），由单元 `EnvironmentFile` 加载。
- Caddy 内部根证书未能自动安装（`caddy trust` 需要 sudo），本次用
  `curl --cacert ~/.local/share/caddy/pki/authorities/local/root.crt` 与 Python
  `ssl.create_default_context(cafile=...)` 验证；浏览器可临时 `--ignore-certificate-errors`
  或导入根证书。真实公网域名走 ACME，不需要这一步。
- 测试后已停止 Caddy、删除临时 token env、把网关恢复为无认证 `cascade-stream`。

## 结果

| 检查 | 结果 |
|---|---|
| `GET https://localhost:8443/` | 200，登录页标题「本地同声传译 · 登录」 |
| 未认证 `GET /api/health`（经 Caddy） | **401** |
| 匿名 `GET /api/ready` | **200**，`cascade_stream_ready=true` |
| 错误 token 登录 | 401；连续 5 次失败后第 6 次 **429**（Caddy 传入的 XFF 生效） |
| 正确 token 登录 | 200；`Set-Cookie: simul_session=…; HttpOnly; Max-Age=43200; Path=/; SameSite=strict; Secure` |
| 会话 cookie 访问 `/api/health` | 200 |
| Bearer 访问 `/metrics` | 200（含 `simul_gpu_memory_used_mib`） |
| `GET /logout` / `POST /logout` | 405 / 303 |
| `wss://localhost:8443/ws/stream` 无 cookie | 403（accept 前拒绝） |
| `wss://…` 错 Origin（有 cookie） | 403 |
| `wss://…` 正确 Origin + cookie | 101，收到 `ready` |
| 经 Caddy 完整流式会话（中文 7.44s → 英文） | 首段 3.29s，首音 **3.466s**；5 段 source/translation/tts_end 完整，`done` 正常 |
| 经 Caddy 模式切换（Bearer） | stream→cascade 10s → simul 20s → cosyvoice 14s → stream 6s；每次切换后未认证 `/api/health`=401、匿名 `/api/ready`=200、认证 `/api/health`=200 |

首音与直连的 3.486–3.489s 基本一致，本地环回下 Caddy 开销可忽略；公网需另计 RTT。

## 结论与注意

- 应用内 token、`Secure` cookie、`POST /logout`、Origin 校验、登录限流、XFF 信任、
  四 profile 切换在 Caddy 反代形态下均按预期工作。
- **公网部署前仍需**：用真实域名做一次 ACME 证书 + 远程客户端验收；确认
  `SIMUL_ACCESS_TOKEN` 已写入 env、`~/.config/simul-interpreter.env` 权限 600；
  若反代不在本机需 `SIMUL_TRUST_PROXY=1`；如 Host/Origin 被改写需设置
  `SIMUL_ALLOWED_ORIGINS`。
- 本记录不替代之前四个 profile 的本机 `acceptance_check.sh` 验收；本轮通过 Caddy
  验证了认证与切换，服务层验收见各 profile 记录与 `code-review-fixes-2026-12-24.md`。

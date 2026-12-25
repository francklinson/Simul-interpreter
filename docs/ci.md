# CI、ruff / mypy 与前端冒烟（2026-12-25）

## 本地一键检查

```bash
cd ~/Audio/simul-interpreter
./scripts/ci_check.sh                                  # ruff + mypy + 单测 + JS/Shell 语法
RUN_FRONTEND_SMOKE=1 CHROME_BIN=/opt/google/chrome/chrome ./scripts/ci_check.sh
```

`ci_check.sh` 依次执行：

1. `ruff check app tests scripts`（配置见 `pyproject.toml`：`E4/E7/E9/F/I`，line-length 120）
2. `mypy app`（增量配置；`ignore_missing_imports=true`，第三方/旧模块未强制 strict）
3. `python -m unittest discover -s tests`（131 tests）
4. `node --check app/static/app.js`
5. 所有 `scripts/*.sh` 的 `bash -n`
6. 可选：`scripts/frontend_smoke.py`（无模型依赖的浏览器冒烟）
7. `scripts/preflight_check.sh --level code`（代码/环境自检 code 级；见 REPRODUCING.md）

本地工具版本：ruff 0.17.8、mypy 2.5.0、Playwright 1.66.1（`.venv` 中安装；
见 `requirements-dev.txt`）。CI 依赖见 `requirements-ci.txt` + 单独安装 CPU torch。

## GitHub Actions

[.github/workflows/ci.yml](../.github/workflows/ci.yml) 在 push / PR / 手动触发时：

- Ubuntu + Python 3.12 + Node 22；
- 安装 CPU `torch==2.7.1`（避免拉 CUDA wheel）、`requirements-ci.txt`、
  `requirements-dev.txt`、`playwright install --with-deps chromium`；
- 分步运行与 `scripts/ci_check.sh` 等价的检查（ruff、mypy、单测、JS、Shell、前端冒烟、
  preflight code 级），任一步失败时 Actions 步骤名可直接定位；本地仍可用一键 `ci_check.sh`。

**状态**：首次推送（`1d34a28`）的 Actions 检查步骤失败；定位到无模型/外部工作区时
`test_gateway_security` 依赖 `cascade-stream` 已安装的旧假设，已改为 patch `SUPPORTED_MODES`；
workflow 也拆成与 `ci_check.sh` 等价的分步检查。后续推送 **`74208f1` 的 Actions 已通过**
（run `51799511297`，checks: success；无步骤失败）。无模型/外部工作区的单测模拟（隐藏
`models/`、`~/Audio/cascade-research`、`~/Audio/e2e-repro`）本地也通过（131 tests，2 skipped）。

## 前端冒烟 `scripts/frontend_smoke.py`

- 不启动真实网关/模型：脚本起一个本地 stub HTTP server，提供 `app/static` 与
  `scripts/fixtures/frontend_config.json`（记录自当前 `cascade-stream` profile 的
  `/api/config`）；避免 CI 需要 GPU/模型。
- 用 Playwright 无头 Chromium（或 `CHROME_BIN=/opt/google/chrome/chrome`）加载页面并断言：
  - `cascade-stream` 模式选中、`modeReady()`=true、开始按钮可用、TTS 固定开启且禁用、
    试听按钮隐藏、音色可见、流式提示/状态正确；
  - P1-2 回归：先 `suspendStreamPlayer()` 再送 PCM，隐藏 `<audio>.paused=false`、
    AudioContext=`running`，且 `pcmStreamMode()` 在 CosyVoice 状态为 true；
  - P1-8 回归：3 字节 + 1 字节 PCM 分块 carry 1→0，调度两段；
  - 无 pageerror / console error。
- 不覆盖：真实麦克风/WebSocket/服务端模式切换；那些由运行态 CDP 验收与
  `tests/test_gateway_security.py` 等覆盖。P1-7（音频队列失败）仍无自动化浏览器用例。
- 排队 UI 的实机冒烟单独提供：`CHROME_BIN=... .venv/bin/python
  scripts/frontend_queue_smoke.py`（需要运行中的网关、假麦克风；验证 A active、B 排队/取消、
  A 停止后 B 自动轮转；不放入 GitHub CI 的 stub job；门户 P1 下同样通过）。
- 多卡门户 P1 的 UI 冒烟：`CHROME_BIN=... .venv/bin/python scripts/frontend_portal_smoke.py`
  （需要运行中的 `use_multi_gpu_stack.sh`；验证五模式同页、切模式不重载、冷启动 loading/
  「取消启动」、stream active/stop、模式说明图示、管理面板/手动卸载，无 console/page error）。

## 当前检查结果（2026-12-25）

- `ruff check app tests scripts` → All checks passed
- `mypy app` → Success: no issues found
- `unittest discover -s tests` → **131 passed**（多卡：scheduler 25、specs 17、runtime 7、
  portal 8、quota 6、auth 12；其余为原五模式测试）
- `node --check app/static/app.js`、`bash -n scripts/*.sh` → 通过
- `scripts/frontend_smoke.py`（系统 Chrome）→ `FRONTEND_SMOKE_OK`
- 多卡门户（单卡 3090）：`acceptance_check.sh` portal 分支通过；`frontend_queue_smoke.py`、
  `frontend_portal_smoke.py` → `FRONTEND_QUEUE_SMOKE_OK` / `FRONTEND_PORTAL_SMOKE_OK`
- 管理/配额实测（单卡）：管理面板与 `/api/multi-gpu/*` 预加载/卸载通过；`alice`/`bob` 命名
  token 登录、alice 二次启动被配额拒绝、bob 排队并在 alice 停止后自动 active 通过
- P2 共享推理层实测（单卡）：stream+cosy 同时 ready 共置（约 21.1GB）；cascade shared 正常；
  TTL 后 infra 停止、GPU 回到 1.3GB；管理面板 5 卡；3 卡装箱由 scheduler 模拟测试覆盖
- 复现自检：`preflight_check.sh --level code` PASS（含 `config/model_revisions.json` 与
  `licenses/` 检查；当前唯一 WARN 是官方 Confucius `MODEL_LICENSE` 待补）；
  `--level cascade` / `--level all` PASS（WARN：`download_manifest.json` 未生成、env 文件缺失；
  `--level multi-gpu` 在单卡上按预期 FAIL）
- 外部资产脚本：`prepare_external.py --list-sources` / `--dry-run` 通过；`pack_external_bundle.sh
  --code-only` 生成 141MB code bundle，并用 `prepare_external.py --code-bundle` 实测解包/
  CosyVoice 补丁检测通过（未实际重下 18GB Simul 权重/21GB 项目权重）
- GitHub Actions：`74208f1` → run 51799511297 **success**；`f6eaaae` → run 51799751944
  **success**；`878690c` → run 51800960089 **success**；`979c53d`（含 preflight 步骤）→
  run 51802413788 **success**（14 个检查步骤，含 `Preflight self-check (code level)`）。

## 后续

- 逐步收紧 mypy（按模块开启 `disallow_untyped_defs` / `check_untyped_defs`）并加
  `ruff format --check`；当前先确保网关层零错误。
- 扩充前端冒烟覆盖 P1-7 队列失败、模式切换与登录页；当前 fixture 是单 profile 快照；
  多卡门户另用 `frontend_portal_smoke.py` 做真门户冒烟（需 GPU/模型，不入 stub CI）。
- 多卡 P2 共享推理层已实现；后续：拆 ASR/Cosy/Seamless worker、每模式副本/并发、真实 8×4090/3 卡验收（见 docs/multi-gpu.md）；
  管理面板后续可加 TTL 编辑、事件持久化/审计、每用户时长/优先级配额。
- 给 `scripts/frontend_smoke.py` 增加可选真实网关模式（`--url`），用于发布前回归。

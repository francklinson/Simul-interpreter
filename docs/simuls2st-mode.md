# 端到端 SimulS2ST-Omni 模式

本页说明新增的 **端到端 SimulS2ST-Omni（中英）** 模式。它复用现有网页、麦克风/
耳机选择、流式播放器和 8765 网关，不沿用 SimulS2ST 自带的 Chrome 扩展或独立前端。

![SimulS2ST-Omni 模式页面](images/simuls2st-mode-2026-12-23.png)

上图为 headless Chrome + 假麦克风对 `Nice to meet you` 中文发音的实测页面：模式、
目标语言、译文和播放状态都走原有前端。

## 能做什么

- 仅支持 **中文 → 英语**、**英语 → 中文** 两个方向。
- 选择目标语言后，源语言自动确定为另一种：
  - 目标「英语（中文→英语）」→ 模型方向 `zh2en`
  - 目标「中文（英语→中文）」→ 模型方向 `en2zh`
- 浏览器仍只连接 `http://127.0.0.1:8765`；页面「翻译模式」增加
  「端到端 SimulS2ST-Omni（中英）」。
- 没有源语言选择、音色选择、仅字幕开关；端到端模式固定生成译文语音，字幕只有译文。
- 模式选择会保存在浏览器本地设置中；服务不可用时该选项禁用。
- 当级联模式不可用（例如当前 Simul profile 下 MT 未启动）且 Simul 可用时，页面首次
  加载会自动切到 Simul 模式，避免停在「翻译模型加载中」；也可手动切回级联。

## 链路

```
浏览器
  └─ /ws/stream (mode=simul)
       └─ gateway 8765（现有前端、鉴权、会话锁、播放协议）
            └─ WebSocket (二进制协议, 本机 127.0.0.1:8766)
                 └─ SimulS2ST-Omni demo server
                      ├─ Qwen2.5-Omni-3B Thinker + OmniTalker
                      └─ VoiceBox + Vocos（24 kHz 波形解码）
```

网关适配器是 `app/simul_session.py`；模型服务是外部工作区
`~/Audio/e2e-repro/simuls2st` 中的官方 `demo.server`（未修改模型代码）。

音频路径：

- 浏览器 16 kHz / 32 ms 采集帧 → 网关聚合成 **200 ms** 批量发给模型；
- 模型返回 24 kHz int16 PCM，网关原样转成浏览器现有流式播放协议（`tts_start` /
  `pcm` / `tts_end` / `done`）；
- 文本按 `translation` 事件更新同一个条目；中文片段直接拼接，英文片段按需补空格；
- 停止时网关发送 EOS，等模型收尾完成后才给页面 `done`。

## 模型与运行环境

- 代码：`hasaki321/SimulS2ST-Omni` @ `6b59171`，MIT；
- 权重：`HA-SA-ki/SimulS2ST-Omni` 18.85GB，Apache-2.0；已通过 `MANIFEST.sha256`
  全量校验；
- 独立 Python 3.12 环境：`~/Audio/e2e-repro/simuls2st/envs/inference`
  （torch 2.7.1+cu128、transformers 4.52.3、peft、simuleval 1.1.4 等）；
- 演示服务默认 4 beams、L=2，监听 `127.0.0.1:8766`；模型加载约 8 秒；
- 3090 实测：Simul 服务单独峰值约 14.9GB；与现有网关（Qwen3-ASR 1.7B +
  Qwen3-TTS 0.6B）一起峰值约 **21.3GB / 24GB**，剩余约 2.7GB。

## 部署与 24GB 约束

当前机器有两个互斥的运行栈：

| 栈 | 组成 | 约显存 |
|---|---|---:|
| **Simul 栈** | `simul-interpreter-simul.service` + `simul-interpreter-simul-gateway.service` | ~21.3GB |
| **原有级联/Seamless 栈** | gateway + MT + audio.cpp + Seamless（按需） | ~21GB（含 Seamless） |

RTX 3090 24GB **不能同时运行**两套栈中的完整服务。因此新增独立的
`simul-interpreter-simul-gateway.service`（只 Want Simul 服务，不 Want MT/Seamless），
并保留原有 `simul-interpreter.service` 不动。两套网关都使用 8765 端口，设计为二选一。

常用命令：

```bash
cd ~/Audio/simul-interpreter

# 切到 Simul 栈（只影响本次运行）
./scripts/use_simul_stack.sh

# 切回级联 / Seamless 栈（只影响本次运行）
./scripts/use_cascade_stack.sh

# 把当前选择设为开机默认（会改变 enablement）
./scripts/use_simul_stack.sh --enable
./scripts/use_cascade_stack.sh --enable
```

说明：

- 不带 `--enable` 时不会修改原有服务的开机自启；这次操作只停止/启动当前会话的服务。
- 切到 Simul 栈时脚本会同时执行 `ollama stop simul-hy-mt2-7b-q4`，因为 Ollama 的
  `keep_alive=-1` 会让 MT 模型继续占着约 6GB 显存；不卸载的话 Simul 栈会 OOM。
- 当前部署状态以 `systemctl --user is-active` 和
  `curl http://127.0.0.1:8765/api/config` 的 `simul.available` 为准。
- Simul 栈的网关仍加载 Qwen3-ASR 1.7B / Qwen3-TTS 0.6B 作为级联引擎（现有代码共享），
  但 MT 与 Seamless 未启动，因此级联/Seamless 模式不可用；这是 24GB 单卡的取舍。
- 要让 Simul 与完整级联/Seamless 同时可用，需要更大显存或把网关改造成按模式懒加载；
  当前没有做这个改造。

服务单元：

```text
systemd/simul-interpreter-simul.service          模型服务（8766）
systemd/simul-interpreter-simul-gateway.service  8765 网关（Simul profile）
```

日志：

```bash
journalctl --user -u simul-interpreter-simul -u simul-interpreter-simul-gateway -f
```

## 已验证的内容

- 单元测试：`tests/test_simul_mode.py`（方向映射、中英文文本拼接、24 kHz PCM 转发、
  `tts_end`/`done` 幂等）；原有 `tests/test_e2e_mode.py` 仍通过。
- 网关端到端 WebSocket 冒烟：
  - zh→en 输入「很高兴认识你」→ 文本 `Nice to meet you,`，输出 1.2s / 24 kHz；
  - en→zh 输入英文 3.2s → 文本「今天天气很好。我们去公园散步吧。」，输出 2.8s / 24 kHz；
- 真实 headless Chrome + 假麦克风：
  - 页面切到 Simul 模式后目标列表只有「英语（中文→英语）」「中文（英语→中文）」；
  - 点击开始后 `modeChip` 显示 `SimulS2ST → … · 同传中`，字幕出现 `Nice to meet you.`；
  - 点击停止后恢复 `开始同传`，无 banner 错误；
- 端到端延迟（模型侧、L=2）：zh→en first_audio 约 2.18s，en→zh 约 2.00s；
  通过网关 + 32ms 采集帧时 en→zh first_audio 约 2.78s。首音包含 2s 缓冲；
  比级联 0.87s 慢，属于质量/延迟权衡。

## 限制

- 只覆盖中/英；不支持日语、其他语种、中文方言，也没有源语言自动识别。
- 不保留级联的源语言、TTS 音色和仅字幕模式；不显示源文字幕（模型只给译文）。
- 本机只验证了 2 个短样本、4 beams、L=2；没有做长音频、多轮、多说话人、L=1、
  与级联同机质量对照或大样本 BLEU/COMET/ASR-BLEU/SIM 评测。
- 模型仍只覆盖中文↔英文；多语言/中文方言/日语继续使用原有级联。
- 端到端输出由 SimulS2ST 模型直接生成，没有级联的逐段说话人/音色控制。
- 研究模型；权重 Apache-2.0、代码 MIT。模型效果和延迟仍以本机实测为准。

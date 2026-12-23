# 端到端 SimulS2ST-Omni 模式

本页说明新增的 **端到端 SimulS2ST-Omni（中英）** 模式。它复用现有网页、麦克风/
耳机选择、流式播放器和 8765 网关，不沿用 SimulS2ST 自带的 Chrome 扩展或独立前端。

![SimulS2ST-Omni 模式页面](images/simuls2st-mode-2026-12-23.png)

上图为 headless Chrome + 假麦克风连续播放两段中文（「我儿子买了一大串香蕉」+
「今天天气很好，我们去公园散步吧」）的实测页面：VAD 切成两个条目，译文正常，
没有递归复读；模式、目标语言和播放状态都走原有前端。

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

- 浏览器 16 kHz / 32 ms 采集帧 → 网关用现有 Silero VAD 切成语音段（默认静音
  550 ms 结束、单段最长 5.5 s，含 280 ms 预卷）；
- 每个语音段开一个独立的 SimulS2ST 上游连接；语音帧实时聚合成 **200 ms** 批量
  发给模型，段尾保留 VAD 约 550 ms 的短尾（模型最终 chunk 需要）后发送 EOS；
  长静音不会送入模型；
- 模型返回 24 kHz int16 PCM，网关原样转成浏览器现有流式播放协议（`tts_start` /
  `pcm` / `tts_end`）；每个语音段使用自己的 `id`，对应页面上的一个新条目；
- 文本按 `translation` 事件更新当前条目；中文片段直接拼接，英文片段按需补空格；
- 只有用户点「停止同传」时网关才给页面 `done`；每段结束只发该条目的 `tts_end`。

## 之前为什么会“递归增长”（已修复）

2026-12-23 21:25 的用户会话暴露了这个问题：说话结束后没有按停止，模型继续收到
麦克风的静音，输出从 `My son bought a whole bunch of bananas.` 逐段变成
`A bunch of bananas.`、`I bought a bunch of bananas.`，最后越来越长。

原因有两层：

1. **适配层（主因）**：旧版 `SimulSession` 把浏览器持续采集的 PCM（包括说话后的
   全部静音）一直喂给模型，直到用户点停止才发 EOS。SimulS2ST 的官方
   `file_client` 是“一段语音 + EOS”的模式；它没有为用户持续静音做保护。
2. **模型本身（弱点）**：模型带 `history_window_turns=28` / `overlap=16` 和
   `prompt_generated_chunks=1`，在长静音时会自条件复读自己上一段的输出；内置的
   `repetition_penalty=1.2` / `no_repeat_ngram_size=5` 挡不住 4 词短语循环。

用无回声的纯音频文件即可复现，不依赖扬声器回声：输入 3.84s 中文 + 30s 静音，
旧版输出会从 `It's a nice day today...` 递归增长到 `Is there a park near here? ...
Let's go!`；修复后只输出一句并在 5 秒内结束。完全静音 3 秒也不再产生
`In 2008...` 这类幻觉。

修复策略不是改模型权重，而是在网关做 **VAD 分段 + 每段 EOS + 每段新上游**：
长静音不再进入模型，每段最多带 VAD 自己约 550 ms 的短尾。浏览器会话和流式播放
保持不变，用户可连续说多句；只是相邻语音段不再共享 Simul 的对话历史。

如果使用**外放扬声器**，译文仍可能被麦克风拾取并作为新语音段再次翻译（声学回声，
与静音不同）。Simul 模式现在会开启浏览器 `echoCancellation`，界面也提示优先使用
耳机；但这不能替代物理隔音。

## 模型与运行环境

- 代码：`hasaki321/SimulS2ST-Omni` @ `6b59171`，MIT；
- 权重：`HA-SA-ki/SimulS2ST-Omni` 18.85GB，Apache-2.0；已通过 `MANIFEST.sha256`
  全量校验；
- 独立 Python 3.12 环境：`~/Audio/e2e-repro/simuls2st/envs/inference`
  （torch 2.7.1+cu128、transformers 4.52.3、peft、simuleval 1.1.4 等）；
- 演示服务默认 4 beams、L=2，监听 `127.0.0.1:8766`；模型加载约 8 秒；
- 3090 实测：Simul 服务单独峰值约 14.9GB；与现有网关（Qwen3-ASR 1.7B +
  Qwen3-TTS 0.6B）一起峰值约 **21–22GB / 24GB**，剩余约 2–3GB。

## 部署与 24GB 约束

当前机器有两个互斥的运行栈：

| 栈 | 组成 | 约显存 |
|---|---|---:|
| **Simul 栈** | `simul-interpreter-simul.service` + `simul-interpreter-simul-gateway.service` | ~21–22GB |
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
  `tts_end` 幂等、VAD 帧门控/预卷/短停顿/多段切分）；全部 24 个测试通过。
- 静音/递归回归：
  - 3.84s 中文 + 30s 静音：修复前递归增长，修复后仅 1 个条目
    `It's a nice day today. Let's go for a walk in the park together.`；
  - 3.04s「我儿子买了一大串香蕉」+ 12s 静音：修复后仅 1 个条目
    `My son bought a large bunch of bananas.`，无追加；
  - 纯 3s 静音：0 个条目，无 `In 2008...` 幻觉；
  - 说话中途点停止：VAD flush + EOS 正常完成当前条目并返回 `done`。
- 连续两句（中文 + 1.5s 停顿 + 中文）→ 2 个条目、2 组 `tts_start`/`tts_end`，
  直到停止才 `done`。
- 网关端到端 WebSocket 冒烟：
  - zh→en 输入「很高兴认识你」→ 文本 `Nice to meet you,`，输出 1.2s / 24 kHz；
  - en→zh 输入英文 3.2s → 文本「今天天气很好。我们去公园散步吧。」，输出 2.8s / 24 kHz；
- 真实 headless Chrome + 假麦克风：
  - 页面切到 Simul 模式后目标列表只有「英语（中文→英语）」「中文（英语→中文）」；
  - 连续两段语音生成 2 个条目，说话结束后字幕不再增长，页面保持「同传中」；
  - 点击停止后恢复 `开始同传`，无 banner 错误。
- 端到端延迟（模型侧、L=2）：zh→en first_audio 约 2.18s，en→zh 约 2.00s；
  通过网关 + 32ms 采集帧时 en→zh first_audio 约 2.78s。首音包含 2s 缓冲；
  比级联 0.87s 慢，属于质量/延迟权衡。

## 限制

- 只覆盖中/英；不支持日语、其他语种、中文方言，也没有源语言自动识别。
- 不保留级联的源语言、TTS 音色和仅字幕模式；不显示源文字幕（模型只给译文）。
- 每个语音段独立开模型会话；相邻段落不共享上下文。连续说话超过 5.5 s 会被 VAD
  切段，可能影响跨句指代和长句完整性。
- 外放扬声器仍可能形成声学回声循环；应优先使用耳机，并确认浏览器/系统 AEC 生效。
- 本机只验证了若干短样本、4 beams、L=2；还没有做长音频、多说话人、L=1、
  与级联同机质量对照或大样本 BLEU/COMET/ASR-BLEU/SIM 评测。
- 模型仍只覆盖中文↔英文；多语言/中文方言/日语继续使用原有级联。
- 端到端输出由 SimulS2ST 模型直接生成，没有级联的逐段说话人/音色控制。
- 研究模型；权重 Apache-2.0、代码 MIT。模型效果和延迟仍以本机实测为准。

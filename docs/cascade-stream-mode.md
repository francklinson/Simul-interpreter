# 级联（流式同传 · 实验）· cascade-stream 模式

![流式级联模式](images/cascade-stream-mode-2026-12-24.png)

页面「翻译模式」新增可选的第 5 个模式：**级联（流式同传 · 实验）**。
它仍是级联（ASR → MT → TTS），但不再等一句话说完再处理：使用
**Confucius4-R2T2** 低延迟流式 ASR，在说话过程中按标点/稳定前缀增量提交，
立即 MT 并流式 TTS，因此**首音可以早于说话结束**。

> 不要和标准级联混淆：标准级联等 VAD 静音确认后整段处理（首音约 0.87s 在说完后）；
> 流式级联按短句提交，首音提前，但译文可能更碎、需要按标点切分。两者都是级联。

## 链路与 profile

```
浏览器 16k PCM → 网关 8765 → audio.cpp live ASR (Confucius4-R2T2, 8094)
                          ← SSE 增量文本
       标点/稳定提交 → Hy-MT2 (8002) → audio.cpp Qwen3-TTS (8093) → PCM 回浏览器
```

独立 `cascade-stream` profile；不加载 Seamless、Python Qwen3-ASR/TTS、CosyVoice：

| 服务 | 端口 | 说明 |
|---|---:|---|
| `simul-interpreter-stream-asr.service` | 8094 | audio.cpp + Confucius4-R2T2，`mode=streaming`，chunk 320ms |
| `simul-interpreter-audiocpp.service` | 8093 | Qwen3-TTS 0.6B 流式 TTS（与标准级联共享 unit） |
| `simul-interpreter-mt.service` | 8002 | Hy-MT2-7B Q4（Ollama） |
| `simul-interpreter-stream-gateway.service` | 8765 | `SIMUL_PROFILE=cascade-stream`、`SIMUL_SKIP_CASCADE=1` |

实测整栈约 **13GB** 显存；`audio.cpp` 需包含 `confucius4_r2t2` 家族（当前重建的
`audiocpp_server` 已包含；旧二进制备份 `audiocpp_server.bak-11937ed`）。

## 启动与切换

```bash
cd ~/Audio/simul-interpreter
./scripts/use_stream_stack.sh          # 只切换当前运行栈
./scripts/use_stream_stack.sh --enable # 设为开机默认
```

其他模式：

```bash
./scripts/use_cascade_stack.sh         # 级联 + Seamless
./scripts/use_cosyvoice_stack.sh       # CosyVoice3 方言/克隆
./scripts/use_simul_stack.sh           # SimulS2ST-Omni
```

页面保留全部五种模式；选择模式时网关自动调用对应 `use_*_stack.sh`、释放旧模型并
重载；最后一次选择为开机默认。流式级联与标准级联/Simul/CosyVoice 互切需要重新
加载页面（约 10–20 秒）。

## 目标/源语言/音色

- 目标：标准级联的 10 种目标语言（中/英/日/韩/法/德/西/意/葡/俄），音色为
  Qwen3-TTS 的 9 个预置音色；选择目标语言和音色与标准级联一致。
- 源语言：沿用 23 个源语言 + 自动识别入口（Confucius 会带语言提示；auto 不带）。
- **主要优化中英文**：Confucius4-R2T2 用中文/英文 1500 小时微调，其他语言为
  跨语言迁移；本机只验证了 **zh→en / en→zh**，其他方向未单独评估。若对质量敏感，
  非中英方向请用标准级联。
- 合成语音在流式模式下固定开启（TTS 开关禁用），因为增量提交的核心价值就是边翻边播。
- 该模式**不提供**方言输出/源音色克隆（那属于 CosyVoice3 模式）。

## 增量提交策略

1. 浏览器 PCM 实时送入 audio.cpp live endpoint；SSE 返回 `transcript.text.delta`
   （append-only）和 `transcript.text.done`。
2. 每次 delta 后，取未提交文本中**最后一个标点**（。！？，；：.!?,;:）之前的整段提交；
3. 若超过约 **0.55s** 没有新文本且未提交片段 ≥4 字，则作为稳定前缀提交；
4. 停止时提交剩余文本并等待最终 ASR `/done`；TTS 结束后发 `done`。
5. 每个提交段是一个独立字幕条目（source + translation + tts_start/pcm/tts_end）；
   不提供未提交的实时 partial 字幕。
6. MT 沿用 `SIMUL_MT_CONTEXT_TURNS`（默认 2）和术语表；增量段之间会带最近上下文。

## 验证记录（2026-12-24）

- 单测 **36 个通过**；`./scripts/acceptance_check.sh` 在 cascade-stream profile 下通过
  （`cascade_stream_ready=true`、`tts_backend=audiocpp`）。
- WebSocket 真实链路（7.44s 中文 → 英文）：
  - 首段 source/translation 约 3.31/3.47s；首音 **3.489s**，**早于语音结束 3.95s**；
  - 共 5 个提交段 3.31/5.26/7.76/9.00/10.05s；前 4 段在语音结束前提交，末段
    “的食草动物。”在结束后提交；
  - 停止后正常 `done`；首段 TTS 首块约 0.02–0.03s。
- en→zh（4.14s 英文）：首段 3.92s，首音 **4.074s**（早于结束 0.066s，接近说完）；
  4.14s 短句的提升有限；长句收益更明显。
- 3s 后中途停止：提交当前未完成文本（“因为远离大陆，哺乳动物无法长途”），正常
  翻译/TTS/done，无卡死。
- 页面（headless Chrome + CDP）：加载后自动选中流式模式，目标/音色可用、试听隐藏、
  TTS 开关固定开启、提示和状态正确；流式 ↔ 标准级联互切自动切换并恢复目标/音色。
- 首音测试为服务已加载后的热态；第一次 ASR/HTTP 请求会有额外冷启动。

## 限制与注意

- **只看字幕**：WS 支持 `tts:false`；此时只要求流式 ASR + MT 就绪，不要求 audio.cpp
  TTS；页面该模式的 TTS 固定开启。`/api/config` 的
  `modes["cascade-stream"].available_without_tts` 表示这一能力。
- **实验模式**：Confucius4-R2T2 仅中英主训练；其他语言未验证；长音频、噪声、多说话人、
  回声外放未系统测试。
- **切分碎片化**：按标点/稳定 0.55s 提交，译文可能被切成短句（示例中“使得巨龟/
  成为克隆群岛主主要/的食草动物。”分成 3 段），这是低首音与整句质量之间的取舍。
  尚不支持稳定前缀重译/字幕修订；若模型修订已提交文本会造成前后不一致。
- **TTS 与识别并行**：首音可能在说话中播放，外放时 TTS 会被麦克风再次拾取；浏览器
  已开启 `echoCancellation`，仍建议使用耳机。
- 需要 `curl`（网关通过全双工管道接 audio.cpp live endpoint）；非浏览器 API。
- 模型与许可证：Confucius4-R2T2 权重为 **NetEase Model Use License**（非 Apache）；
  上线/对外使用前需确认许可。权重、配置和环境位于
  `~/Audio/cascade-research/weights/Confucius4-R2T2`；缺失时模式自动禁用。
- audio.cpp 必须包含 `confucius4_r2t2` 家族；用
  [`scripts/build_audiocpp.sh`](../scripts/build_audiocpp.sh) 重建（默认包含该家族，
  自动探测 GPU 架构），环境说明见 [scripts/research/README.md](../scripts/research/README.md)。
- `config/audiocpp-stream-asr.json` 的模型路径已改为相对路径（相对 `config/`），换机器可
  用 `SIMUL_STREAM_ASR_CONFIG` 或 `SIMUL_STREAM_ASR_HOME` 覆盖；自检：
  `./scripts/preflight_check.sh --level all`。
- 网络/远程部署时，流式级联使用同一条 WebSocket；无需额外暴露 8093/8094/8002。

## 相关

- [升级调研](cascade-upgrade-research-2026-12-23.md)
- [升级结果与流式原型](cascade-upgrade-results-2026-12-24.md)
- [部署与 profile 切换](deployment.md)

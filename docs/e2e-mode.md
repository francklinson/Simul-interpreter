# 端到端 SeamlessStreaming 模式

当前网页支持在「翻译模式」中选择：

- **级联（ASR · MT · TTS）**：原有生产链路，源语言、音色、目标语言 10 种可选。
- **端到端 SeamlessStreaming（实验）**：语音直接翻译为译文语音，目标语言 36 种，
  源语言自动识别；不提供级联的源语言、音色和 TTS 开关。
- **端到端 SimulS2ST-Omni（中英）**：独立的 3090 24GB 可用 E2E 模式，仅中英双向；
  选择目标语言即确定方向，不提供源语言/音色选择。详见
  [SimulS2ST-Omni 模式](simuls2st-mode.md)。
- **级联（流式同传 · 实验）**：可选 cascade-stream profile，Confucius4-R2T2 增量提交，
  首音可在说话结束前出现。详见 [流式级联模式](cascade-stream-mode.md)。
- **级联（方言 / 音色克隆）**：可选 CosyVoice3 级联 profile，支持 17 种中文方言输出
  和源说话人音色克隆。详见 [CosyVoice3 模式](cosyvoice-mode.md)。

五种模式都保留；页面优先使用上次选择。级联和 Seamless 属于同一个级联 profile，
两者在页面内即时切换；Simul、CosyVoice、cascade-stream 与它们互切时，网关会自动
切换服务栈并释放旧模型，页面会在新栈就绪后自动重新加载（约 10–20 秒）。

> 24GB 单卡不能同时运行级联/Seamless 与 Simul 的完整模型；页面选择模式会自动
> 切换并释放旧模型。本文档其余部分描述 SeamlessStreaming 模式；自动切换与显存
> 取舍见 [SimulS2ST-Omni 模式](simuls2st-mode.md)。

## 链路

浏览器只连接网关 `8765`，因此网页登录、WebSocket 鉴权、麦克风/耳机设备选择和
流式播放仍走原有路径：

```
浏览器
  └─ /ws/stream (mode=e2e)
       └─ gateway 8765
            └─ Socket.IO (本机 127.0.0.1:8000)
                 └─ SeamlessStreaming 实时服务（Python 3.9 + fairseq2）
```

SeamlessStreaming 服务在独立虚拟环境中运行，避免旧 fairseq2 栈与级联的
Transformers/Qwen 运行时互相影响。它只绑定本机回环地址，没有网页登录保护；
不要直接暴露到公网。网关侧已有的访问令牌和 Caddy 只保护 `8765` 入口。

## 界面与协议

- 模式选择位于「翻译设置」最上方。
- 端到端模式下隐藏源语言、合成音色、合成语音开关和音色试听；目标语言列表改为
  SeamlessStreaming 的 36 个语音目标。
- 「耳机输出」仍使用原有选择；网关把 16 kHz 译文 PCM 交给浏览器现有流式播放器，
  由浏览器指定 `sinkId` 输出。
- 端到端模式的字幕只有译文。SeamlessStreaming 当前输出的目标文本由模型直接生成，
  没有单独的源文识别结果，因此不显示级联模式的双语源文行。
- 网关把浏览器采集的 512 样本（32 ms）音频帧聚合成 200 ms 再送 Socket.IO；较小的
  帧会导致模型出现重复译文的退化。停止时网关补 2 秒静音让服务 VAD 收尾，再关闭
  Socket.IO 会话。
- 端到端模式默认打开浏览器 `noiseSuppression`，与官方 Seamless Space 一致；
  级联模式仍保持原来的降噪设置。`echoCancellation` 在两种模式下都关闭。

## 启动与验证

SeamlessStreaming 实时服务位于独立工作区：

```bash
systemctl --user status simul-interpreter-seamless.service
curl http://127.0.0.1:8000/
```

服务单元：

```text
systemd/simul-interpreter-seamless.service
```

主工作区只包含网关适配器；完整的 Python 3.9 环境、模型、权重和官方 React 服务在
`~/Audio/e2e-repro/seamless_streaming`。详细复现步骤和当前限制见该目录的
`README.md`，以及 [SeamlessStreaming 复现记录](../../e2e-repro/seamless_streaming/README.md)。
本次复现与测试的完整记录见
[SeamlessStreaming 复现与测试记录](e2e-reproduction-2026-12-22.md)。

本机实测结果：

- 原有级联模式在本次改动后重新跑通，字幕和 TTS 正常。
- 集成页面的端到端模式中文→英文可以返回完整译文文本和 16 kHz 译文 PCM。
- 停止会话后返回 `done`，页面恢复「开始同传」。
- 级联服务和端到端服务同时运行时 GPU 占用约 21 GB。
- 单元测试覆盖 E2E 会话文本分段、PCM 编码和 36 个目标语言；页面模式切换、
  设备选择、停止流程和 200 ms 聚合通过无头浏览器/真实 WebSocket 验证。

## 限制

- SeamlessStreaming 是研究模型，权重为 CC-BY-NC-4.0，仅适合内部研究。
- 不支持单独选择源语言；模型自动识别。中文方言仅明确支持粤语作为源语。
- 日语目标在当前的 SeamlessStreaming 2.5B 权重上不稳定，中文→日语会出现
  `<unk>`、重复词或混合语言；实测同一句中→日，级联得到
  「お会いできて嬉しいです。」，端到端不可用。中译日请使用级联模式。
- 不保留级联的源语言选择、目标音色和仅字幕模式；端到端模式始终生成译文语音。
- 没有级联模式的双语源文字幕。
- 未运行完整 FLEURS 质量评测；当前结论只覆盖链路和冒烟样例。
- 若 8000 服务未启动，选择端到端会自动切换到级联 profile 并启动 Seamless；
  若本机没有 Seamless 工作区，该选项才会在页面中禁用。
- 端到端模式需要额外约 6 GB 显存；和级联同时使用时已接近 24 GB 显卡上限。

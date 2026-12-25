# 级联（方言 / 音色克隆）· CosyVoice3 模式

![CosyVoice3 方言 / 音色克隆模式](images/cosyvoice-mode-2026-12-24.png)

页面「翻译模式」新增可选的第 5 个模式：**级联（方言 / 音色克隆）**。
它仍是级联（ASR → MT → TTS），不是端到端模型；与标准级联的区别是 TTS 改用
[Fun-CosyVoice3-0.5B-2512](https://huggingface.co/FunAudioLLM/Fun-CosyVoice3-0.5B-2512)，
并提供 **17 种中文方言输出** 和 **用源说话人第一段语音做音色克隆**。

## 为什么单独一个 profile

24GB 单卡无法同时放级联 + Seamless + CosyVoice（实测标准级联 + Seamless 约
19.6GB，CosyVoice 还要约 4.4GB）。因此新增独立 profile `cosyvoice`：

| 进程/模型 | 标准级联 profile | CosyVoice profile |
|---|---|---|
| Qwen3-ASR | ✓ | ✓ |
| Hy-MT2-7B Q4（Ollama） | ✓ | ✓ |
| Python Qwen3-TTS 回退 | ✓ | ✓ |
| audio.cpp Qwen3-TTS | ✓ | — |
| SeamlessStreaming | ✓ | — |
| CosyVoice3 0.5B 服务 | — | ✓（端口 8095） |
| 实测显存 | 约 19.6GB | 约 **14.5GB** |

页面保留全部五种模式（级联、Seamless、SimulS2ST、流式级联、CosyVoice3）；选择
模式时仍由 `POST /api/mode` 自动切换 profile 并释放旧模型，跨 profile 切换后页面
自动重载。最后一次选择的服务栈作为开机默认。

## 支持的目标

- **9 种标准语言**：中文（普通话）、英语、日语、韩语、德语、西班牙语、法语、
  意大利语、俄语；**不含葡萄牙语**（CosyVoice3 模型本身不支持 pt）。
- **17 种中文方言**：广东话（粤语）、东北话、甘肃话、贵州话、河南话、湖北话、
  湖南话、江西话、闽南话、宁夏话、山西话、陕西话、山东话、上海话、四川话、
  天津话、云南话。
- 方言目标翻译时，MT 目标统一为中文，再让 CosyVoice3 用目标方言朗读。
  因此这是“**标准中文译文 + 方言音色/口音**”，不是把源文直接翻译成方言文字。
- 源语言仍使用原有 23 种源语言 + 自动识别（含 22 种中文方言输入）。
- 日语目标会先把文本转成片假名再送入 CosyVoice3（模型要求）；其他语言直接用
  原文。TTS 文本规范化（日期/单位/货币等）继续生效。

## 音色克隆

- 打开「**保留源说话人音色**」：用本会话**第一段源语音**作为 CosyVoice3 的
  零样本克隆参考；之后同一会话各段都使用该参考，保持同一说话人音色。
- 关闭：使用 CosyVoice3 自带的默认参考音（`asset/zero_shot_prompt.wav`）。
- 克隆只取第一段；多人/重叠语音、中途换说话人不会自动切换参考，需要新开会话。
- 克隆是本地音色迁移；请只用于已获同意的说话人。参考音频不写入项目目录，也**不再
  跨会话缓存**：CosyVoice 服务在进程启动时创建一个私有临时目录（`0700`），每个请求
  在其中写自己的 `0600` 文件，合成结束（或出错/断开）即删除；服务退出时清理整个
  临时目录。关闭克隆时使用自带默认参考音，不落盘。注意：克隆开启时网关每个提交段
  都会带 `prompt_audio`，所以每一段都会落盘一次（约百 KB、随即删除），这是“不跨段
  缓存”的隐私优先代价。
- 首段源语音同时用于 ASR，因此不需要额外上传或录制参考音频。

本机验证（7.44s 中文源音频）：
- 克隆输出与源说话人的 campplus 余弦相似度 **0.804**，默认参考音为 **0.250**；
  英文目标克隆输出与源说话人相似度 0.728；
- 方言/克隆输出经 Qwen3-ASR-1.7B 回听均可懂（四川话输出回听为对应中文内容）；
- 页面与 WebSocket 端到端均验证（见下文）。

## 启动与切换

```bash
cd ~/Audio/simul-interpreter
./scripts/use_cosyvoice_stack.sh          # 只切换当前运行栈
./scripts/use_cosyvoice_stack.sh --enable # 同时设为开机默认
```

切回其他模式：

```bash
./scripts/use_cascade_stack.sh            # 级联 + Seamless
./scripts/use_simul_stack.sh              # SimulS2ST-Omni
# 或直接在页面「翻译模式」中选择，网关会自动调用对应脚本
```

`use_cosyvoice_stack.sh` 启动：

- `simul-interpreter-mt.service`：Hy-MT2 适配器（共享）；
- `simul-interpreter-cosyvoice.service`：CosyVoice3 TTS 服务（8095）；
- `simul-interpreter-cosyvoice-gateway.service`：网关（8765，profile=`cosyvoice`）。

CosyVoice 服务首次加载约 8s，warmup 后健康检查就绪；profile 切换实测约 10–16s。
页面会显示「正在切换到 CosyVoice3 方言/克隆服务栈…」并在就绪后重载。

## 环境与模型位置

模式是**可选**的：以下路径不存在时 `/api/config` 中 `cosyvoice.supported=false`，
页面会禁用该选项，不影响其他模式。

- 研究/运行环境：`~/Audio/cascade-research/envs/cosyvoice`
- CosyVoice 代码：`~/Audio/cascade-research/repos/CosyVoice`
  - 固定 `transformers==4.51.3`；5.x 会输出乱码。
  - 本地 Qwen2 encoder 以 float32 加载（torch 2.7 下避免 bf16/float matmul 错）。
  - `COSYVOICE_DISABLE_WETEXT=1` 跳过 wetext 在线资源（ModelScope 403 会拖慢启动
    约 40s）；文本规范化由网关 `TTSTextNormalizer` 和 TTS 原生读法承担。
- 权重：`~/Audio/cascade-research/weights/Fun-CosyVoice3-0.5B-2512`（约 6.8GB 磁盘，
  运行时约 4.4GB 显存）。
- 可用环境变量覆盖：`SIMUL_COSYVOICE_HOME`、`COSYVOICE_ENV_DIR`、`COSYVOICE_REPO`、
  `COSYVOICE_WEIGHTS`、`COSYVOICE_DEFAULT_PROMPT`、`SIMUL_COSYVOICE_URL`。
- 若迁移目录，请同步确认 `scripts/run_cosyvoice_server.sh` 与 systemd unit 的默认值。

## 接口

- `GET /api/config` 新增 `cosyvoice` 段：`available`、`supported`、
  `target_languages`（26 项）、`dialects`、`clone_supported`、`service`；
  `modes.cosyvoice` 表示当前 profile 是否可直接用。
- WebSocket `start` 消息在 `mode="cosyvoice"` 时增加：
  - `target_lang`：`zh`/`en`/…（标准语言）或 `zh`（方言）；
  - `dialect`：方言 id（如 `sichuan`），标准语言为空；
  - `clone_voice`：是否用第一段源语音克隆；
  - `source_lang`、`tts` 沿用原有字段；`speaker` 在该模式忽略。
- 网关到 CosyVoice 服务：`POST http://127.0.0.1:8095/synthesize`
  （JSON：`text`、`target_lang`、`dialect`、`prompt_audio`、`stream`），返回
  24kHz 单声道 s16le PCM 流。
- 克隆参考音频以 base64 WAV 传给服务；网关从第一段 VAD 语音生成 16kHz 单声道 WAV。
  服务端不接受/不保留跨请求的参考音频缓存。

## 验证记录（2026-12-24）

- 32 个单测通过；`./scripts/acceptance_check.sh` 在 CosyVoice profile 下通过
  （`cosyvoice_ready=true`、`tts_backend=cosyvoice`）。
- WebSocket 端到端（真实 Qwen3-ASR/Hy-MT2/CosyVoice3）：
  - 中文 → 四川话，克隆开：7.44s 音频首音 7.435s，输出回听正确；
  - 中文 → 英文，克隆开：首音 8.859s，翻译与英文回听正确，相似度 0.728；
  - 中文 → 四川话，克隆关：首音 7.813s，输出可懂；
  - 首段源音频的克隆相似度 0.804 vs 默认 0.250。
- CosyVoice 服务首块约 1.26–1.61s（TTS 自身）；`/synthesize` 流式首块
  1.25–1.61s；完整合成 1.4–2.5s。（首音测试在 VAD fast / MT context=2 成为默认
  之前完成；当前默认下 VAD 约再快 0.16s，后续段可能多约 0.16s 上下文开销。）
- 页面（headless Chrome + CDP）验证：
  - CosyVoice profile 加载后自动选中该模式，目标列表 26 项，克隆开关显示，
    固定音色选择隐藏，服务提示“CosyVoice3 方言/克隆服务已就绪”；
  - 选择「四川话」并关闭克隆后切换到级联：自动切换 profile、重载并变为级联模式；
  - 再从级联切回 CosyVoice：自动切回并恢复上次方言和克隆开关。
- 模式的跨 profile 切换由 `POST /api/mode` 验证：cascade ↔ cosyvoice 约 12–16s，
  simul ↔ cosyvoice 约 14–20s；启动时首音/显存符合上表。

## 限制与注意

- 标准语言 9 种，**没有葡萄牙语**；需要葡语请用标准级联。
- 方言输出是“中文内容 + 方言语音”，不是方言书面翻译；方言字词/口音理解度受
  模型和说话人影响，本机只做了 ASR 回听抽检，未做 MOS。
- 克隆只使用第一段源语音，且只保留一个说话人；多说话人需要分会话。
- 首音比标准级联慢（CosyVoice 首块约 1–1.6s，另加 VAD/ASR/MT）；适合方言/克隆
  场景，不适合追求最低首音的标准 10 语言。
- 该模式不加载 Seamless；需要 36 目标覆盖请切回级联 profile 的 Seamless 模式。
- CosyVoice3 代码/权重为 Apache-2.0；但当前运行环境依赖研究目录中的 patched
  CosyVoice 代码与本地权重，迁移时需一并处理（见上）。
- 旧 audio.cpp 二进制仍支持原 TTS；重建后额外包含 `confucius4_r2t2`，不影响
  audio.cpp TTS/ASR 正常路径。

## 相关

- [CosyVoice3 调研与 P0 结果](cascade-upgrade-results-2026-12-24.md)
- [级联升级调研](cascade-upgrade-research-2026-12-23.md)
- [部署与 profile 切换](deployment.md)

# 本地同声传译

一个完全在本机运行的实时翻译工具：对着耳机麦克风说话，浏览器显示双语字幕，
同时把译文用本机 TTS 合成，并播放到你在页面里选择的耳机输出。

```
耳机麦克风
   │  浏览器采集 16 kHz 单声道 PCM
   ▼
Silero VAD  ──►  Qwen3-ASR 0.6B  ──►  Hy-MT2 1.8B  ──►  Qwen3-TTS 0.6B
   │                                                    │
   └──────────────── 双语字幕 / 网页 ───────────────────┘
                                                        ▼
                                                   耳机输出
```

模型权重下载完成后，推理不访问网络。两个服务都只监听 `127.0.0.1`。

## 当前状态

- 已安装并启动两个用户级 systemd 服务：
  - `simul-interpreter.service`：网页、Qwen3-ASR、Qwen3-TTS，端口 `8765`
  - `simul-interpreter-mt.service`：Hy-MT2 翻译，端口 `8002`
- 首页：<http://127.0.0.1:8765>
- 显卡：NVIDIA GeForce RTX 3090 24 GB，CUDA 正常；服务在 GPU 上运行
- 音频输出设备由浏览器选择，不影响系统其他程序

## 使用

1. 在本机用 **Chrome / Chromium** 打开 <http://127.0.0.1:8765>。
   Firefox 116+ 通常也能用；如果页面提示不支持 16 kHz 采集，请改用 Chrome / Chromium。
2. 点击右上角「刷新设备」，在浏览器提示时允许麦克风并查看设备名称。
   - 第一次授权前只能看到「系统默认」和编号，授权后才会显示真实设备名。
3. 在「麦克风」中选择耳机麦克风，在「耳机输出」中明确选择你的耳机。
   - 当前系统默认输出是 **xiaodu-A26-52E7** 蓝牙音箱，不是耳机。
   - 这台机器上同时存在 USB Audio、GA102 HDMI、xiaodu 三个输出，请按耳机实际连接选择。
   - 点「试听」可以立即验证目标语言音色和所选输出。
4. 选择源语言、目标语言和合成音色。默认「自动识别」即可。
5. 点「开始同传」。说话时停顿约 0.55 秒，系统就会把这一段识别、翻译并合成语音。
6. 点「停止同传」会先处理完排在队列里的语音。舞台下方的「停止播放」只停止播放，
   不影响字幕和历史。

小提示：

- 说话尽量自然，句间停顿一下即可。每段最长约 5.5 秒，超过会强制切段。
- 默认是「合成语音」开启；关闭后只显示原文和译文，不生成语音。
- 页面每次开始新会话时会清空上一条会话的字幕；浏览器本地只保存设备和语言选择。
- 同一时间只允许一个同传会话，避免两个标签页同时占用 GPU 和耳机。

## 语言和方言

| 环节 | 覆盖 |
|---|---|
| ASR | 界面开放 23 个常用源语言 + 自动识别；模型本身支持 30 种语言 |
| 中文方言识别 | 22 种，包括粤语（香港口音）、粤语（广东口音）、四川话、吴语（含上海话）、闽南话、东北话、河南话、陕西话、天津话、山东话、云南话、浙江话、福建话、湖北话、湖南话、江西话、安徽话、河北话、山西话、甘肃话、贵州话、宁夏话 |
| 翻译 | Hy-MT2 1.8B 支持 33 个语种互译及 5 种民汉/方言变体；界面按 ASR 可用语言做了交集 |
| TTS | 中文、英文、日文、韩文、法文、德文、西班牙文、意大利文、葡萄牙文、俄文 |

语音输出的中文音色中有北京口音（Dylan）和四川口音（Eric）可选，但**不是完整方言
语音合成**：目前只支持上面 10 种标准语言，方言主要覆盖在“识别”一侧。粤语等方言
可以作为输入，输出为普通话或其他目标语言。

一个注意点：

- 源语言选「中文（普通话 / 方言）」时模型会被强制为 `Chinese`。对于粤语，模型往
  往仍会输出粤语字词。如果想把粤语转成普通话，源语言请选择「粤语」或「自动识别」。
  如果只是把粤语翻译成英文、日文等，自动识别或直接选「粤语」都可以。
- 如果选择「自动识别」且识别到上面列表之外的语言（例如瑞典语），界面会提示当前
  翻译语言表未包含该语言，不会假装翻译成功。

## 延迟与质量

本机实测（RTX 3090，一段约 3～4 秒的语音）：

- ASR：约 0.1～0.4 秒
- Hy-MT2 翻译：约 0.1～0.4 秒
- Qwen3-TTS 合成：约 1.4～2.8 秒
- 从说完到第一段译文语音开始播放：通常约 2～4 秒（包含 VAD 的 0.55 秒停顿等待）

这是“短句级”准实时同传，不是逐字流式语音翻译：当前版本等一段话说完后才翻译并
开始播报，字幕也是成段出现。优点是翻译和语音稳定，代价是会有句间延迟。

## 工程结构

```
simul-interpreter/
├── app/
│   ├── main.py            FastAPI 网关、WebSocket、静态页面
│   ├── session.py         单个音频会话：VAD → ASR → MT → TTS
│   ├── engine.py          Qwen3-ASR / Qwen3-TTS 封装
│   ├── mt_server.py       Hy-MT2 独立翻译服务
│   ├── vad.py             Silero 流式 VAD 分段
│   ├── languages.py       语言、音色、方言数据
│   └── static/            本地网页（原生 HTML/CSS/JS，无外部 CDN）
├── models/                下载的本地模型权重
├── scripts/
│   ├── download_models.py 从 ModelScope 下载模型
│   ├── install_envs.sh    重建两个虚拟环境
│   ├── install_services.sh 安装并启动 systemd 用户服务
│   ├── stop_services.sh   停止并禁用服务
│   └── ws_client.py       不经过浏览器的音频文件测试客户端
├── systemd/               两个 systemd 用户服务模板
└── README.md
```

为什么有两个服务：Qwen3-ASR / Qwen3-TTS 需要 `transformers==4.57.x`，Hy-MT2
需要 `transformers>=5.6`。把它们拆成两个进程可以各自使用合适的版本，也能让
翻译模型和语音模型同时常驻显存。

## 服务管理

```bash
cd ~/Audio/simul-interpreter

# 状态
systemctl --user status simul-interpreter.service simul-interpreter-mt.service

# 日志
journalctl --user -u simul-interpreter.service -u simul-interpreter-mt.service -f

# 健康检查
curl http://127.0.0.1:8765/api/health
curl http://127.0.0.1:8002/health

# 停止
./scripts/stop_services.sh

# 重新安装/重启
./scripts/install_services.sh
```

服务是用户级的，登录后自动启动。如果要在未登录时也运行，可自行开启
`loginctl enable-linger`。服务里设置了 `HF_HUB_OFFLINE=1`，运行期不会尝试联网。

## 重建环境 / 重新下载模型

当前环境已经可用，以下命令仅供需要时复现：

```bash
cd ~/Audio/simul-interpreter
./scripts/install_envs.sh
python3 scripts/download_models.py all
```

`install_envs.sh` 会复用系统 Python 中已有的 CUDA PyTorch 和音频依赖（两个 venv
都带 `--system-site-packages`）。GPU 需要驱动和 CUDA 正常。

模型约占用 8 GB 磁盘：

- `Qwen/Qwen3-ASR-0.6B`：约 1.8 GB
- `Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice`：约 2.4 GB（含内部的 speech tokenizer）
- `Tencent-Hunyuan/Hy-MT2-1.8B`：约 3.9 GB

可选替换：通过环境变量 `SIMUL_ASR_MODEL` / `SIMUL_TTS_MODEL` 指向 1.7B 的本地
权重目录可以换用更大的模型，但需要自己下载，且延迟/显存占用会增加。当前
`SIMUL_ASR_MODEL` 默认指向 `models/Qwen3-ASR-0.6B`。

## 不使用浏览器的测试

```bash
cd ~/Audio/simul-interpreter
.venv/bin/python scripts/ws_client.py ../samples/zh_test.mp3 \
  --source auto --target en --speaker Ryan
```

它会连接运行中的 WebSocket 服务，打印原文和译文，并把合成语音保存到
`tests_output/`。输出设备仍然是浏览器负责的部分；这个客户端只验证
VAD → ASR → MT → TTS 链路。

## 模型来源

- [Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR)（Apache-2.0）
- [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS)（Apache-2.0）
- [Tencent Hunyuan Hy-MT2](https://github.com/Tencent-Hunyuan/Hy-MT2)（模型卡标注 Apache-2.0）
- [Silero VAD](https://github.com/snakers4/silero-vad)

Qwen3-ASR 的 22 种中文方言、Hy-MT2 的 33 个语种及 5 种民汉/方言变体，均来自
对应模型卡的覆盖说明；实际准确率会随口音、噪声和领域术语变化。

## 已知限制

- 单会话、单人说话；不支持说话人分离和多人重叠语音。
- 句子级同传，没有逐字流式字幕，也没有边识别边增量翻译。
- 目标语言只有 10 种，因为受本机 TTS 模型能力限制。
- 方言识别不等于方言翻译和方言语音合成；非粤语方言通常先转成普通话文本再翻译。
- TTS 的 9 个音色母语分别是中文、英语、日语和韩语；法语、德语、西班牙语、意大利语、
  葡萄牙语和俄语使用可跨语言音色，可能带口音。
- 浏览器必须支持 16 kHz `AudioContext` 和 `AudioWorklet`。不支持独立输出设备
  选择（`HTMLMediaElement.setSinkId`）的浏览器只能使用系统默认输出。
- 这不是面向公网的多人服务；默认只绑定本机回环地址。

#!/usr/bin/env python3
"""Generate the figures used by the local simultaneous interpretation article."""

from __future__ import annotations

import json
import math
from pathlib import Path

import matplotlib
import numpy as np
from PIL import Image, ImageDraw, ImageFont

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "docs" / "benchmarks"
OUT = Path(__file__).resolve().parent / "images"
OUT.mkdir(parents=True, exist_ok=True)

FONT = "Noto Sans CJK JP"
BG = "#FFFFFF"
INK = "#0F172A"
MUTED = "#64748B"
GRID = "#E2E8F0"
BASELINE = "#94A3B8"
OPTIMIZED = "#0F766E"
ORANGE = "#F97316"
TEAL = "#14B8A6"
PURPLE = "#8B5CF6"

plt.rcParams.update(
    {
        "font.family": FONT,
        "font.size": 11,
        "axes.unicode_minus": False,
        "figure.facecolor": BG,
        "axes.facecolor": BG,
        "axes.edgecolor": "#CBD5E1",
        "axes.labelcolor": "#334155",
        "text.color": INK,
        "xtick.color": "#475569",
        "ytick.color": "#475569",
        "axes.grid": True,
        "grid.color": GRID,
        "grid.linewidth": 0.8,
        "axes.axisbelow": True,
        "savefig.dpi": 200,
        "savefig.facecolor": BG,
    }
)


def read_rounds(name: str) -> dict[str, list[dict]]:
    data = json.loads((BENCH / name).read_text())
    return {case: value["rounds"] for case, value in data.items()}


def all_values(groups: dict[str, list[dict]], key: str) -> list[float]:
    return [
        float(row[key])
        for rows in groups.values()
        for row in rows
        if row.get(key) is not None
    ]


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)]


def style_axis(ax: plt.Axes) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#CBD5E1")
    ax.spines["bottom"].set_color("#CBD5E1")
    ax.tick_params(length=0)


def finish_figure(
    fig: plt.Figure,
    title: str,
    subtitle: str,
    *,
    axes_rect: tuple[float, float, float, float] = (0, 0, 1, 0.85),
    title_size: float = 15,
) -> None:
    fig.tight_layout(rect=axes_rect)
    fig.text(
        0.008,
        0.985,
        title,
        ha="left",
        va="top",
        fontsize=title_size,
        fontweight="bold",
        color=INK,
    )
    fig.text(
        0.008,
        0.925,
        subtitle,
        ha="left",
        va="top",
        fontsize=9.5,
        color=MUTED,
    )


def figure_summary(base: dict, fast: dict) -> None:
    base_values = all_values(base, "first_audio_e2e_ms")
    fast_values = all_values(fast, "first_audio_e2e_ms")
    stats = {
        "base": (pct(base_values, 50), pct(base_values, 90)),
        "fast": (pct(fast_values, 50), pct(fast_values, 90)),
    }
    x = np.arange(2)
    width = 0.32
    fig, ax = plt.subplots(figsize=(10, 5.2))
    bars_base = ax.bar(
        x - width / 2,
        stats["base"],
        width,
        label="改造前：Python TTS 整段合成",
        color=BASELINE,
        edgecolor="none",
    )
    bars_fast = ax.bar(
        x + width / 2,
        stats["fast"],
        width,
        label="改造后：audio.cpp 流式 TTS",
        color=OPTIMIZED,
        edgecolor="none",
    )
    for bars in (bars_base, bars_fast):
        for bar in bars:
            height = bar.get_height()
            ax.annotate(
                f"{height:,.0f} ms",
                (bar.get_x() + bar.get_width() / 2, height),
                xytext=(0, 9),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=10,
                fontweight="bold",
                color=INK,
            )
    ax.set_xticks(x, ["P50", "P90"])
    ax.set_ylabel("从最后语音采样到首块译文音频（毫秒）")
    ax.set_ylim(0, 3900)
    ax.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, -0.12),
        ncol=2,
        frameon=False,
        fontsize=9.5,
    )
    style_axis(ax)
    finish_figure(
        fig,
        "首块译文音频延迟：P50 降低约 68%，P90 降低约 72%",
        "5 个用例、每个用例 3 次测量；包含 0.55 秒 VAD 静音确认等待",
        axes_rect=(0, 0.17, 1, 0.85),
    )
    fig.savefig(OUT / "fig2-latency-summary.png", bbox_inches="tight")
    plt.close(fig)


def figure_by_case(base: dict, fast: dict) -> None:
    labels = {
        "zh_human_to_en": "中文（真人）→ 英文",
        "zh_tts_to_en": "中文（合成）→ 英文",
        "en_tts_to_zh": "英文 → 中文",
        "fr_tts_to_zh": "法文 → 中文",
        "ja_tts_to_en": "日文 → 英文",
    }
    case_order = list(labels)
    y = np.arange(len(case_order))
    height = 0.33
    base_medians = [
        float(np.median([r["first_audio_e2e_ms"] for r in base[case]]))
        for case in case_order
    ]
    fast_medians = [
        float(np.median([r["first_audio_e2e_ms"] for r in fast[case]]))
        for case in case_order
    ]
    fig, ax = plt.subplots(figsize=(11, 5.8))
    ax.barh(
        y + height / 2,
        base_medians,
        height,
        label="改造前",
        color=BASELINE,
        edgecolor="none",
    )
    ax.barh(
        y - height / 2,
        fast_medians,
        height,
        label="改造后",
        color=OPTIMIZED,
        edgecolor="none",
    )
    for idx, (before, after) in enumerate(zip(base_medians, fast_medians)):
        ax.text(
            before + 45,
            y[idx] + height / 2,
            f"{before:,.0f}",
            va="center",
            fontsize=9,
            color="#475569",
        )
        ax.text(
            after + 45,
            y[idx] - height / 2,
            f"{after:,.0f}",
            va="center",
            fontsize=9,
            color=OPTIMIZED,
            fontweight="bold",
        )
        reduction = (1 - after / before) * 100
        ax.text(
            3800,
            y[idx],
            f"−{reduction:.0f}%",
            va="center",
            ha="right",
            fontsize=10,
            color=OPTIMIZED,
            fontweight="bold",
        )
    ax.set_yticks(y, [labels[case] for case in case_order])
    ax.set_xlim(0, 3900)
    ax.set_xlabel("中位首音延迟（毫秒）")
    ax.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, -0.20),
        ncol=2,
        frameon=False,
        fontsize=9.5,
    )
    style_axis(ax)
    ax.grid(axis="y", visible=False)
    finish_figure(
        fig,
        "每个用例都有明显下降",
        "端到端首音时间；不同语言/音色/语速的用例结果",
        axes_rect=(0, 0.20, 1, 0.85),
    )
    fig.savefig(OUT / "fig3-latency-by-case.png", bbox_inches="tight")
    plt.close(fig)


def figure_trace() -> None:
    trace = json.loads((BENCH / "trace-zh-human.json").read_text())
    before = trace["derived_critical_path"]["baseline"]
    after = trace["derived_critical_path"]["audiocpp_stream"]
    rows = [
        ("改造前\nPython 整段 TTS", before),
        ("改造后\naudio.cpp 流式", after),
    ]
    components = [
        ("VAD 等待与开销", "vad_wait_and_overhead_ms", "#64748B"),
        ("ASR", "asr_ms", "#0EA5E9"),
        ("MT", "mt_ms", PURPLE),
        ("TTS 到首块", "tts_to_first_audio_ms", ORANGE),
    ]
    fig, ax = plt.subplots(figsize=(11.5, 4.8))
    y = np.arange(len(rows))
    left = np.zeros(len(rows))
    for label, key, color in components:
        values = np.array([row[1][key] / 1000 for row in rows])
        bars = ax.barh(
            y,
            values,
            height=0.46,
            left=left,
            color=color,
            edgecolor="white",
            linewidth=1.2,
            label=label,
        )
        for bar, value in zip(bars, values):
            if value >= 0.14:
                ax.text(
                    bar.get_x() + bar.get_width() / 2,
                    bar.get_y() + bar.get_height() / 2,
                    f"{value:.2f}",
                    ha="center",
                    va="center",
                    color="white",
                    fontsize=9,
                    fontweight="bold",
                )
        left += values
    for idx, (label, row) in enumerate(rows):
        total = sum(row[key] for _, key, _ in components) / 1000
        ax.text(
            total + 0.05,
            idx,
            f"{total:.2f} s",
            va="center",
            fontsize=11,
            fontweight="bold",
            color=INK,
        )
    ax.annotate(
        "仅 0.028 s",
        xy=(sum(after[key] for _, key, _ in components[:-1]) / 1000, 1),
        xytext=(1.45, 0.33),
        arrowprops=dict(arrowstyle="->", color=ORANGE, lw=1.4),
        fontsize=9.5,
        color=ORANGE,
        fontweight="bold",
    )
    ax.set_yticks(y, [row[0] for row in rows])
    ax.set_xlim(0, 3.65)
    # The x-axis is seconds; the legend occupies the space below the ticks.
    ax.set_xlabel("")
    ax.legend(
        ncol=4,
        loc="lower center",
        bbox_to_anchor=(0.5, -0.43),
        frameon=False,
        fontsize=9,
        handlelength=1.2,
        columnspacing=1.1,
    )
    style_axis(ax)
    ax.grid(axis="y", visible=False)
    finish_figure(
        fig,
        "同一用例的一次实际请求：关键路径",
        "zh_human_to_en；改造后 TTS 流在 1.72 s 结束，但首块音频在 0.96 s 已开始回传",
        axes_rect=(0, 0.22, 1, 0.84),
    )
    fig.savefig(OUT / "fig4-trace.png", bbox_inches="tight")
    plt.close(fig)


def figure_memory() -> None:
    data = json.loads((BENCH / "memory.json").read_text())
    current = data["production"]
    spike = data["audiocpp_asr_tts_spike"]
    rows = [
        (
            "当前",
            [
                ("audio.cpp TTS", current["audio.cpp_qwen3_tts_streaming"], TEAL),
                (
                    "Python 网关\nASR + TTS 回退",
                    current["python_gateway_asr_plus_python_tts_fallback"],
                    "#F59E0B",
                ),
                ("Python\nHy-MT2", current["python_hy_mt2"], PURPLE),
            ],
            current["total"],
        ),
        (
            "合并实验\n（移除 Python 网关模型）",
            [
                (
                    "audio.cpp\nASR + TTS",
                    spike["after_both_models_ran"],
                    "#0F766E",
                ),
                (
                    "Python\nHy-MT2",
                    spike["python_hy_mt2_unchanged"],
                    PURPLE,
                ),
            ],
            spike["consolidated_total_if_python_gateway_removed"],
        ),
    ]
    fig, ax = plt.subplots(figsize=(11, 4.8))
    y = np.arange(len(rows))
    for idx, (label, segments, total) in enumerate(rows):
        left = 0
        for name, value, color in segments:
            ax.barh(
                idx,
                value,
                height=0.48,
                left=left,
                color=color,
                edgecolor="white",
                linewidth=1.2,
            )
            ax.text(
                left + value / 2,
                idx,
                f"{name}\n{value:,}",
                ha="center",
                va="center",
                color="white",
                fontsize=8.5,
                fontweight="bold",
                linespacing=1.2,
            )
            left += value
        ax.text(
            total + 100,
            idx,
            f"{total:,} MiB",
            va="center",
            fontsize=10.5,
            fontweight="bold",
            color=INK,
        )
    ax.set_yticks(y, [row[0] for row in rows])
    ax.set_xlim(0, 12200)
    ax.set_xlabel("GPU 显存（MiB，按进程）")
    ax.grid(axis="y", visible=False)
    style_axis(ax)
    finish_figure(
        fig,
        "合并 ASR+TTS 后约省 1.7 GiB，但前提是移除 Python 回退模型",
        "真实测量；上方为临时双模型实验，不是当前上线路径",
        axes_rect=(0, 0, 1, 0.84),
        title_size=14.5,
    )
    fig.savefig(OUT / "fig5-memory.png", bbox_inches="tight")
    plt.close(fig)


def rounded_box(
    ax: plt.Axes,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    face: str,
    edge: str,
    dashed: bool = False,
    radius: float = 1.2,
) -> None:
    patch = FancyBboxPatch(
        (x, y),
        w,
        h,
        boxstyle=f"round,pad=0.25,rounding_size={radius}",
        linewidth=1.2,
        edgecolor=edge,
        facecolor=face,
        linestyle="--" if dashed else "-",
        zorder=1,
    )
    ax.add_patch(patch)


def arrow(
    ax: plt.Axes,
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    color: str = "#475569",
    style: str = "-|>",
    dashed: bool = False,
    curve: float = 0.0,
) -> None:
    patch = FancyArrowPatch(
        start,
        end,
        arrowstyle=style,
        mutation_scale=11,
        linewidth=1.3,
        color=color,
        linestyle="--" if dashed else "-",
        connectionstyle=f"arc3,rad={curve}",
        shrinkA=2,
        shrinkB=2,
        zorder=2,
    )
    ax.add_patch(patch)


def figure_architecture() -> None:
    fig, ax = plt.subplots(figsize=(15, 9))
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 60)
    ax.axis("off")
    fig.suptitle(
        "本地同声传译：流式 TTS 架构",
        x=0.06,
        y=0.965,
        ha="left",
        fontsize=18,
        fontweight="bold",
        color=INK,
    )
    ax.text(
        6,
        57,
        "浏览器只与本地网关通信；所有模型推理都在同一台主机的 GPU 上完成",
        fontsize=10,
        color=MUTED,
    )
    # Browser panel
    rounded_box(ax, 2, 7, 22, 43, face="#EFF6FF", edge="#60A5FA", radius=1.5)
    ax.text(3.5, 48.4, "浏览器", fontsize=12, fontweight="bold", color="#1D4ED8")
    rounded_box(ax, 4.0, 36.0, 17.0, 7.6, face="#FFFFFF", edge="#BFDBFE")
    ax.text(
        12.5,
        39.8,
        "麦克风\n16 kHz PCM",
        ha="center",
        va="center",
        fontsize=9.5,
        color=INK,
        linespacing=1.25,
    )
    rounded_box(ax, 4.0, 23.0, 17.0, 8.0, face="#FFFFFF", edge="#BFDBFE")
    ax.text(
        12.5,
        27.0,
        "Web Audio\nMediaStreamDestination",
        ha="center",
        va="center",
        fontsize=9,
        color=INK,
        linespacing=1.25,
    )
    rounded_box(ax, 4.0, 10.0, 17.0, 8.0, face="#FFFFFF", edge="#BFDBFE")
    ax.text(
        12.5,
        14.0,
        "所选耳机\nsetSinkId",
        ha="center",
        va="center",
        fontsize=9.5,
        color=INK,
        linespacing=1.25,
    )
    arrow(ax, (12.5, 22.8), (12.5, 18.4))
    # Host boundary
    rounded_box(ax, 27, 4.5, 70, 49, face="#F8FAFC", edge="#CBD5E1", radius=1.5)
    ax.text(
        29,
        50.7,
        "本地主机 · 所有服务仅监听 127.0.0.1",
        fontsize=11.5,
        fontweight="bold",
        color="#334155",
    )
    # Gateway
    rounded_box(ax, 30, 10, 34, 38, face="#FFF7ED", edge="#FDBA74", radius=1.2)
    ax.text(31.5, 45.7, "FastAPI 网关 / 会话编排", fontsize=11, fontweight="bold", color="#C2410C")
    rounded_box(ax, 32, 38.4, 30, 5.5, face="#FFFFFF", edge="#FED7AA")
    ax.text(47, 41.1, "WebSocket · 接收 16 kHz PCM", ha="center", va="center", fontsize=9.3)
    rounded_box(ax, 32, 31.0, 30, 6.2, face="#FFFFFF", edge="#FED7AA")
    ax.text(
        47,
        34.1,
        "Silero VAD · 0.55 s 静音确认",
        ha="center",
        va="center",
        fontsize=9.3,
    )
    rounded_box(ax, 32, 23.1, 30, 6.3, face="#FFFFFF", edge="#BFDBFE")
    ax.text(
        47,
        26.2,
        "Qwen3-ASR 0.6B\nPython · GPU",
        ha="center",
        va="center",
        fontsize=9.4,
        linespacing=1.2,
    )
    rounded_box(ax, 32, 13.6, 30, 7.4, face="#FFFFFF", edge="#FDBA74", dashed=True)
    ax.text(
        47,
        17.3,
        "Python Qwen3-TTS · 回退",
        ha="center",
        va="center",
        fontsize=9.4,
        color="#9A3412",
    )
    arrow(ax, (47, 38.2), (47, 37.5))
    arrow(ax, (47, 30.8), (47, 29.7))
    arrow(ax, (47, 22.9), (47, 21.3))
    # Services
    rounded_box(ax, 68, 34.5, 27, 12, face="#F5F3FF", edge="#C4B5FD", radius=1.2)
    ax.text(
        81.5,
        41.7,
        "Hy-MT2-1.8B\nPython · GPU · HTTP :8002",
        ha="center",
        va="center",
        fontsize=10,
        linespacing=1.3,
    )
    rounded_box(ax, 68, 17.0, 27, 14, face="#F0FDFA", edge="#5EEAD4", radius=1.2)
    ax.text(
        81.5,
        25.2,
        "audio.cpp\nQwen3-TTS 0.6B\nC++ · GPU · SSE :8093",
        ha="center",
        va="center",
        fontsize=10,
        linespacing=1.3,
    )
    arrow(ax, (64.2, 41), (67.6, 41))
    ax.text(65.9, 42.3, "HTTP", ha="center", va="bottom", fontsize=8.5, color=MUTED)
    arrow(ax, (64.2, 24.3), (67.6, 24.3), style="<|-|>")
    ax.text(65.9, 25.6, "SSE / PCM", ha="center", va="bottom", fontsize=8.5, color=MUTED)
    # Browser <-> gateway
    arrow(ax, (24.2, 39.4), (29.4, 41.0))
    ax.text(26.6, 42.5, "WS · PCM", ha="center", va="bottom", fontsize=8.5, color="#334155")
    arrow(ax, (29.4, 26.4), (21.1, 27.0))
    ax.text(25.0, 22.3, "WS · 字幕 + PCM", ha="center", va="bottom", fontsize=8.5, color="#334155")
    # Footer notes
    ax.text(
        30,
        7.3,
        "audio.cpp 不可用时按会话自动回退到 Python TTS；启动时预热 ASR / MT / 流式 TTS",
        fontsize=9.2,
        color=MUTED,
    )
    ax.text(
        30,
        1.4,
        "显存驻留：网关（ASR + Python TTS 回退）+ Hy-MT2 + audio.cpp TTS；当前约 10.5 GiB",
        fontsize=9.2,
        color=MUTED,
    )
    fig.subplots_adjust(left=0.01, right=0.99, top=0.95, bottom=0.02)
    fig.savefig(OUT / "fig1-architecture.png", bbox_inches="tight")
    plt.close(fig)


def cover_image() -> None:
    width, height = 1600, 900
    background = np.zeros((height, width, 3), dtype=np.uint8)
    top = np.array([7, 12, 22], dtype=np.float32)
    bottom = np.array([15, 29, 46], dtype=np.float32)
    for y in range(height):
        t = y / (height - 1)
        background[y, :, :] = top * (1 - t) + bottom * t
    image = Image.fromarray(background)
    draw = ImageDraw.Draw(image, "RGBA")

    # Soft glow.
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    glow_draw.ellipse((930, 420, 1630, 1120), fill=(249, 115, 22, 34))
    glow_draw.ellipse((700, 660, 1350, 1320), fill=(20, 184, 166, 26))
    image = Image.alpha_composite(image.convert("RGBA"), glow).convert("RGB")
    draw = ImageDraw.Draw(image, "RGBA")

    bold = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
    regular = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
    title_font = ImageFont.truetype(bold, 128)
    subtitle_font = ImageFont.truetype(bold, 72)
    body_font = ImageFont.truetype(regular, 38)
    small_font = ImageFont.truetype(regular, 28)
    label_font = ImageFont.truetype(bold, 26)

    # Small top label.
    draw.text((88, 76), "LOCAL   SIMULTANEOUS   INTERPRETATION", font=small_font, fill=(148, 163, 184, 255))
    draw.text((88, 120), "2026.12 / 技术笔记", font=small_font, fill=(100, 116, 139, 255))
    draw.line((88, 174, 1480, 174), fill=(71, 85, 105, 150), width=2)

    draw.text((86, 224), "从 2.6s 到 0.8s", font=title_font, fill=(248, 250, 252, 255))
    draw.text((90, 385), "一次本地同声传译的延迟工程实践", font=subtitle_font, fill=(226, 232, 240, 255))
    draw.text(
        (90, 500),
        "Qwen3-ASR  ·  Hy-MT2  ·  audio.cpp Qwen3-TTS",
        font=body_font,
        fill=(251, 146, 60, 255),
    )
    draw.text(
        (90, 585),
        "把语音识别、翻译和流式语音合成放进一台 24GB 的本地显卡",
        font=small_font,
        fill=(148, 163, 184, 255),
    )

    # Waveform bars at the bottom right.
    rng = np.random.default_rng(7)
    x_start, x_end = 900, 1515
    count = 86
    bar_width = 3.5
    max_height = 190
    for i in range(count):
        t = i / (count - 1)
        envelope = math.sin(math.pi * t) ** 0.65
        amplitude = envelope * (0.28 + 0.72 * abs(math.sin(i * 0.31 + 0.7)))
        amplitude *= 0.55 + 0.45 * rng.random()
        y_center = 742
        half = max(3, int(amplitude * max_height))
        x = x_start + int(t * (x_end - x_start))
        color = (
            int(249 + (45 - 249) * t),
            int(115 + (212 - 115) * t),
            int(22 + (180 - 22) * t),
            190,
        )
        draw.rounded_rectangle(
            (x - bar_width / 2, y_center - half, x + bar_width / 2, y_center + half),
            radius=2,
            fill=color,
        )
    draw.text((90, 760), "首块译文音频 p50", font=small_font, fill=(148, 163, 184, 255))
    draw.text((90, 806), "829.8 ms", font=label_font, fill=(45, 212, 191, 255))
    draw.text((300, 806), "（含 0.55 s VAD 等待）", font=small_font, fill=(100, 116, 139, 255))
    image.save(OUT / "cover.png")


def crop_ui_screenshot() -> None:
    source = Path("/tmp/simul_stream_active.png")
    if not source.exists():
        return
    image = Image.open(source).convert("RGB")
    # Keep the transcript stage and the top-left identity, drop the fake device panel.
    image.crop((0, 0, 1148, image.height)).save(OUT / "fig6-ui.png")


def main() -> None:
    baseline = read_rounds("baseline-python.json")
    fast = read_rounds("audiocpp-stream.json")
    figure_summary(baseline, fast)
    figure_by_case(baseline, fast)
    figure_trace()
    figure_memory()
    figure_architecture()
    cover_image()
    crop_ui_screenshot()
    print("figures written to", OUT)


if __name__ == "__main__":
    main()

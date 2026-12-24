"""Prometheus metrics for the local interpreter gateway."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

SESSION_STATUS = Counter(
    "simul_session_status_total",
    "WebSocket session status counts",
    ["status"],
)
SESSIONS_ACTIVE = Gauge(
    "simul_sessions_active",
    "Currently active interpreter sessions",
)
SESSION_TTS_MODE = Counter(
    "simul_session_tts_mode_total",
    "Sessions by selected TTS mode",
    ["tts_mode", "tts_enabled"],
)
STAGE_SECONDS = Histogram(
    "simul_stage_seconds",
    "Per-stage processing latency",
    ["stage", "tts_mode"],
    buckets=(0.02, 0.05, 0.1, 0.2, 0.4, 0.8, 1.6, 3.2, 6.4, 12.8),
)
FIRST_AUDIO_PROCESSING_SECONDS = Histogram(
    "simul_first_audio_processing_seconds",
    "From segment processing start to the first audio event (excludes VAD wait)",
    ["tts_mode"],
    buckets=(0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 5.0, 10.0),
)
ERRORS_TOTAL = Counter(
    "simul_errors_total",
    "Pipeline errors by stage",
    ["stage"],
)
ASR_EMPTY_TOTAL = Counter(
    "simul_asr_empty_total",
    "Segments that produced an empty ASR result",
)
AUDIO_CHUNKS_TOTAL = Counter(
    "simul_audio_chunks_total",
    "Streamed PCM chunks forwarded to the browser",
)
GPU_MEMORY_USED_MIB = Gauge(
    "simul_gpu_memory_used_mib",
    "GPU 0 memory in use (MiB), from nvidia-smi",
)
GPU_MEMORY_TOTAL_MIB = Gauge(
    "simul_gpu_memory_total_mib",
    "GPU 0 total memory (MiB), from nvidia-smi",
)
GPU_UTILIZATION_PERCENT = Gauge(
    "simul_gpu_utilization_percent",
    "GPU 0 utilization percent, from nvidia-smi",
)

QUEUE_DEPTH = Gauge(
    "simul_queue_depth",
    "Users waiting in the turn queue",
)
QUEUE_WAIT_SECONDS = Histogram(
    "simul_queue_wait_seconds",
    "Time spent waiting in the turn queue",
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 900),
)

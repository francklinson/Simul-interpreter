"""Prometheus gauges for the multi-GPU portal (separate process from app.main)."""

from __future__ import annotations

from prometheus_client import Gauge

GPU_POOL_ALLOWED = Gauge(
    "simul_multi_gpu_allowed_gpus",
    "Number of GPUs currently in the portal allow-list",
)
GPU_WAITING = Gauge(
    "simul_multi_gpu_waiting",
    "Sessions currently waiting for a free GPU/bundle",
)
BUNDLE_STATE = Gauge(
    "simul_multi_gpu_bundle_state",
    "1 when the bundle is in the given state, 0 otherwise",
    ["bundle", "state"],
)
BUNDLE_GPU = Gauge(
    "simul_multi_gpu_bundle_gpu",
    "GPU index assigned to the bundle, or -1 when unloaded",
    ["bundle"],
)
BUNDLE_IDLE_SECONDS = Gauge(
    "simul_multi_gpu_bundle_idle_seconds",
    "Seconds since the bundle became idle (0 when active/loading)",
    ["bundle"],
)
MODE_QUEUE_WAITERS = Gauge(
    "simul_multi_gpu_queue_waiters",
    "Waiting sessions per bundle queue",
    ["bundle"],
)

_STATES = ("stopped", "loading", "ready", "stopping", "failed")


def update_from_snapshot(
    snapshot: dict[str, object],
    queue_waiters: dict[str, int],
) -> None:
    """Refresh gauges from a scheduler snapshot and queue lengths."""
    allowed = snapshot.get("allowed_gpus") or []
    GPU_POOL_ALLOWED.set(len(allowed) if isinstance(allowed, list) else 0)
    waiting = snapshot.get("waiting") or 0
    GPU_WAITING.set(float(waiting) if isinstance(waiting, (int, float)) else 0.0)
    bundles = snapshot.get("bundles") or {}
    if isinstance(bundles, dict):
        for name, raw in bundles.items():
            if not isinstance(raw, dict):
                continue
            current = str(raw.get("state") or "stopped")
            for state in _STATES:
                BUNDLE_STATE.labels(bundle=name, state=state).set(
                    1.0 if current == state else 0.0
                )
            gpu = raw.get("gpu")
            BUNDLE_GPU.labels(bundle=name).set(float(gpu) if isinstance(gpu, int) else -1.0)
            idle = raw.get("idle_seconds")
            BUNDLE_IDLE_SECONDS.labels(bundle=name).set(
                float(idle) if isinstance(idle, (int, float)) else 0.0
            )
    for name, count in queue_waiters.items():
        MODE_QUEUE_WAITERS.labels(bundle=name).set(float(count))

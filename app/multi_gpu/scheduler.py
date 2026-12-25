"""Elastic GPU-pool scheduler for self-contained mode bundles.

The scheduler is deliberately independent of FastAPI and of the process
runtime.  It owns state, leases, pressure eviction, dynamic GPU allow-lists and
idle TTLs; an injected :class:`BundleBackend` actually starts and stops bundles.
This keeps the admission/eviction/TTL rules testable on a single-GPU machine
and with simulated GPU pools.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from .specs import (
    DEFAULT_GPU_RESERVE_MB,
    DEFAULT_GPU_TOTAL_MB,
    DEFAULT_REAPER_INTERVAL_SECONDS,
    BundleSpec,
)

log = logging.getLogger("simul.gpu_scheduler")

BundleState = str  # stopped | loading | ready | stopping | failed
PREWARM_TIMEOUT_SECONDS = 120.0


class BundleError(RuntimeError):
    """Base class for scheduler errors surfaced to the portal."""


class BundleTimeoutError(BundleError):
    """Raised when a session cannot obtain a bundle/GPU before its deadline."""


class BundleStartError(BundleError):
    """Raised when the backend fails to start a bundle."""


class BundleBusyError(BundleError):
    """Raised when a manual unload target still has active/queued users."""


class BundleBackend(Protocol):
    """Process runtime contract used by the scheduler."""

    async def start(self, bundle: BundleSpec, gpu: int) -> None:
        """Start every process of ``bundle`` on ``gpu``; return when ready."""

    async def stop(self, bundle: BundleSpec) -> None:
        """Stop every process of ``bundle`` and release its GPU memory."""


@dataclass
class Lease:
    """A session's claim on a ready bundle; release exactly once (idempotent)."""

    bundle: str
    gpu: int
    token: int
    released: bool = False


@dataclass
class _BundleRuntime:
    state: BundleState = "stopped"
    gpu: int | None = None
    refcount: int = 0
    demand: int = 0
    idle_since: float | None = None
    last_used: float | None = None
    loaded_at: float | None = None
    load_started_at: float | None = None
    failed_at: float | None = None
    error: str | None = None
    last_stop_reason: str | None = None
    task: asyncio.Task[None] | None = None


class BundleScheduler:
    """Own the GPU allow-list, bundle lifecycle, leases and idle reaping.

    Admission rules:

    * one bundle occupies one allowed GPU (no uncontrolled co-location in P1);
    * a ready bundle with an allowed GPU is reused (hot) for new leases;
    * when a new bundle needs a GPU and none is free, the LRU **idle** bundle
      (``refcount == 0`` and no portal queue demand) is evicted first;
    * if every GPU holds an active/queued bundle, the caller waits and is
      woken by a release, demand change or reaper tick, up to its timeout;
    * an active bundle is never evicted, even if its GPU is removed from the
      allow-list: it drains on release (or after its last lease is returned);
    * after the last lease and demand disappear, an idle bundle is unloaded
      once ``ttl_seconds`` elapse, or immediately by pressure eviction.
    """

    def __init__(
        self,
        specs: Mapping[str, BundleSpec],
        backend: BundleBackend,
        *,
        allowed_gpus: Sequence[int] | None = None,
        allowed_provider: Callable[[], Sequence[int]] | None = None,
        gpu_memory_mb: Mapping[int, int] | Callable[[], Mapping[int, int]] | None = None,
        clock: Callable[[], float] = time.monotonic,
        reaper_interval: float = DEFAULT_REAPER_INTERVAL_SECONDS,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        event_history: int = 200,
        reserved_mb: Mapping[int, int] | None = None,
        gpu_reserve_mb: int = DEFAULT_GPU_RESERVE_MB,
    ) -> None:
        self._specs: dict[str, BundleSpec] = dict(specs)
        self._backend = backend
        self._allowed_provider = allowed_provider
        initial_allowed = list(allowed_gpus or [])
        if allowed_provider is not None:
            try:
                initial_allowed = list(allowed_provider())
            except Exception:  # noqa: BLE001
                log.exception("initial GPU allow-list probe failed")
        self._allowed: list[int] = sorted(set(int(g) for g in initial_allowed))
        self._gpu_memory = gpu_memory_mb
        self._reserved: dict[int, int] = {
            int(gpu): max(0, int(mb)) for gpu, mb in (reserved_mb or {}).items()
        }
        self._gpu_reserve_mb = max(0, int(gpu_reserve_mb))
        self._clock = clock
        self._reaper_interval = max(0.1, float(reaper_interval))
        self._on_event = on_event
        self._events: deque[dict[str, Any]] = deque(maxlen=max(10, int(event_history)))
        self._stats: dict[str, int] = {
            "loads": 0,
            "load_failures": 0,
            "stops": 0,
            "evictions": 0,
            "ttl_unloads": 0,
            "gpu_removed": 0,
            "manual_unloads": 0,
            "timeouts": 0,
            "prewarm_requests": 0,
        }
        self._cond = asyncio.Condition()
        self._runtime: dict[str, _BundleRuntime] = {
            name: _BundleRuntime() for name in self._specs
        }
        self._leases: dict[int, str] = {}
        self._next_token = 1
        self._waiting = 0
        self._closing = False
        self._reaper_task: asyncio.Task[None] | None = None
        self._prewarm_tasks: dict[str, asyncio.Task[None]] = {}

    # ------------------------------------------------------------------
    # Read helpers
    # ------------------------------------------------------------------
    @property
    def specs(self) -> Mapping[str, BundleSpec]:
        return self._specs

    @property
    def waiting(self) -> int:
        return self._waiting

    def _gpu_total_mb(self, gpu: int) -> int:
        memory: Mapping[int, int]
        if callable(self._gpu_memory):
            try:
                memory = self._gpu_memory()
            except Exception:  # noqa: BLE001
                log.exception("GPU memory probe failed")
                memory = {}
        else:
            memory = self._gpu_memory or {}
        return int(memory.get(gpu, DEFAULT_GPU_TOTAL_MB))

    def _read_allowed(self) -> list[int]:
        if self._allowed_provider is None:
            return sorted(self._allowed)
        try:
            values = self._allowed_provider()
        except Exception:  # noqa: BLE001
            log.exception("GPU allow-list refresh failed; keeping previous list")
            return sorted(self._allowed)
        return sorted({int(gpu) for gpu in values})

    def _refresh_allowed_locked(self) -> bool:
        if self._allowed_provider is None:
            return False
        refreshed = self._read_allowed()
        if refreshed == self._allowed:
            return False
        removed = sorted(set(self._allowed) - set(refreshed))
        added = sorted(set(refreshed) - set(self._allowed))
        log.info("GPU allow-list changed: %s -> %s", self._allowed, refreshed)
        self._allowed = refreshed
        self._emit_locked(
            "gpu_pool_changed",
            allowed=list(refreshed),
            removed=removed,
            added=added,
        )
        return True

    def _emit_locked(self, event_type: str, **fields: Any) -> None:
        """Record a scheduler event and invoke the optional observer callback."""
        event: dict[str, Any] = {"ts": time.time(), "type": event_type, **fields}
        self._events.append(event)
        callback = self._on_event
        if callback is not None:
            try:
                callback(event)
            except Exception:  # noqa: BLE001
                log.exception("scheduler event callback failed for %s", event_type)

    def _bundle_allocated_locked(self, gpu: int) -> int:
        total = 0
        for name, runtime in self._runtime.items():
            if (
                runtime.gpu == gpu
                and runtime.state in {"loading", "ready", "stopping"}
            ):
                total += self._specs[name].memory_mb
        return total

    def _reserved_for_locked(self, gpu: int) -> int:
        return max(0, int(self._reserved.get(gpu, 0)))

    def _available_for_bundles_locked(self, gpu: int) -> int:
        return max(
            0,
            self._gpu_total_mb(gpu)
            - self._gpu_reserve_mb
            - self._reserved_for_locked(gpu)
            - self._bundle_allocated_locked(gpu),
        )

    def _pick_free_gpu_locked(self, spec: BundleSpec) -> int | None:
        """Pick the allowed GPU with enough capacity (best-fit allows co-location)."""
        candidates = [
            gpu
            for gpu in self._allowed
            if spec.memory_mb <= self._available_for_bundles_locked(gpu)
        ]
        if not candidates:
            return None
        # Best-fit: leave as little slack as possible, tie-break by lower id.
        return min(
            candidates,
            key=lambda gpu: (
                self._available_for_bundles_locked(gpu) - spec.memory_mb,
                gpu,
            ),
        )

    def _pick_victim_locked(self, exclude: str) -> str | None:
        candidates: list[tuple[float, str]] = []
        for name, runtime in self._runtime.items():
            if name == exclude:
                continue
            if runtime.state != "ready":
                continue
            if runtime.refcount > 0 or runtime.demand > 0:
                continue
            idle = runtime.idle_since if runtime.idle_since is not None else self._clock()
            candidates.append((idle, name))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[0], item[1]))
        return candidates[0][1]

    # ------------------------------------------------------------------
    # Load / stop tasks
    # ------------------------------------------------------------------
    def _start_load_locked(self, name: str, gpu: int) -> None:
        runtime = self._runtime[name]
        now = self._clock()
        runtime.state = "loading"
        runtime.gpu = gpu
        runtime.error = None
        runtime.idle_since = None
        runtime.load_started_at = now
        runtime.failed_at = None
        runtime.task = asyncio.create_task(self._run_load(name, gpu))
        self._stats["loads"] += 1
        self._emit_locked("load_started", bundle=name, gpu=gpu)
        self._cond.notify_all()

    async def _run_load(self, name: str, gpu: int) -> None:
        spec = self._specs[name]
        try:
            await self._backend.start(spec, gpu)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("bundle %s failed to start on GPU %s: %s", name, gpu, exc)
            async with self._cond:
                runtime = self._runtime[name]
                if runtime.state == "loading":
                    runtime.state = "failed"
                    runtime.gpu = None
                    runtime.error = str(exc)[:600] or exc.__class__.__name__
                    runtime.failed_at = self._clock()
                    runtime.task = None
                    runtime.idle_since = None
                    self._stats["load_failures"] += 1
                    self._emit_locked(
                        "load_failed", bundle=name, gpu=gpu, error=runtime.error
                    )
                    self._cond.notify_all()
            return
        async with self._cond:
            runtime = self._runtime[name]
            if runtime.state == "loading":
                now = self._clock()
                runtime.state = "ready"
                runtime.loaded_at = now
                runtime.error = None
                runtime.task = None
                if runtime.refcount == 0 and runtime.demand == 0:
                    runtime.idle_since = now
                elapsed = (
                    now - runtime.load_started_at
                    if runtime.load_started_at is not None
                    else None
                )
                self._emit_locked(
                    "bundle_ready",
                    bundle=name,
                    gpu=gpu,
                    load_seconds=round(elapsed, 2) if elapsed is not None else None,
                )
                self._cond.notify_all()
                log.info("bundle %s ready on GPU %s", name, gpu)

    def _start_stop_locked(self, name: str, reason: str) -> None:
        runtime = self._runtime[name]
        if runtime.state in {"stopping", "stopped"}:
            return
        runtime.state = "stopping"
        runtime.last_stop_reason = reason
        runtime.task = asyncio.create_task(self._run_stop(name, reason))
        self._stats["stops"] += 1
        if reason == "pressure":
            self._stats["evictions"] += 1
        elif reason == "ttl":
            self._stats["ttl_unloads"] += 1
        elif reason == "gpu_removed":
            self._stats["gpu_removed"] += 1
        elif reason == "manual":
            self._stats["manual_unloads"] += 1
        self._emit_locked(
            "unload_started", bundle=name, gpu=runtime.gpu, reason=reason
        )
        self._cond.notify_all()

    async def _run_stop(self, name: str, reason: str) -> None:
        spec = self._specs[name]
        error: str | None = None
        try:
            await self._backend.stop(spec)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            error = str(exc)[:600]
            log.exception("bundle %s failed to stop cleanly", name)
        async with self._cond:
            runtime = self._runtime[name]
            stopped_gpu = runtime.gpu
            runtime.state = "stopped"
            runtime.gpu = None
            runtime.refcount = 0
            runtime.idle_since = None
            runtime.loaded_at = None
            runtime.load_started_at = None
            runtime.task = None
            runtime.error = error
            runtime.last_stop_reason = reason
            self._emit_locked(
                "bundle_stopped",
                bundle=name,
                gpu=stopped_gpu,
                reason=reason,
                error=error,
            )
            self._cond.notify_all()
        log.info("bundle %s stopped reason=%s", name, reason)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    async def start(self) -> None:
        """Start the background idle reaper."""
        if self._reaper_task is None:
            self._reaper_task = asyncio.create_task(self._reaper_loop())

    async def _reaper_loop(self) -> None:
        while True:
            await asyncio.sleep(self._reaper_interval)
            try:
                await self.reap_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("idle reaper tick failed")

    async def reap_once(self) -> list[str]:
        """Apply TTL and GPU-removal rules once; return action labels for tests."""
        actions: list[str] = []
        stop_tasks: list[asyncio.Task[None]] = []
        async with self._cond:
            self._refresh_allowed_locked()
            now = self._clock()
            for name, runtime in self._runtime.items():
                if runtime.state != "ready":
                    continue
                allowed = runtime.gpu is not None and runtime.gpu in self._allowed
                if not allowed and runtime.refcount == 0:
                    actions.append(f"{name}:gpu_removed")
                    self._start_stop_locked(name, "gpu_removed")
                    if runtime.task is not None:
                        stop_tasks.append(runtime.task)
                    continue
                if runtime.refcount > 0 or runtime.demand > 0:
                    continue
                if runtime.idle_since is None:
                    runtime.idle_since = now
                spec = self._specs[name]
                if spec.ttl_seconds > 0 and now - runtime.idle_since >= spec.ttl_seconds:
                    actions.append(f"{name}:ttl")
                    self._start_stop_locked(name, "ttl")
                    if runtime.task is not None:
                        stop_tasks.append(runtime.task)
            self._cond.notify_all()
        for task in stop_tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
        return actions

    async def acquire(self, name: str, *, timeout: float) -> Lease:
        """Obtain a lease on a ready bundle, loading/evicting/waiting as needed.

        ``timeout`` bounds the entire operation, including cold start and
        waiting for a busy GPU.  Raises :class:`BundleTimeoutError` on timeout
        and :class:`BundleStartError` when the backend fails to start the
        bundle.
        """
        if name not in self._specs:
            raise KeyError(name)
        deadline = self._clock() + max(0.0, float(timeout))
        retried_failed = False
        while True:
            async with self._cond:
                changed = self._refresh_allowed_locked()
                runtime = self._runtime[name]
                now = self._clock()
                if runtime.state == "ready":
                    if runtime.gpu is not None and runtime.gpu in self._allowed:
                        token = self._next_token
                        self._next_token += 1
                        self._leases[token] = name
                        runtime.refcount += 1
                        runtime.last_used = now
                        runtime.idle_since = None
                        return Lease(bundle=name, gpu=runtime.gpu, token=token)
                    if runtime.refcount == 0:
                        self._start_stop_locked(name, "gpu_removed")
                elif runtime.state == "failed":
                    if retried_failed:
                        raise BundleStartError(
                            f"模式 {name} 启动失败：{runtime.error or '未知错误'}"
                        )
                    retried_failed = True
                    runtime.state = "stopped"
                    runtime.error = None
                    runtime.gpu = None
                    runtime.failed_at = None
                    continue
                elif runtime.state == "stopped":
                    gpu = self._pick_free_gpu_locked(self._specs[name])
                    if gpu is not None:
                        self._start_load_locked(name, gpu)
                    else:
                        victim = self._pick_victim_locked(exclude=name)
                        if victim is not None:
                            self._start_stop_locked(victim, "pressure")
                # loading / stopping / draining ready / no capacity: wait for a
                # state or allow-list change, or until the deadline.
                remaining = deadline - now
                if remaining <= 0:
                    self._stats["timeouts"] += 1
                    self._emit_locked("acquire_timeout", bundle=name)
                    raise BundleTimeoutError(
                        f"等待可用 GPU 超时（{name}）；当前 GPU 池：{self._allowed}"
                    )
                self._waiting += 1
                try:
                    await asyncio.wait_for(self._cond.wait(), timeout=remaining)
                except asyncio.TimeoutError:
                    if self._waiting > 0:
                        self._waiting -= 1
                    self._stats["timeouts"] += 1
                    self._emit_locked("acquire_timeout", bundle=name)
                    raise BundleTimeoutError(
                        f"等待可用 GPU 超时（{name}）；当前 GPU 池：{self._allowed}"
                    ) from None
                except asyncio.CancelledError:
                    if self._waiting > 0:
                        self._waiting -= 1
                    raise
                else:
                    if self._waiting > 0:
                        self._waiting -= 1
                if changed:
                    continue

    async def release(self, lease: Lease) -> None:
        """Release a lease; idempotent.  Starts TTL/GPU-removal drain when idle."""
        if lease.released:
            return
        lease.released = True
        stop_task: asyncio.Task[None] | None = None
        async with self._cond:
            owner = self._leases.pop(lease.token, None)
            if owner != lease.bundle:
                return
            runtime = self._runtime[lease.bundle]
            runtime.refcount = max(0, runtime.refcount - 1)
            now = self._clock()
            runtime.last_used = now
            if runtime.refcount == 0:
                runtime.idle_since = now if runtime.demand == 0 else None
                if runtime.state == "ready" and (
                    runtime.gpu is None or runtime.gpu not in self._allowed
                ):
                    self._start_stop_locked(lease.bundle, "gpu_removed")
                    stop_task = runtime.task
            self._cond.notify_all()
        if stop_task is not None:
            try:
                await stop_task
            except asyncio.CancelledError:
                pass

    async def update_demand(self, name: str, demand: int) -> None:
        """Record queued demand for a bundle so TTL/eviction do not drop it."""
        if name not in self._specs:
            raise KeyError(name)
        stop_task: asyncio.Task[None] | None = None
        async with self._cond:
            self._refresh_allowed_locked()
            runtime = self._runtime[name]
            runtime.demand = max(0, int(demand))
            now = self._clock()
            if runtime.demand > 0:
                runtime.idle_since = None
            elif runtime.refcount == 0:
                runtime.idle_since = now
            if (
                runtime.state == "ready"
                and runtime.refcount == 0
                and (runtime.gpu is None or runtime.gpu not in self._allowed)
            ):
                self._start_stop_locked(name, "gpu_removed")
                stop_task = runtime.task
            self._cond.notify_all()
        if stop_task is not None:
            try:
                await stop_task
            except asyncio.CancelledError:
                pass

    async def prewarm(self, name: str) -> str:
        """Best-effort background load; never waits and never evicts active work.

        Returns ``ready``, ``loading``, ``stopping``, ``busy`` or ``failed``.
        When an idle bundle occupies the only free GPU, a background task
        evicts it and then loads ``name`` (the same path as a real request).
        """
        if name not in self._specs:
            raise KeyError(name)
        async with self._cond:
            self._refresh_allowed_locked()
            runtime = self._runtime[name]
            if runtime.state in {"ready", "loading", "stopping"}:
                return runtime.state
            if runtime.state == "failed":
                return "failed"
            existing = self._prewarm_tasks.get(name)
            if existing is not None and not existing.done():
                return "loading"
            gpu = self._pick_free_gpu_locked(self._specs[name])
            victim = self._pick_victim_locked(exclude=name)
            if gpu is None and victim is None:
                return "busy"
            self._stats["prewarm_requests"] += 1
            self._emit_locked("prewarm_requested", bundle=name)
            self._prewarm_tasks[name] = asyncio.create_task(
                self._run_prewarm(name)
            )
            return "loading"

    async def _run_prewarm(self, name: str) -> None:
        try:
            lease = await self.acquire(name, timeout=PREWARM_TIMEOUT_SECONDS)
            await self.release(lease)
        except asyncio.CancelledError:
            raise
        except BundleError as exc:
            log.info("prewarm %s did not complete: %s", name, exc)
        finally:
            self._prewarm_tasks.pop(name, None)

    async def snapshot(self) -> dict[str, Any]:
        """Return a JSON-safe snapshot for health/config/metrics endpoints."""
        async with self._cond:
            self._refresh_allowed_locked()
            now = self._clock()
            bundles: dict[str, Any] = {}
            for name, runtime in self._runtime.items():
                spec = self._specs[name]
                ttl_remaining: float | None = None
                if (
                    runtime.state == "ready"
                    and runtime.refcount == 0
                    and runtime.demand == 0
                    and runtime.idle_since is not None
                    and spec.ttl_seconds > 0
                ):
                    ttl_remaining = round(
                        max(0.0, spec.ttl_seconds - (now - runtime.idle_since)), 1
                    )
                bundles[name] = {
                    "state": runtime.state,
                    "gpu": runtime.gpu,
                    "refcount": runtime.refcount,
                    "demand": runtime.demand,
                    "idle_seconds": (
                        round(now - runtime.idle_since, 1)
                        if runtime.idle_since is not None
                        else None
                    ),
                    "ttl_remaining_seconds": ttl_remaining,
                    "last_used": runtime.last_used,
                    "loaded_at": runtime.loaded_at,
                    "error": runtime.error,
                    "last_stop_reason": runtime.last_stop_reason,
                    "modes": list(spec.modes),
                    "ttl_seconds": spec.ttl_seconds,
                    "memory_mb": spec.memory_mb,
                }
            memory: dict[int, int] = {}
            allocated: dict[int, int] = {}
            reserved: dict[int, int] = {}
            for name, runtime in self._runtime.items():
                if (
                    runtime.gpu is not None
                    and runtime.state in {"loading", "ready", "stopping"}
                ):
                    allocated[runtime.gpu] = (
                        allocated.get(runtime.gpu, 0) + self._specs[name].memory_mb
                    )
            for gpu in self._allowed:
                memory[gpu] = self._gpu_total_mb(gpu)
                reserved[gpu] = self._reserved_for_locked(gpu)
            return {
                "allowed_gpus": list(self._allowed),
                "gpu_memory_mb": memory,
                "gpu_allocated_mb": {
                    gpu: allocated.get(gpu, 0) for gpu in self._allowed
                },
                "gpu_reserved_mb": reserved,
                "gpu_free_mb": {
                    gpu: max(0, memory[gpu] - allocated.get(gpu, 0) - reserved[gpu])
                    for gpu in self._allowed
                },
                "gpu_available_mb": {
                    gpu: self._available_for_bundles_locked(gpu)
                    for gpu in self._allowed
                },
                "gpu_reserve_mb": self._gpu_reserve_mb,
                "waiting": self._waiting,
                "bundles": bundles,
                "stats": dict(self._stats),
                "events": list(self._events)[-50:],
            }

    async def set_reserved_mb(self, reserved: Mapping[int, int]) -> None:
        """Replace reserved (e.g. shared-infra) budgets per GPU; wakes waiters."""
        async with self._cond:
            self._reserved = {
                int(gpu): max(0, int(mb)) for gpu, mb in reserved.items()
            }
            self._cond.notify_all()

    async def unload(self, name: str, *, reason: str = "manual") -> str:
        """Manually stop an idle bundle; refuse when it has users or is loading."""
        if name not in self._specs:
            raise KeyError(name)
        stop_task: asyncio.Task[None] | None = None
        async with self._cond:
            self._refresh_allowed_locked()
            runtime = self._runtime[name]
            if runtime.state == "stopping":
                stop_task = runtime.task
            elif runtime.state == "loading":
                raise BundleBusyError("该模式正在加载，请稍后再卸载。")
            elif runtime.state == "ready":
                if runtime.refcount > 0 or runtime.demand > 0:
                    raise BundleBusyError(
                        "该模式仍有活跃会话或排队用户，不能卸载；请先结束会话。"
                    )
                self._start_stop_locked(name, reason)
                stop_task = runtime.task
            elif runtime.state == "failed":
                runtime.state = "stopped"
                runtime.error = None
                runtime.failed_at = None
                runtime.gpu = None
                self._emit_locked("failed_cleared", bundle=name)
                self._cond.notify_all()
                return "stopped"
            else:
                return "stopped"
        if stop_task is not None:
            try:
                await stop_task
            except asyncio.CancelledError:
                pass
        return "stopped"

    async def shutdown(self) -> None:
        """Stop the reaper and every loaded/loading bundle (used on portal exit)."""
        self._closing = True
        reaper = self._reaper_task
        self._reaper_task = None
        if reaper is not None and not reaper.done():
            reaper.cancel()
            try:
                await reaper
            except asyncio.CancelledError:
                pass
        prewarm_tasks = list(self._prewarm_tasks.values())
        for task in prewarm_tasks:
            if not task.done():
                task.cancel()
        if prewarm_tasks:
            await asyncio.gather(*prewarm_tasks, return_exceptions=True)
        async with self._cond:
            tasks: list[asyncio.Task[None]] = []
            for runtime in self._runtime.values():
                if runtime.task is not None and not runtime.task.done():
                    runtime.task.cancel()
                    tasks.append(runtime.task)
                if runtime.state in {"loading", "ready"}:
                    runtime.state = "stopping"
            self._cond.notify_all()
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001
                log.exception("bundle task failed during shutdown")
        for name, spec in self._specs.items():
            runtime = self._runtime[name]
            if runtime.state in {"stopping", "loading", "ready"}:
                try:
                    await self._backend.stop(spec)
                except Exception:  # noqa: BLE001
                    log.exception("backend stop failed during shutdown: %s", name)
            runtime.state = "stopped"
            runtime.gpu = None
            runtime.task = None
        async with self._cond:
            self._cond.notify_all()

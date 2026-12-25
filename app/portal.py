"""Unified portal for multi-GPU elastic bundle scheduling (opt-in P1).

The portal keeps the existing browser UI, auth, queue protocol and PCM
playback, but removes the "one profile at a time" limitation: every supported
mode is listed in one page, and session WebSockets are routed to a
self-contained backend bundle.  A GPU-pool scheduler starts bundles on demand,
evicts idle bundles under pressure and unloads them after an idle TTL.

The legacy single-GPU gateway in :mod:`app.main` is untouched and remains the
default deployment.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import time
from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import websockets
from fastapi import FastAPI, HTTPException, Query, Request, Response, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.websockets import WebSocketDisconnect

from . import auth, metrics
from .cosyvoice_catalog import COSYVOICE_DIALECTS, cosyvoice_target_languages
from .gate import SessionGate, TurnTicket
from .languages import (
    DIALECT_NAMES,
    E2E_TARGET_LANGUAGES,
    SIMUL_TARGET_LANGUAGES,
    SOURCE_LANGUAGES,
    TARGET_LANGUAGES,
    VOICES,
)
from .multi_gpu import metrics as gpu_metrics
from .multi_gpu.quota import UserQuota
from .multi_gpu.runtime import OLLAMA_MODEL, ProcessBundleBackend
from .multi_gpu.scheduler import (
    BundleBusyError,
    BundleScheduler,
    BundleStartError,
    BundleTimeoutError,
)
from .multi_gpu.specs import (
    ALL_MODES,
    BUNDLE_ORDER,
    MODE_TO_BUNDLE,
    PORTAL_PORT,
    BundleSpec,
    build_bundle_specs,
    build_infra_spec,
    discover_gpu_memory_mb,
    parse_gpu_pool,
    read_gpu_pool,
    resolve_gpu_pool,
    shared_infra_enabled,
    validate_bundle_specs,
)

logging.basicConfig(
    level=os.environ.get("SIMUL_LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("simul.portal")

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = Path(__file__).resolve().parent / "static"

QUEUE_MAX = max(0, int(os.environ.get("SIMUL_QUEUE_MAX", "8") or 8))
QUEUE_TIMEOUT_SECONDS = max(
    1.0, float(os.environ.get("SIMUL_QUEUE_TIMEOUT_SECONDS", "900") or 900)
)
MAX_SESSION_SECONDS = max(
    0.0, float(os.environ.get("SIMUL_MAX_SESSION_SECONDS", "0") or 0)
)
PREVIEW_TIMEOUT_SECONDS = max(
    10.0, float(os.environ.get("SIMUL_PREVIEW_TIMEOUT_SECONDS", "240") or 240)
)
REAPER_INTERVAL_SECONDS = max(
    0.5, float(os.environ.get("SIMUL_GPU_REAPER_SECONDS", "5") or 5)
)
USER_MAX_SESSIONS = max(
    1, int(os.environ.get("SIMUL_USER_MAX_SESSIONS", "1") or 1)
)

MODE_LABELS: dict[str, str] = {
    "cascade": "标准级联",
    "e2e": "SeamlessStreaming",
    "simul": "SimulS2ST-Omni",
    "cosyvoice": "CosyVoice 方言/克隆",
    "cascade-stream": "流式级联",
}


@dataclass(frozen=True)
class Support:
    """Which bundles/modes have their local weights and runtimes present."""

    bundles: dict[str, bool]
    modes: dict[str, bool]

    @property
    def supported_modes(self) -> list[str]:
        return [mode for mode in ALL_MODES if self.modes.get(mode)]


def _detect_support(backend: ProcessBundleBackend) -> Support:
    root = backend.root
    models = root / "models"
    audio_ok = backend.audio_bin.exists()
    ollama_ok = bool(backend.ollama_bin) and (
        Path(backend.ollama_bin).exists() or shutil.which(backend.ollama_bin) is not None
    )
    gguf_ok = (models / "Hy-MT2-7B-GGUF" / "Hy-MT2-7B-Q4_K_M.gguf").exists()
    tts_ok = (models / "Qwen3-TTS-12Hz-0.6B-CustomVoice").exists()
    asr17_ok = (models / "Qwen3-ASR-1.7B").exists()
    asr06_ok = (models / "Qwen3-ASR-0.6B").exists()
    seamless_ok = (backend.seamless_home / ".venv" / "bin" / "uvicorn").exists()
    cosy_ok = (
        (backend.cosy_home / "weights" / "Fun-CosyVoice3-0.5B-2512" / "cosyvoice3.yaml").exists()
        and (backend.cosy_home / "envs" / "cosyvoice" / "bin" / "python").exists()
        and (backend.cosy_home / "repos" / "CosyVoice" / "cosyvoice" / "cli" / "cosyvoice.py").exists()
    )
    simul_ok = (
        (backend.simul_home / "envs" / "inference" / "bin" / "python").exists()
        and (backend.simul_home / "repo" / "demo" / "server.py").exists()
    )
    stream_ok = (
        (backend.stream_weights / "model.safetensors").exists()
        and audio_ok
        and tts_ok
        and gguf_ok
        and ollama_ok
    )
    cascade_ok = (
        asr17_ok
        and tts_ok
        and audio_ok
        and gguf_ok
        and ollama_ok
        and seamless_ok
    )
    cosy_bundle_ok = (
        cosy_ok and asr06_ok and tts_ok and gguf_ok and ollama_ok
    )
    simul_bundle_ok = simul_ok
    bundles = {
        "cascade": cascade_ok,
        "stream": stream_ok,
        "cosy": cosy_bundle_ok,
        "simul": simul_bundle_ok,
    }
    modes: dict[str, bool] = {}
    for mode in ALL_MODES:
        bundle = MODE_TO_BUNDLE[mode]
        supported = bundles[bundle]
        if mode == "e2e":
            supported = supported and seamless_ok
        modes[mode] = supported
    return Support(bundles=bundles, modes=modes)


def _mode_bundle_state(mode: str, snapshot: Mapping[str, Any]) -> dict[str, Any]:
    bundle_name = MODE_TO_BUNDLE[mode]
    bundles = snapshot.get("bundles") or {}
    info = bundles.get(bundle_name) if isinstance(bundles, dict) else None
    return info if isinstance(info, dict) else {}


def build_config(
    snapshot: Mapping[str, Any],
    support: Support,
) -> dict[str, Any]:
    """Build the existing frontend config shape with all cold modes available."""
    allowed = snapshot.get("allowed_gpus") or []
    gpu_ready = bool(allowed)
    modes: dict[str, Any] = {}
    for mode in ("cascade", "e2e", "simul", "cosyvoice", "cascade-stream"):
        supported = support.modes.get(mode, False)
        info = _mode_bundle_state(mode, snapshot)
        modes[mode] = {
            "supported": supported,
            # "available" means "can be started now (cold start allowed)"; the
            # portal's queue/loading UI handles the load itself.  With an empty
            # allow-list the UI disables start and keeps polling /api/config.
            "available": supported and gpu_ready,
            "available_without_tts": supported and gpu_ready,
            "loaded": info.get("state") == "ready",
            "state": info.get("state", "stopped") if supported else "unsupported",
            "gpu": info.get("gpu") if supported else None,
            "error": info.get("error") if supported else None,
        }
    cascade_supported = support.bundles.get("cascade", False)
    stream_supported = support.bundles.get("stream", False)
    cosy_supported = support.bundles.get("cosy", False)
    simul_supported = support.bundles.get("simul", False)
    any_mt = bool(cascade_supported or stream_supported or cosy_supported)
    return {
        "source_languages": SOURCE_LANGUAGES,
        "target_languages": TARGET_LANGUAGES,
        "voices": VOICES,
        "dialects": DIALECT_NAMES,
        "engine": {
            "ready": cascade_supported and gpu_ready,
            "device": "multi-gpu",
            "asr": "per-bundle",
            "tts": "per-bundle",
            "tts_sample_rate": 24000,
            "load_seconds": {},
        },
        "profile": "multi-gpu",
        "supported_modes": support.supported_modes,
        "modes": modes,
        "cascade": {
            "enabled": cascade_supported,
            "supported": cascade_supported,
            "available": cascade_supported and gpu_ready,
        },
        "mt": {
            "ready": any_mt and gpu_ready,
            "model": OLLAMA_MODEL,
            "backend": "ollama",
            "device": "per-bundle",
            "mode": "per-bundle",
            "error": None,
        },
        "tts_backend": "multi",
        "audiocpp": {
            "ready": bool(cascade_supported or stream_supported) and gpu_ready,
            "mode": "per-bundle",
        },
        "cascade_stream": {
            "available": stream_supported and gpu_ready,
            "available_without_tts": stream_supported and gpu_ready,
            "supported": stream_supported,
            "label": "Confucius4-R2T2 streaming cascade",
            "target_languages": TARGET_LANGUAGES,
            "source_languages": SOURCE_LANGUAGES,
            "asr": {"ready": stream_supported, "model": "confucius-r2t2", "mode": "per-bundle"},
        },
        "cosyvoice": {
            "available": cosy_supported and gpu_ready,
            "available_without_tts": cosy_supported and gpu_ready,
            "supported": cosy_supported,
            "label": "CosyVoice3",
            "target_languages": cosyvoice_target_languages(),
            "dialects": COSYVOICE_DIALECTS,
            "clone_supported": True,
            "default_prompt": "bundled zero_shot_prompt.wav",
            "service": {"ready": cosy_supported, "mode": "per-bundle"},
        },
        "e2e": {
            "available": support.modes.get("e2e", False) and gpu_ready,
            "supported": support.modes.get("e2e", False),
            "label": "SeamlessStreaming",
            "target_languages": E2E_TARGET_LANGUAGES,
        },
        "simul": {
            "available": simul_supported and gpu_ready,
            "supported": simul_supported,
            "label": "SimulS2ST-Omni",
            "target_languages": SIMUL_TARGET_LANGUAGES,
        },
        "sample_rate": 16000,
        "limits": {
            "profile": os.environ.get("SIMUL_VAD_PROFILE", "fast"),
            "min_speech_ms": 300,
            "max_speech_ms": 5500,
            "silence_ms": 400,
        },
        "multi_gpu": {
            "allowed_gpus": list(allowed) if isinstance(allowed, list) else [],
            "bundles": snapshot.get("bundles") or {},
        },
    }


def build_health(
    snapshot: Mapping[str, Any],
    support: Support,
    gates: Mapping[str, SessionGate],
) -> dict[str, Any]:
    """Build an operational health payload (compatible with portal scripts)."""
    allowed = snapshot.get("allowed_gpus") or []
    allowed_list = list(allowed) if isinstance(allowed, list) else []
    supported_modes = support.supported_modes
    ready = bool(supported_modes) and bool(allowed_list)
    bundle_states = snapshot.get("bundles") or {}
    modes: dict[str, Any] = {}
    for mode in ALL_MODES:
        info = _mode_bundle_state(mode, snapshot)
        modes[mode] = {
            "supported": support.modes.get(mode, False),
            "available": support.modes.get(mode, False) and bool(allowed_list),
            "state": info.get("state", "stopped"),
            "gpu": info.get("gpu"),
            "error": info.get("error"),
        }
    waiting_by_bundle = {name: gate.queue_length for name, gate in gates.items()}
    active_by_bundle = {name: int(gate.locked) for name, gate in gates.items()}
    return {
        "ok": ready,
        "live": True,
        "ready": ready,
        "mode": "multi-gpu",
        "profile": "multi-gpu",
        "supported_modes": supported_modes,
        "cascade_ready": bool(
            isinstance(bundle_states, dict)
            and (bundle_states.get("cascade") or {}).get("state") == "ready"
        ),
        "cosyvoice_ready": bool(
            isinstance(bundle_states, dict)
            and (bundle_states.get("cosy") or {}).get("state") == "ready"
        ),
        "cascade_stream_ready": bool(
            isinstance(bundle_states, dict)
            and (bundle_states.get("stream") or {}).get("state") == "ready"
        ),
        "simul": bool(
            isinstance(bundle_states, dict)
            and (bundle_states.get("simul") or {}).get("state") == "ready"
        ),
        "degraded": False,
        "queue": {
            "waiting": sum(waiting_by_bundle.values()),
            "active": sum(active_by_bundle.values()),
            "max": QUEUE_MAX,
            "timeout_seconds": int(QUEUE_TIMEOUT_SECONDS),
            "max_session_seconds": int(MAX_SESSION_SECONDS),
        },
        "queues": {
            name: {
                "waiting": waiting_by_bundle[name],
                "active": active_by_bundle[name],
                "max": gates[name].max_waiters,
            }
            for name in gates
        },
        "modes": modes,
        "bundles": bundle_states,
        "gpus": {
            "allowed": allowed_list,
            "memory_mb": snapshot.get("gpu_memory_mb") or {},
            "allocated_mb": snapshot.get("gpu_allocated_mb") or {},
            "reserved_mb": snapshot.get("gpu_reserved_mb") or {},
            "free_mb": snapshot.get("gpu_free_mb") or {},
            "available_mb": snapshot.get("gpu_available_mb") or {},
            "reserve_mb": snapshot.get("gpu_reserve_mb", 2048),
            "waiting": snapshot.get("waiting", 0),
        },
        "tts_backend": "per-bundle",
        "asr": {"ready": bool(supported_modes), "mode": "per-bundle"},
        "mt": {
            "ready": bool(support.bundles.get("cascade") or support.bundles.get("stream") or support.bundles.get("cosy")),
            "model": OLLAMA_MODEL,
            "backend": "ollama",
            "mode": "per-bundle",
            "error": None,
        },
    }


async def _sync_demand(
    manager: BundleScheduler, gates: Mapping[str, SessionGate], bundle: str
) -> None:
    gate = gates[bundle]
    demand = gate.queue_length + (1 if gate.locked else 0)
    await manager.update_demand(bundle, demand)


def _update_gpu_metrics(
    snapshot: Mapping[str, Any], gates: Mapping[str, SessionGate]
) -> None:
    gpu_metrics.update_from_snapshot(
        dict(snapshot),
        {name: gate.queue_length for name, gate in gates.items()},
    )
    metrics.QUEUE_DEPTH.set(sum(gate.queue_length for gate in gates.values()))


def _gpu_pool_provider() -> Callable[[], list[int]]:
    """Build a provider that re-reads a pool file/env on every scheduler tick."""
    explicit = bool(
        os.environ.get("SIMUL_GPU_POOL_FILE", "").strip()
        or os.environ.get("SIMUL_GPU_POOL", "").strip()
    )
    try:
        initial = resolve_gpu_pool()
    except Exception:  # noqa: BLE001
        log.exception("could not resolve initial GPU pool; trying discovery")
        initial = sorted(discover_gpu_memory_mb())

    def provider() -> list[int]:
        if not explicit:
            return list(initial)
        try:
            pool = read_gpu_pool()
        except FileNotFoundError:
            log.warning("GPU pool file missing; keeping previous/fallback pool")
            pool = parse_gpu_pool(os.environ.get("SIMUL_GPU_POOL", ""))
        if pool is None:
            return list(initial)
        return pool

    return provider


def _on_scheduler_event(event: dict[str, object]) -> None:
    """Forward scheduler events to Prometheus and the portal log."""
    gpu_metrics.record_event(event)
    kind = event.get("type")
    if kind in {
        "bundle_ready",
        "load_failed",
        "unload_started",
        "bundle_stopped",
        "gpu_pool_changed",
        "acquire_timeout",
    }:
        log.info(
            "scheduler event: %s bundle=%s gpu=%s reason=%s",
            kind,
            event.get("bundle"),
            event.get("gpu"),
            event.get("reason"),
        )


def _infra_payload() -> dict[str, Any]:
    """Describe the shared inference layer for health/config/status/UI."""
    backend = app.state.backend
    spec = getattr(backend, "infra_spec", None)
    if spec is None:
        return {"enabled": False}
    info = backend.infra_info()
    idle_since = getattr(app.state, "infra_idle_since", None)
    idle_seconds: float | None = None
    ttl_remaining: float | None = None
    if backend.infra_ready and idle_since is not None:
        idle_seconds = round(max(0.0, time.monotonic() - idle_since), 1)
        if spec.ttl_seconds > 0:
            ttl_remaining = round(max(0.0, spec.ttl_seconds - idle_seconds), 1)
    info.update(
        {
            "idle_seconds": idle_seconds,
            "ttl_remaining_seconds": ttl_remaining,
            "shared": True,
        }
    )
    return info


async def _infra_reaper() -> None:
    """Stop idle shared infra after TTL and relocate it when its GPU is removed."""
    try:
        while True:
            await asyncio.sleep(REAPER_INTERVAL_SECONDS)
            if not app.state.shared_infra:
                continue
            backend = app.state.backend
            manager: BundleScheduler = app.state.manager
            gates: Mapping[str, SessionGate] = app.state.gates
            spec = app.state.infra_spec
            snapshot = await manager.snapshot()
            allowed = sorted(snapshot.get("allowed_gpus") or [])
            infra_gpu = app.state.infra_gpu
            dependent = ("cascade", "stream", "cosy")
            bundles = snapshot.get("bundles") or {}
            busy = any(
                (bundles.get(name) or {}).get("state") in {"loading", "ready", "stopping"}
                for name in dependent
            ) or any(
                gates[name].locked or gates[name].has_waiters for name in dependent
            )
            if infra_gpu not in allowed:
                if busy:
                    app.state.infra_idle_since = None
                    continue
                if backend.infra_ready:
                    await backend.stop_infra()
                if allowed and spec is not None:
                    memory = snapshot.get("gpu_memory_mb") or {}
                    allocated = snapshot.get("gpu_allocated_mb") or {}
                    headroom = int(snapshot.get("gpu_reserve_mb") or 0)
                    candidates = [
                        gpu
                        for gpu in allowed
                        if int(memory.get(gpu, 0))
                        - headroom
                        - int(allocated.get(gpu, 0))
                        >= spec.memory_mb
                    ]
                    if candidates:
                        new_gpu = candidates[0]
                        backend.set_infra_gpu(new_gpu)
                        app.state.infra_gpu = new_gpu
                        await manager.set_reserved_mb({new_gpu: spec.memory_mb})
                        app.state.infra_idle_since = None
                        log.info("shared infra GPU moved to %s", new_gpu)
                else:
                    await manager.set_reserved_mb({})
                    app.state.infra_gpu = 0
                continue
            if busy or not backend.infra_ready:
                app.state.infra_idle_since = None
                continue
            now = time.monotonic()
            if app.state.infra_idle_since is None:
                app.state.infra_idle_since = now
                continue
            ttl = spec.ttl_seconds if spec is not None else 0.0
            if ttl > 0 and now - app.state.infra_idle_since >= ttl:
                await backend.stop_infra()
                app.state.infra_idle_since = None
                log.info("shared infra stopped reason=ttl")
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        log.exception("shared infra reaper failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    shared_infra = shared_infra_enabled()
    specs = build_bundle_specs(shared_infra=shared_infra)
    infra_spec = build_infra_spec(shared_infra=shared_infra)
    validate_bundle_specs(specs, infra=infra_spec)
    provider = _gpu_pool_provider()
    try:
        initial_allowed = sorted(provider())
    except Exception:  # noqa: BLE001
        log.exception("initial GPU pool probe failed")
        initial_allowed = []
    infra_gpu = initial_allowed[0] if (shared_infra and initial_allowed) else 0
    backend = ProcessBundleBackend(
        specs,
        shared_infra=shared_infra,
        infra_gpu=infra_gpu,
        infra_spec=infra_spec,
    )
    memory = discover_gpu_memory_mb()
    reserved = (
        {infra_gpu: infra_spec.memory_mb}
        if shared_infra and infra_spec is not None and infra_gpu in initial_allowed
        else {}
    )
    scheduler = BundleScheduler(
        specs,
        backend,
        allowed_provider=provider,
        gpu_memory_mb=memory,
        reaper_interval=REAPER_INTERVAL_SECONDS,
        on_event=_on_scheduler_event,
        reserved_mb=reserved,
    )
    support = _detect_support(backend)
    gates = {
        name: SessionGate(max_waiters=QUEUE_MAX, switch_timeout_seconds=0.0)
        for name in BUNDLE_ORDER
    }
    app.state.specs = specs
    app.state.backend = backend
    app.state.manager = scheduler
    app.state.support = support
    app.state.gates = gates
    app.state.quota = UserQuota(
        max_sessions=USER_MAX_SESSIONS,
        enabled=bool(auth.USER_TOKENS),
    )
    app.state.shared_infra = shared_infra
    app.state.infra_spec = infra_spec
    app.state.infra_gpu = infra_gpu
    app.state.infra_idle_since = None
    app.state.infra_task = None
    await scheduler.start()
    if shared_infra:
        app.state.infra_task = asyncio.create_task(_infra_reaper())
    startup_snapshot = await scheduler.snapshot()
    log.info(
        "multi-GPU portal ready: modes=%s allowed_gpus=%s layout=%s ttl=%s",
        support.supported_modes,
        startup_snapshot.get("allowed_gpus"),
        "shared-infra" if shared_infra else "self-contained",
        ", ".join(
            f"{name}={spec.ttl_seconds:.0f}s" for name, spec in specs.items()
        ),
    )
    try:
        yield
    finally:
        log.info("multi-GPU portal shutting down; stopping bundles")
        infra_task = app.state.infra_task
        if infra_task is not None and not infra_task.done():
            infra_task.cancel()
            with suppress(asyncio.CancelledError):
                await infra_task
        await scheduler.shutdown()
        await backend.stop_infra()


app = FastAPI(title="本地同声传译 · 多卡门户", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def auth_middleware(request: Request, call_next: Any) -> Response:
    if not auth.enabled():
        return await call_next(request)
    path = request.url.path
    if (
        path in {"/", "/favicon.ico", "/api/login", "/api/logout", "/logout", "/api/ready"}
        or path.startswith("/static/")
    ):
        return await call_next(request)
    if auth.request_authenticated(request):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    return Response("Unauthorized", status_code=401)


@app.get("/")
async def index(request: Request) -> Response:
    if auth.enabled() and not auth.request_authenticated(request):
        return HTMLResponse(
            auth.login_page(),
            headers={"Cache-Control": "no-store"},
        )
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


@app.get("/favicon.ico")
async def favicon() -> Response:
    return Response(status_code=204)


@app.post("/api/login")
async def login(request: Request) -> JSONResponse:
    if not auth.enabled():
        return JSONResponse({"ok": True, "auth_required": False})
    client = auth.client_key(request)
    allowed, retry_after = auth.LOGIN_LIMITER.allow(client)
    if not allowed:
        log.warning("login rate limited client=%s retry_after=%ss", client, retry_after)
        return JSONResponse(
            status_code=429,
            content={"detail": "登录尝试过于频繁，请稍后再试。"},
            headers={"Retry-After": str(retry_after)},
        )
    try:
        payload = await request.json()
    except Exception as exc:  # noqa: BLE001
        auth.LOGIN_LIMITER.fail(client)
        raise HTTPException(status_code=400, detail="invalid login request") from exc
    token = str(payload.get("token") or "") if isinstance(payload, dict) else ""
    identity = auth.identity_for_token(token)
    if identity is None:
        auth.LOGIN_LIMITER.fail(client)
        log.warning("login failed client=%s", client)
        raise HTTPException(status_code=401, detail="访问令牌无效")
    auth.LOGIN_LIMITER.reset(client)
    log.info("login accepted client=%s user=%s", client, identity)
    response = JSONResponse(
        {"ok": True, "auth_required": True, "user": identity}
    )
    auth.set_session_cookie(response, request, identity)
    return response


@app.post("/api/logout")
async def api_logout() -> JSONResponse:
    response = JSONResponse({"ok": True})
    auth.clear_session_cookie(response)
    return response


@app.post("/logout")
async def logout() -> RedirectResponse:
    response = RedirectResponse("/", status_code=303)
    auth.clear_session_cookie(response)
    return response


@app.get("/api/health")
async def health() -> dict[str, Any]:
    snapshot = await app.state.manager.snapshot()
    _update_gpu_metrics(snapshot, app.state.gates)
    payload = build_health(snapshot, app.state.support, app.state.gates)
    payload["shared_infra"] = bool(app.state.shared_infra)
    payload["infra"] = _infra_payload()
    return payload


@app.get("/api/ready")
async def ready() -> JSONResponse:
    payload = await health()
    # /api/ready is anonymous (load-balancer/Caddy probe).  Keep detailed
    # bundle errors and GPU internals on the authenticated /api/health endpoint.
    summary = {
        "ok": payload["ok"],
        "live": True,
        "ready": payload["ready"],
        "mode": "multi-gpu",
        "queue": payload["queue"],
        "supported_modes": payload["supported_modes"],
        "gpus": {"allowed": payload["gpus"]["allowed"]},
    }
    return JSONResponse(
        status_code=200 if payload["ready"] else 503,
        content=summary,
    )


@app.get("/metrics")
async def prometheus_metrics() -> Response:
    snapshot = await app.state.manager.snapshot()
    _update_gpu_metrics(snapshot, app.state.gates)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/api/config")
async def config(request: Request) -> dict[str, Any]:
    snapshot = await app.state.manager.snapshot()
    _update_gpu_metrics(snapshot, app.state.gates)
    payload = build_config(snapshot, app.state.support)
    payload["user"] = auth.request_user(request)
    payload["shared_infra"] = bool(app.state.shared_infra)
    payload["infra"] = _infra_payload()
    payload["multi_gpu"]["shared_infra"] = bool(app.state.shared_infra)
    return payload


@app.post("/api/mode")
async def switch_mode(request: Request) -> JSONResponse:
    """Select/prewarm a mode without switching a profile or reloading the page."""
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="invalid mode request")
    mode = str(payload.get("mode") or "").strip().lower() if isinstance(payload, dict) else ""
    support: Support = app.state.support
    if mode not in ALL_MODES or not support.modes.get(mode):
        raise HTTPException(status_code=400, detail=f"不支持的翻译模式：{mode or 'empty'}")
    bundle = MODE_TO_BUNDLE[mode]
    gate: SessionGate = app.state.gates[bundle]
    gate_was_busy = gate.locked or gate.has_waiters
    result = await app.state.manager.prewarm(bundle)
    log.info(
        "mode selected mode=%s bundle=%s prewarm=%s queue_busy=%s",
        mode,
        bundle,
        result,
        gate_was_busy,
    )
    return JSONResponse(
        {
            "ok": True,
            "switched": False,
            "profile": "multi-gpu",
            "mode": mode,
            "bundle": bundle,
            "prewarm": result,
        }
    )


def _resolve_bundle(payload: object) -> str:
    """Resolve a management request's ``bundle`` or ``mode`` to a bundle name."""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="invalid request")
    raw_bundle = str(payload.get("bundle") or "").strip().lower()
    raw_mode = str(payload.get("mode") or "").strip().lower()
    specs = app.state.specs
    if raw_bundle:
        if raw_bundle not in specs:
            raise HTTPException(status_code=400, detail=f"未知 bundle：{raw_bundle}")
        return raw_bundle
    if raw_mode:
        if raw_mode not in ALL_MODES:
            raise HTTPException(status_code=400, detail=f"未知模式：{raw_mode}")
        bundle = MODE_TO_BUNDLE[raw_mode]
        if not app.state.support.modes.get(raw_mode):
            raise HTTPException(status_code=400, detail=f"当前未安装该模式：{raw_mode}")
        return bundle
    raise HTTPException(status_code=400, detail="需要 bundle 或 mode 字段")


@app.get("/api/multi-gpu/status")
async def multi_gpu_status(request: Request) -> dict[str, Any]:
    """Detailed scheduler/GPU/event status for the management panel."""
    snapshot = await app.state.manager.snapshot()
    _update_gpu_metrics(snapshot, app.state.gates)
    gates: Mapping[str, SessionGate] = app.state.gates
    quota: UserQuota = app.state.quota
    support: Support = app.state.support
    return {
        "mode": "multi-gpu",
        "profile": "multi-gpu",
        "generated_at": time.time(),
        "user": auth.request_user(request),
        "supported_modes": support.supported_modes,
        "gpus": {
            "allowed": snapshot.get("allowed_gpus") or [],
            "memory_mb": snapshot.get("gpu_memory_mb") or {},
            "allocated_mb": snapshot.get("gpu_allocated_mb") or {},
            "reserved_mb": snapshot.get("gpu_reserved_mb") or {},
            "free_mb": snapshot.get("gpu_free_mb") or {},
            "available_mb": snapshot.get("gpu_available_mb") or {},
            "reserve_mb": snapshot.get("gpu_reserve_mb", 2048),
            "waiting": snapshot.get("waiting", 0),
        },
        "shared_infra": bool(app.state.shared_infra),
        "infra": _infra_payload(),
        "bundles": snapshot.get("bundles") or {},
        "queues": {
            name: {
                "waiting": gate.queue_length,
                "active": int(gate.locked),
                "max": gate.max_waiters,
            }
            for name, gate in gates.items()
        },
        "users": quota.snapshot(auth.user_names()),
        "quota": {
            "enabled": quota.enabled,
            "max_sessions": quota.max_sessions,
            "named_users": auth.user_names(),
        },
        "events": snapshot.get("events") or [],
        "stats": snapshot.get("stats") or {},
    }


@app.post("/api/multi-gpu/prewarm")
async def multi_gpu_prewarm(request: Request) -> JSONResponse:
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="invalid request")
    bundle = _resolve_bundle(payload)
    result = await app.state.manager.prewarm(bundle)
    log.info("management prewarm bundle=%s result=%s", bundle, result)
    return JSONResponse({"ok": True, "bundle": bundle, "prewarm": result})


@app.post("/api/multi-gpu/unload")
async def multi_gpu_unload(request: Request) -> JSONResponse:
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="invalid request")
    bundle = _resolve_bundle(payload)
    try:
        result = await app.state.manager.unload(bundle, reason="manual")
    except BundleBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    log.info("management unload bundle=%s result=%s", bundle, result)
    return JSONResponse({"ok": True, "bundle": bundle, "state": result})


@app.get("/api/preview")
async def preview(
    lang: str = Query(...),
    speaker: str | None = Query(default=None),
    mode: str = Query(default="cascade"),
) -> Response:
    """Proxy the preview request to the cascade bundle (loading it if needed)."""
    support: Support = app.state.support
    mode = mode.strip().lower()
    if mode not in {"cascade", "e2e"}:
        raise HTTPException(
            status_code=400,
            detail="试听仅支持标准级联/Seamless 模式（其他模式仍可正常同传）。",
        )
    if not support.bundles.get("cascade"):
        raise HTTPException(status_code=503, detail="级联服务栈未安装。")
    lease = None
    try:
        lease = await app.state.manager.acquire(
            "cascade", timeout=PREVIEW_TIMEOUT_SECONDS
        )
        gateway_port = app.state.specs["cascade"].port("gateway")
        params = {"lang": lang}
        if speaker is not None:
            params["speaker"] = speaker
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(240.0, connect=3.0), trust_env=False
        ) as client:
            response = await client.get(
                f"http://127.0.0.1:{gateway_port}/api/preview", params=params
            )
        if response.status_code != 200:
            detail = f"HTTP {response.status_code}"
            with suppress(Exception):
                payload = response.json()
                detail = str(payload.get("detail") or detail)
            raise HTTPException(status_code=response.status_code, detail=detail)
        return Response(
            content=response.content,
            media_type="audio/wav",
            headers={
                "Cache-Control": "no-store",
                "X-Simul-TTS-Backend": response.headers.get(
                    "X-Simul-TTS-Backend", "cascade"
                ),
            },
        )
    except (BundleTimeoutError, BundleStartError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        if lease is not None:
            await app.state.manager.release(lease)


# ----------------------------------------------------------------------
# Queue helpers (same wire format as app.main)
# ----------------------------------------------------------------------
async def _send_queue_update(
    websocket: WebSocket, gate: SessionGate, ticket: TurnTicket
) -> None:
    await websocket.send_json(
        {
            "type": "queued",
            "position": ticket.position,
            "ahead": max(0, ticket.position - 1),
            "queue_size": gate.queue_length,
            "max_queue": gate.max_waiters,
            "timeout_seconds": int(QUEUE_TIMEOUT_SECONDS),
            "message": (
                "即将轮到您，请准备…"
                if ticket.position <= 1
                else f"排队中：前面还有 {ticket.position - 1} 人…"
            ),
        }
    )


async def _wait_for_turn(
    websocket: WebSocket,
    gate: SessionGate,
    ticket: TurnTicket,
    timeout_seconds: float,
) -> bool:
    """Wait for a queued turn; handles queue updates, stop, ping and disconnect."""
    started = time.monotonic()
    deadline = started + timeout_seconds
    metrics.QUEUE_DEPTH.set(gate.queue_length)
    granted_metric = False

    def granted() -> bool:
        nonlocal granted_metric
        if not granted_metric:
            granted_metric = True
            metrics.QUEUE_WAIT_SECONDS.observe(time.monotonic() - started)
        return True

    try:
        await _send_queue_update(websocket, gate, ticket)
    except Exception:  # noqa: BLE001
        gate.cancel_waiter(ticket)
        metrics.QUEUE_DEPTH.set(gate.queue_length)
        return False

    recv_task = asyncio.create_task(websocket.receive())
    event_task = asyncio.create_task(ticket.event.wait())
    last_position = ticket.position
    try:
        while True:
            if ticket.event.is_set():
                return granted()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if ticket.event.is_set():
                    return granted()
                cancelled = gate.cancel_waiter(ticket)
                metrics.QUEUE_DEPTH.set(gate.queue_length)
                if not cancelled and ticket.event.is_set():
                    return granted()
                with suppress(Exception):
                    await websocket.send_json(
                        {
                            "type": "error",
                            "message": (
                                f"排队等待超过 {int(timeout_seconds)} 秒，请稍后重新开始。"
                            ),
                        }
                    )
                    await websocket.close(code=1013)
                return False
            done, _pending = await asyncio.wait(
                {recv_task, event_task},
                timeout=min(0.5, remaining),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if ticket.event.is_set():
                return granted()
            if recv_task in done:
                try:
                    message = recv_task.result()
                except Exception:  # noqa: BLE001
                    gate.cancel_waiter(ticket)
                    metrics.QUEUE_DEPTH.set(gate.queue_length)
                    return False
                if message.get("type") == "websocket.disconnect":
                    gate.cancel_waiter(ticket)
                    metrics.QUEUE_DEPTH.set(gate.queue_length)
                    return False
                text = message.get("text")
                if text:
                    try:
                        data = json.loads(text)
                    except json.JSONDecodeError:
                        data = {}
                    kind = data.get("type")
                    if kind == "stop":
                        cancelled = gate.cancel_waiter(ticket)
                        metrics.QUEUE_DEPTH.set(gate.queue_length)
                        with suppress(Exception):
                            await websocket.send_json(
                                {
                                    "type": "cancelled",
                                    "message": "已取消排队。",
                                    "queue_size": gate.queue_length,
                                }
                            )
                        with suppress(Exception):
                            await websocket.close(code=1000)
                        log.info(
                            "queued user cancelled ticket=%s queue=%s",
                            cancelled,
                            gate.queue_length,
                        )
                        return False
                    if kind == "ping":
                        with suppress(Exception):
                            await websocket.send_json({"type": "pong"})
                    elif kind == "start":
                        with suppress(Exception):
                            await websocket.send_json(
                                {
                                    "type": "error",
                                    "message": "会话已在排队中，请等待轮到后自动开始。",
                                }
                            )
                recv_task = asyncio.create_task(websocket.receive())
            if ticket.position > 0 and ticket.position != last_position:
                last_position = ticket.position
                with suppress(Exception):
                    await _send_queue_update(websocket, gate, ticket)
            if time.monotonic() >= deadline and not ticket.event.is_set():
                continue
    finally:
        for task in (recv_task, event_task):
            if not task.done():
                task.cancel()
        for task in (recv_task, event_task):
            with suppress(BaseException):
                await task


async def _proxy_session(
    websocket: WebSocket, hello: Mapping[str, Any], spec: BundleSpec
) -> None:
    """Forward the browser WebSocket to the selected bundle's gateway."""
    gateway_port = spec.port("gateway")
    origin = f"http://127.0.0.1:{gateway_port}"
    async with websockets.connect(
        f"ws://127.0.0.1:{gateway_port}/ws/stream",
        additional_headers={"Origin": origin},
        proxy=None,
        max_size=None,
        ping_interval=None,
        open_timeout=30,
        close_timeout=5,
    ) as upstream:
        await upstream.send(json.dumps(dict(hello), ensure_ascii=False))

        async def client_to_backend() -> None:
            while True:
                message = await websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    return
                data = message.get("bytes")
                if data is not None:
                    await upstream.send(data)
                    continue
                text = message.get("text")
                if text is not None:
                    await upstream.send(text)

        async def backend_to_client() -> None:
            async for raw in upstream:
                if isinstance(raw, bytes):
                    await websocket.send_bytes(raw)
                else:
                    await websocket.send_text(raw)

        tasks = [
            asyncio.create_task(client_to_backend()),
            asyncio.create_task(backend_to_client()),
        ]
        done, pending = await asyncio.wait(
            tasks, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            exc = task.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect):
                log.warning("portal proxy ended with error: %s", exc)


async def _watch_client_cancel(websocket: WebSocket) -> None:
    """Watch a loading/cold-starting client for cancel or disconnect."""
    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                return
            text = message.get("text")
            if not text:
                continue
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                continue
            kind = data.get("type")
            if kind == "stop":
                with suppress(Exception):
                    await websocket.send_json(
                        {
                            "type": "cancelled",
                            "message": "已取消启动。",
                            "queue_size": 0,
                        }
                    )
                    await websocket.close(code=1000)
                return
            if kind == "ping":
                with suppress(Exception):
                    await websocket.send_json({"type": "pong"})
            elif kind == "start":
                with suppress(Exception):
                    await websocket.send_json(
                        {"type": "error", "message": "会话正在加载中，请稍候。"}
                    )
    except Exception:  # noqa: BLE001
        return


async def _acquire_or_cancel(
    websocket: WebSocket,
    manager: BundleScheduler,
    bundle: str,
    timeout: float,
):
    """Wait for a bundle lease, cancelling it if the client disconnects/stops."""
    acquire_task = asyncio.create_task(manager.acquire(bundle, timeout=timeout))
    watch_task = asyncio.create_task(_watch_client_cancel(websocket))
    done, pending = await asyncio.wait(
        {acquire_task, watch_task}, return_when=asyncio.FIRST_COMPLETED
    )
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    if acquire_task in done:
        return acquire_task.result()
    # Client went away or cancelled while the bundle was loading/waiting.
    with suppress(BaseException):
        acquire_task.cancel()
        await acquire_task
    return None


@app.websocket("/ws/stream")
async def stream(websocket: WebSocket) -> None:
    manager: BundleScheduler = app.state.manager
    gates: dict[str, SessionGate] = app.state.gates
    support: Support = app.state.support
    specs: Mapping[str, BundleSpec] = app.state.specs
    quota: UserQuota = app.state.quota
    user = auth.websocket_user(websocket)
    quota_state: str | None = None

    if not auth.origin_allowed(websocket.headers):
        metrics.SESSION_STATUS.labels(status="rejected").inc()
        log.warning("websocket rejected: origin=%s", websocket.headers.get("origin"))
        await websocket.close(code=1008)
        return
    if not auth.websocket_authenticated(websocket):
        metrics.SESSION_STATUS.labels(status="unauthorized").inc()
        await websocket.close(code=1008)
        return
    await websocket.accept()

    bundle: str | None = None
    gate: SessionGate | None = None
    own_turn = False
    lease = None
    counted = False
    try:
        try:
            hello = await asyncio.wait_for(websocket.receive_json(), timeout=20.0)
        except (asyncio.TimeoutError, WebSocketDisconnect, ValueError):
            await websocket.close(code=1002)
            return
        if hello.get("type") != "start":
            await websocket.send_json({"type": "error", "message": "第一条消息必须是 start"})
            await websocket.close(code=1002)
            return
        mode = str(hello.get("mode") or "cascade").strip().lower()
        if mode not in ALL_MODES or not support.modes.get(mode):
            await websocket.send_json(
                {"type": "error", "message": f"当前多卡门户不支持该模式：{mode}"}
            )
            await websocket.close(code=1002)
            return
        bundle = MODE_TO_BUNDLE[mode]
        if app.state.shared_infra and specs[bundle].uses_infra:
            snapshot = await manager.snapshot()
            allowed = set(snapshot.get("allowed_gpus") or [])
            if app.state.infra_gpu not in allowed:
                metrics.SESSION_STATUS.labels(status="rejected").inc()
                await websocket.send_json(
                    {
                        "type": "error",
                        "message": (
                            "共享推理层所在 GPU 暂不可用（正在调度切换），请稍后重试。"
                        ),
                    }
                )
                await websocket.close(code=1013)
                return
        gate = gates[bundle]
        if quota.is_limited(user):
            quota_error = quota.check(user)
            if quota_error is not None:
                metrics.SESSION_STATUS.labels(status="rejected").inc()
                await websocket.send_json(
                    {"type": "error", "message": quota_error}
                )
                await websocket.close(code=1013)
                return
        outcome, ticket = gate.request_turn()
        if outcome == "full":
            await _sync_demand(manager, gates, bundle)
            metrics.SESSION_STATUS.labels(status="rejected").inc()
            await websocket.send_json(
                {
                    "type": "error",
                    "message": f"排队人数已达上限（{gate.max_waiters} 人），请稍后再试。",
                }
            )
            await websocket.close(code=1013)
            return
        if outcome in {"active", "queued"} and quota.is_limited(user):
            if not quota.reserve(user, outcome):
                if outcome == "queued" and ticket is not None:
                    gate.cancel_waiter(ticket)
                else:
                    gate.release()
                await _sync_demand(manager, gates, bundle)
                metrics.SESSION_STATUS.labels(status="rejected").inc()
                await websocket.send_json(
                    {"type": "error", "message": quota.check(user) or "已达到个人会话配额。"}
                )
                await websocket.close(code=1013)
                return
            quota_state = outcome
        await _sync_demand(manager, gates, bundle)
        if outcome == "queued":
            assert ticket is not None
            metrics.SESSION_STATUS.labels(status="queued").inc()
            log.info(
                "portal session queued mode=%s user=%s position=%s queue=%s",
                mode,
                user,
                ticket.position,
                gate.queue_length,
            )
            granted = await _wait_for_turn(
                websocket, gate, ticket, QUEUE_TIMEOUT_SECONDS
            )
            await _sync_demand(manager, gates, bundle)
            if not granted:
                return
            own_turn = True
            if quota_state == "queued":
                quota.promote(user)
                quota_state = "active"
            log.info("portal queued session granted mode=%s user=%s", mode, user)
        else:
            own_turn = True

        snapshot = await manager.snapshot()
        state = (
            (snapshot.get("bundles") or {}).get(bundle, {}).get("state")
            if isinstance(snapshot.get("bundles"), dict)
            else None
        )
        if state != "ready":
            with suppress(Exception):
                await websocket.send_json(
                    {
                        "type": "loading",
                        "message": (
                            f"正在加载{MODE_LABELS.get(mode, mode)}模型/等待可用 GPU，"
                            "首次约 10–40 秒，请稍候…"
                        ),
                    }
                )
        try:
            lease = await _acquire_or_cancel(
                websocket, manager, bundle, QUEUE_TIMEOUT_SECONDS
            )
        except (BundleTimeoutError, BundleStartError) as exc:
            log.warning("portal acquire failed mode=%s: %s", mode, exc)
            metrics.SESSION_STATUS.labels(status="rejected").inc()
            with suppress(Exception):
                await websocket.send_json({"type": "error", "message": str(exc)})
                await websocket.close(code=1013)
            return
        if lease is None:
            log.info("portal session cancelled while loading mode=%s", mode)
            return

        metrics.SESSION_STATUS.labels(status="started").inc()
        metrics.SESSIONS_ACTIVE.inc()
        counted = True
        log.info(
            "portal session start mode=%s bundle=%s gpu=%s tts=%s user=%s",
            mode,
            bundle,
            lease.gpu,
            bool(hello.get("tts", True)),
            user,
        )
        try:
            await _proxy_session(websocket, hello, specs[bundle])
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001
            log.warning("portal session proxy error mode=%s: %s", mode, exc)
            with suppress(Exception):
                await websocket.send_json(
                    {"type": "error", "message": "后端会话服务异常，请重新开始。"}
                )
                await websocket.close(code=1011)
        log.info("portal session end mode=%s user=%s", mode, user)
    finally:
        if lease is not None:
            await manager.release(lease)
        if own_turn and gate is not None:
            gate.release()
        if bundle is not None:
            with suppress(Exception):
                await _sync_demand(manager, gates, bundle)
        if counted:
            metrics.SESSIONS_ACTIVE.dec()
        if quota_state == "active":
            quota.release_active(user)
        elif quota_state == "queued":
            quota.release_queued(user)
        if gate is not None:
            metrics.QUEUE_DEPTH.set(sum(item.queue_length for item in gates.values()))


def main() -> None:
    import uvicorn

    host = os.environ.get("SIMUL_PORTAL_HOST", "127.0.0.1")
    port = int(os.environ.get("SIMUL_PORTAL_PORT", str(PORTAL_PORT)))
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()

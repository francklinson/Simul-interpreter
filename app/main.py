"""FastAPI gateway for the local simultaneous interpreter."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request, Response, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect

from . import auth, metrics
from .cosyvoice_catalog import (
    COSYVOICE_DIALECTS,
    cosyvoice_target_languages,
    parse_cosyvoice_target,
)
from .e2e_session import E2ESession
from .engine import AppEngine
from .gate import SessionGate, TurnTicket
from .languages import (
    DIALECT_NAMES,
    E2E_TARGET_CODES,
    E2E_TARGET_LANGUAGES,
    LANGUAGES,
    SIMUL_TARGET_CODES,
    SIMUL_TARGET_LANGUAGES,
    SOURCE_CODES,
    SOURCE_LANGUAGES,
    TARGET_CODES,
    TARGET_LANGUAGES,
    VOICES,
)
from .session import LiveSession, StartConfig
from .simul_session import SimulSession
from .stream_session import CascadeStreamSession
from .tts_text import TTSTextNormalizer

logging.basicConfig(
    level=os.environ.get("SIMUL_LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("simul.app")

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = Path(__file__).resolve().parent / "static"
MT_URL = os.environ.get("SIMUL_MT_URL", "http://127.0.0.1:8002").rstrip("/")
E2E_URL = os.environ.get("SIMUL_E2E_URL", "http://127.0.0.1:8000").rstrip("/")
SIMUL_URL = os.environ.get("SIMUL_SIMUL_URL", "ws://127.0.0.1:8766").strip()
COSYVOICE_URL = os.environ.get(
    "SIMUL_COSYVOICE_URL", "http://127.0.0.1:8095"
).rstrip("/")
COSYVOICE_HOME = Path(
    os.environ.get("SIMUL_COSYVOICE_HOME", str(Path.home() / "Audio" / "cascade-research"))
)
STREAM_ASR_URL = os.environ.get(
    "SIMUL_STREAM_ASR_URL", "http://127.0.0.1:8094"
).rstrip("/")
STREAM_ASR_MODEL = os.environ.get("SIMUL_STREAM_ASR_MODEL", "confucius-r2t2")
STREAM_ASR_HOME = Path(
    os.environ.get("SIMUL_STREAM_ASR_HOME", str(Path.home() / "Audio" / "cascade-research"))
)
AUDIOCPP_BIN = Path(
    os.environ.get(
        "SIMUL_AUDIOCPP_BIN",
        str(Path.home() / "Audio" / "audio.cpp" / "build" / "cuda-rel" / "bin" / "audiocpp_server"),
    )
)
STREAM_ASR_CONFIG = Path(
    os.environ.get(
        "SIMUL_STREAM_ASR_CONFIG",
        str(ROOT / "config" / "audiocpp-stream-asr.json"),
    )
)
VOICE_IDS = {voice["id"] for voice in VOICES}
TTS_BACKEND = os.environ.get("SIMUL_TTS_BACKEND", "python").strip().lower()
CASCADE_ENABLED = os.environ.get("SIMUL_SKIP_CASCADE", "0").strip().lower() not in {
    "1",
    "true",
    "yes",
    "on",
}
_PROFILE_ENV = os.environ.get("SIMUL_PROFILE", "").strip().lower()
if _PROFILE_ENV in {"cascade", "simul", "cosyvoice", "cascade-stream"}:
    PROFILE = _PROFILE_ENV
else:
    PROFILE = "cascade" if CASCADE_ENABLED else "simul"
MODE_PROFILE = {
    "cascade": "cascade",
    "e2e": "cascade",
    "simul": "simul",
    "cosyvoice": "cosyvoice",
    "cascade-stream": "cascade-stream",
}
MODE_SWITCH_SCRIPTS = {
    "cascade": "use_cascade_stack.sh",
    "e2e": "use_cascade_stack.sh",
    "simul": "use_simul_stack.sh",
    "cosyvoice": "use_cosyvoice_stack.sh",
    "cascade-stream": "use_stream_stack.sh",
}
SEAMLESS_HOME = Path.home() / "Audio" / "e2e-repro" / "seamless_streaming"
SIMUL_S2ST_HOME = Path.home() / "Audio" / "e2e-repro" / "simuls2st"
CASCADE_SUPPORTED = (ROOT / "models" / "Qwen3-ASR-1.7B").exists()
E2E_SUPPORTED = (SEAMLESS_HOME / ".venv" / "bin" / "uvicorn").exists()
SIMUL_SUPPORTED = (
    SIMUL_S2ST_HOME / "envs" / "inference" / "bin" / "python"
).exists() and (SIMUL_S2ST_HOME / "repo" / "demo" / "server.py").exists()
COSYVOICE_SUPPORTED = (
    (COSYVOICE_HOME / "weights" / "Fun-CosyVoice3-0.5B-2512" / "cosyvoice3.yaml").exists()
    and (COSYVOICE_HOME / "envs" / "cosyvoice" / "bin" / "python").exists()
    and (COSYVOICE_HOME / "repos" / "CosyVoice" / "cosyvoice" / "cli" / "cosyvoice.py").exists()
)
COSYVOICE_ENABLED = PROFILE == "cosyvoice" or TTS_BACKEND == "cosyvoice"
STREAM_SUPPORTED = (
    (STREAM_ASR_HOME / "weights" / "Confucius4-R2T2" / "model.safetensors").exists()
    and STREAM_ASR_CONFIG.exists()
    and AUDIOCPP_BIN.exists()
)
SUPPORTED_MODES = [
    mode
    for mode, supported in (
        ("cascade", CASCADE_SUPPORTED),
        ("e2e", E2E_SUPPORTED),
        ("simul", SIMUL_SUPPORTED),
        ("cosyvoice", COSYVOICE_SUPPORTED),
        ("cascade-stream", STREAM_SUPPORTED),
    )
    if supported
]
AUDIOCPP_URL = os.environ.get(
    "SIMUL_AUDIOCPP_URL", "http://127.0.0.1:8093"
).rstrip("/")
AUDIOCPP_MODEL = os.environ.get("SIMUL_AUDIOCPP_MODEL", "qwen3-tts-stream")
AUDIOCPP_ENABLED = TTS_BACKEND in {"audiocpp", "audio.cpp", "audio_cpp"}
AUDIOCPP_CLIENT_ENABLED = (
    PROFILE in {"cascade", "cascade-stream"} and AUDIOCPP_ENABLED
)
MT_GLOSSARY_FILE = os.environ.get("SIMUL_MT_GLOSSARY_FILE", "").strip()
TTS_LEXICON_FILE = os.environ.get("SIMUL_TTS_LEXICON_FILE", "").strip()
try:
    MT_CONTEXT_TURNS = int(os.environ.get("SIMUL_MT_CONTEXT_TURNS", "2") or 0)
except ValueError:
    MT_CONTEXT_TURNS = 0


class DisabledEngine:
    """Stand-in for the Simul-only profile where cascade ASR/TTS are not loaded."""

    ready = False
    tts_sample_rate = 24000
    device = "disabled"

    def info(self) -> dict[str, Any]:
        return {
            "ready": False,
            "device": "disabled",
            "asr": "disabled (Simul profile)",
            "tts": "disabled (Simul profile)",
            "tts_sample_rate": self.tts_sample_rate,
            "load_seconds": {},
        }

    def transcribe(self, *args: Any, **kwargs: Any) -> tuple[str, str | None, str | None]:
        raise RuntimeError("cascade ASR is disabled in the Simul profile")

    def synthesize(self, *args: Any, **kwargs: Any) -> bytes:
        raise RuntimeError("cascade TTS is disabled in the Simul profile")

VAD_PROFILES = {
    "fast": {"min_silence_ms": 400, "max_speech_ms": 5500, "min_speech_ms": 300},
    "balanced": {"min_silence_ms": 550, "max_speech_ms": 5500, "min_speech_ms": 300},
    "accurate": {"min_silence_ms": 700, "max_speech_ms": 8000, "min_speech_ms": 300},
}
SWITCH_TIMEOUT_SECONDS = max(
    0.0, float(os.environ.get("SIMUL_SWITCH_TIMEOUT_SECONDS", "30") or 30)
)
QUEUE_MAX = max(0, int(os.environ.get("SIMUL_QUEUE_MAX", "8") or 8))
QUEUE_TIMEOUT_SECONDS = max(
    1.0, float(os.environ.get("SIMUL_QUEUE_TIMEOUT_SECONDS", "900") or 900)
)
MAX_SESSION_SECONDS = max(
    0.0, float(os.environ.get("SIMUL_MAX_SESSION_SECONDS", "0") or 0)
)
VAD_PROFILE = os.environ.get("SIMUL_VAD_PROFILE", "fast").strip().lower()
if VAD_PROFILE not in VAD_PROFILES:
    VAD_PROFILE = "fast"
VAD_SETTINGS = VAD_PROFILES[VAD_PROFILE]


async def mt_health(client: httpx.AsyncClient) -> dict[str, Any]:
    try:
        response = await client.get("/health", timeout=2.0)
        response.raise_for_status()
        return response.json()
    except Exception as exc:  # noqa: BLE001
        return {"ready": False, "error": str(exc)}


async def audiocpp_health(client: httpx.AsyncClient | None) -> dict[str, Any]:
    if client is None:
        return {"ready": False, "error": "audio.cpp backend is disabled"}
    try:
        response = await client.get("/health", timeout=1.5)
        response.raise_for_status()
        data = response.json()
        return {"ready": data.get("status") == "ok", **data}
    except Exception as exc:  # noqa: BLE001
        return {"ready": False, "error": str(exc)}


async def stream_asr_health() -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(
            base_url=STREAM_ASR_URL, timeout=httpx.Timeout(1.5, connect=0.5)
        ) as client:
            response = await client.get("/health")
            response.raise_for_status()
            data = response.json()
            return {
                **data,
                "ready": data.get("status") == "ok" or bool(data.get("ready")),
                "model": data.get("model") or STREAM_ASR_MODEL,
            }
    except Exception as exc:  # noqa: BLE001
        return {"ready": False, "error": str(exc)}


async def stream_available() -> bool:
    """Return whether the streaming cascade services are ready."""
    if PROFILE != "cascade-stream":
        return False
    return await mode_available("cascade-stream")


async def cosyvoice_health(client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    try:
        if client is not None:
            response = await client.get("/health", timeout=1.5)
        else:
            async with httpx.AsyncClient(
                base_url=COSYVOICE_URL, timeout=httpx.Timeout(1.5, connect=0.5)
            ) as temp:
                response = await temp.get("/health")
        response.raise_for_status()
        data = response.json()
        return {"ready": bool(data.get("ready")), **data}
    except Exception as exc:  # noqa: BLE001
        return {"ready": False, "error": str(exc)}


async def cosyvoice_available() -> bool:
    """Return whether the optional CosyVoice3 TTS service is ready."""
    client = getattr(app.state, "cosyvoice_client", None)
    health = await cosyvoice_health(client)
    return bool(health.get("ready"))


async def e2e_available() -> bool:
    """Return whether the local SeamlessStreaming service answers."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(1.0, connect=0.5)) as client:
            response = await client.get(f"{E2E_URL}/")
            return response.status_code == 200
    except Exception:  # noqa: BLE001
        return False


async def simul_available() -> bool:
    """Check whether the SimulS2ST-Omni WebSocket server is listening."""
    parsed = urlparse(SIMUL_URL)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "wss" else 80)
    # A plain TCP connect/close is logged as an invalid WebSocket handshake
    # by the websockets server.  Check the listening socket with ss for the
    # local default instead; fall back to a TCP probe for remote endpoints.
    if host in {"127.0.0.1", "localhost", "::1"} and shutil.which("ss"):
        try:
            result = await asyncio.to_thread(
                subprocess.run,
                ["ss", "-H", "-ltn"],
                capture_output=True,
                text=True,
                timeout=2.0,
            )
            if result.returncode == 0:
                return any(f":{port}" in line for line in result.stdout.splitlines())
        except Exception:  # noqa: BLE001
            pass
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=1.0
        )
        writer.close()
        with suppress(Exception):
            await writer.wait_closed()
        return True
    except Exception:  # noqa: BLE001
        return False


async def mode_available(mode: str, *, tts_required: bool = True) -> bool:
    """Return whether the current service profile can start ``mode`` now.

    A profile only counts the modes it was started for; the other modes
    require a profile switch even if their service happens to be reachable.
    For modes whose TTS is optional (CosyVoice / cascade-stream), passing
    ``tts_required=False`` allows subtitle-only sessions even when the TTS
    service is down.
    """
    if mode == "cascade":
        if PROFILE != "cascade" or not app.state.engine.ready:
            return False
        mt = await mt_health(app.state.mt_client)
        return bool(mt.get("ready"))
    if mode == "e2e":
        return PROFILE == "cascade" and await e2e_available()
    if mode == "simul":
        return PROFILE == "simul" and await simul_available()
    if mode == "cosyvoice":
        if PROFILE != "cosyvoice" or not app.state.engine.ready:
            return False
        mt = await mt_health(app.state.mt_client)
        if not mt.get("ready"):
            return False
        if tts_required and not await cosyvoice_available():
            return False
        return True
    if mode == "cascade-stream":
        if PROFILE != "cascade-stream":
            return False
        mt = await mt_health(app.state.mt_client)
        asr = await stream_asr_health()
        if not (mt.get("ready") and asr.get("ready")):
            return False
        if tts_required:
            tts = await audiocpp_health(app.state.audiocpp_client)
            if not tts.get("ready"):
                return False
        return True
    return False


async def warmup_audiocpp(client: httpx.AsyncClient, model: str) -> None:
    """Warm CUDA graphs and catch service-start order issues."""
    for _ in range(120):
        health = await audiocpp_health(client)
        if health.get("ready"):
            break
        await asyncio.sleep(1.0)
    else:
        log.warning("audio.cpp service did not become ready within 120s")
        return
    try:
        response = await client.post(
            "/v1/audio/speech",
            json={
                "model": model,
                "input": "你好，这是一次预热。",
                "voice": "Vivian",
                "language": "zh",
            },
            timeout=120.0,
        )
        if response.status_code >= 200 and response.status_code < 300:
            log.info("audio.cpp TTS warmup completed")
            streaming_payload = {
                "model": model,
                "input": "你好，这是一次预热。",
                "voice": "Vivian",
                "language": "zh",
                "stream": True,
                "stream_format": "sse",
                "response_format": "pcm",
            }
            async with client.stream(
                "POST",
                "/v1/audio/speech",
                json=streaming_payload,
                headers={"Accept": "text/event-stream"},
                timeout=120.0,
            ) as stream_response:
                if 200 <= stream_response.status_code < 300:
                    async for _ in stream_response.aiter_lines():
                        pass
                    log.info("audio.cpp streaming TTS warmup completed")
                else:
                    body = await stream_response.aread()
                    log.warning(
                        "audio.cpp streaming warmup returned HTTP %s: %s",
                        stream_response.status_code,
                        body[:300],
                    )
        else:
            log.warning(
                "audio.cpp TTS warmup returned HTTP %s: %s",
                response.status_code,
                response.text[:300],
            )
    except Exception:  # noqa: BLE001
        log.exception("audio.cpp TTS warmup failed")


async def poll_gpu_metrics(interval_s: float = 5.0) -> None:
    """Keep GPU memory/utilization gauges fresh without blocking the event loop."""
    warned = False
    while True:
        try:
            result = await asyncio.to_thread(
                subprocess.run,
                [
                    "nvidia-smi",
                    "--query-gpu=memory.used,memory.total,utilization.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            if result.returncode == 0 and result.stdout.strip():
                first = result.stdout.strip().splitlines()[0]
                used, total, utilization = (
                    float(value.strip()) for value in first.split(",")[:3]
                )
                metrics.GPU_MEMORY_USED_MIB.set(used)
                metrics.GPU_MEMORY_TOTAL_MIB.set(total)
                metrics.GPU_UTILIZATION_PERCENT.set(utilization)
            elif not warned:
                log.warning(
                    "GPU metrics poll failed: %s",
                    (result.stderr or result.stdout).strip()[:300],
                )
                warned = True
        except Exception as exc:  # noqa: BLE001
            if not warned:
                log.warning("GPU metrics unavailable: %s", exc)
                warned = True
        await asyncio.sleep(interval_s)


async def warmup_pipeline(engine: AppEngine, mt_client: httpx.AsyncClient) -> None:
    """Warm the first ASR / MT inference so the first utterance is not slower."""
    try:
        await asyncio.to_thread(
            engine.transcribe,
            np.zeros(16000, dtype=np.float32),
            "auto",
        )
        log.info("ASR warmup completed")
    except Exception:  # noqa: BLE001
        log.exception("ASR warmup failed")
    for _ in range(120):
        health = await mt_health(mt_client)
        if health.get("ready"):
            break
        await asyncio.sleep(1.0)
    else:
        log.warning("MT service did not become ready within 120s")
        return
    try:
        response = await mt_client.post(
            "/translate",
            json={"text": "你好。", "source_lang": "zh", "target_lang": "en"},
            timeout=120.0,
        )
        if 200 <= response.status_code < 300:
            log.info("MT warmup completed")
        else:
            log.warning(
                "MT warmup returned HTTP %s: %s",
                response.status_code,
                response.text[:300],
            )
    except Exception:  # noqa: BLE001
        log.exception("MT warmup failed")


def load_glossary(path: str) -> list[dict[str, str]]:
    if not path:
        return []
    try:
        raw = json.loads(Path(path).read_text())
        if isinstance(raw, dict):
            terms = [{"source": str(k), "target": str(v)} for k, v in raw.items()]
        elif isinstance(raw, list):
            terms = [
                {"source": str(item["source"]), "target": str(item["target"])}
                for item in raw
                if isinstance(item, dict) and "source" in item and "target" in item
            ]
        else:
            raise ValueError("glossary must be a JSON object or list of {source,target}")
        terms = [term for term in terms if term["source"].strip() and term["target"].strip()]
        return terms[:50]
    except Exception as exc:  # noqa: BLE001
        log.warning("could not load glossary %s: %s", path, exc)
        return []


@asynccontextmanager
async def lifespan(app: FastAPI):
    if CASCADE_ENABLED:
        log.info(
            "starting local interpreter; backend=%s loading ASR and Python TTS...",
            TTS_BACKEND,
        )
        engine: Any = AppEngine()
        await asyncio.to_thread(engine.load)
    else:
        log.info(
            "starting SimulS2ST-only gateway; cascade ASR/TTS disabled "
            "(SIMUL_SKIP_CASCADE=1)"
        )
        engine = DisabledEngine()
    app.state.engine = engine
    app.state.mt_client = httpx.AsyncClient(
        base_url=MT_URL,
        timeout=httpx.Timeout(120.0, connect=3.0),
    )
    app.state.audiocpp_client = (
        httpx.AsyncClient(
            base_url=AUDIOCPP_URL,
            timeout=httpx.Timeout(120.0, connect=2.0),
        )
        if AUDIOCPP_CLIENT_ENABLED
        else None
    )
    app.state.audiocpp_model = AUDIOCPP_MODEL
    app.state.cosyvoice_client = (
        httpx.AsyncClient(
            base_url=COSYVOICE_URL,
            timeout=httpx.Timeout(180.0, connect=2.0),
        )
        if COSYVOICE_ENABLED
        else None
    )
    if PROFILE == "cascade-stream":
        app.state.tts_backend = "audiocpp" if AUDIOCPP_ENABLED else "disabled"
    elif not CASCADE_ENABLED:
        app.state.tts_backend = "disabled"
    elif PROFILE == "cosyvoice":
        app.state.tts_backend = "cosyvoice"
    else:
        app.state.tts_backend = "audiocpp" if AUDIOCPP_ENABLED else "python"
    app.state.mt_glossary = load_glossary(MT_GLOSSARY_FILE)
    app.state.mt_context_turns = max(0, MT_CONTEXT_TURNS)
    try:
        app.state.tts_normalizer = TTSTextNormalizer.from_file(TTS_LEXICON_FILE)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not load TTS lexicon %s: %s", TTS_LEXICON_FILE, exc)
        app.state.tts_normalizer = TTSTextNormalizer()
    if app.state.mt_glossary:
        log.info("loaded %d glossary terms", len(app.state.mt_glossary))
    if TTS_LEXICON_FILE:
        log.info("loaded TTS lexicon for %s", ", ".join(app.state.tts_normalizer.lexicon) or "none")
    app.state.session_gate = SessionGate(
        switch_timeout_seconds=SWITCH_TIMEOUT_SECONDS,
        max_waiters=QUEUE_MAX,
    )
    warmup_task = (
        asyncio.create_task(warmup_audiocpp(app.state.audiocpp_client, AUDIOCPP_MODEL))
        if app.state.audiocpp_client is not None
        else None
    )
    pipeline_warmup_task = (
        asyncio.create_task(warmup_pipeline(engine, app.state.mt_client))
        if CASCADE_ENABLED
        else None
    )
    gpu_metrics_task = asyncio.create_task(poll_gpu_metrics())
    log.info("gateway ready: %s", engine.info())
    yield
    for task in (warmup_task, pipeline_warmup_task, gpu_metrics_task):
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    if app.state.audiocpp_client is not None:
        await app.state.audiocpp_client.aclose()
    if app.state.cosyvoice_client is not None:
        await app.state.cosyvoice_client.aclose()
    await app.state.mt_client.aclose()


app = FastAPI(title="本地同声传译", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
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
    mt = await mt_health(app.state.mt_client)
    audiocpp = await audiocpp_health(app.state.audiocpp_client)
    cosyvoice = await cosyvoice_health(app.state.cosyvoice_client)
    stream_asr = await stream_asr_health()
    simul = bool(PROFILE == "simul" and await simul_available())
    cascade_ready = bool(
        PROFILE == "cascade" and app.state.engine.ready and mt.get("ready")
    )
    cosyvoice_ready = bool(
        PROFILE == "cosyvoice"
        and app.state.engine.ready
        and mt.get("ready")
        and cosyvoice.get("ready")
    )
    stream_ready = bool(
        PROFILE == "cascade-stream"
        and mt.get("ready")
        and audiocpp.get("ready")
        and stream_asr.get("ready")
    )
    ready = bool(cascade_ready or simul or cosyvoice_ready or stream_ready)
    degraded = bool(
        ready
        and PROFILE == "cascade"
        and app.state.audiocpp_client is not None
        and not audiocpp.get("ready")
    )
    return {
        "ok": bool(app.state.engine.ready or simul or cosyvoice_ready or stream_ready),
        "live": True,
        "ready": ready,
        "cascade_ready": cascade_ready,
        "cosyvoice_ready": cosyvoice_ready,
        "cascade_stream_ready": stream_ready,
        "simul": simul,
        "degraded": degraded,
        "queue": {
            "waiting": app.state.session_gate.queue_length,
            "max": app.state.session_gate.max_waiters,
            "timeout_seconds": int(QUEUE_TIMEOUT_SECONDS),
            "max_session_seconds": int(MAX_SESSION_SECONDS),
        },
        "asr": app.state.engine.info(),
        "mt": mt,
        "tts_backend": app.state.tts_backend,
        "audiocpp": audiocpp,
        "cosyvoice": cosyvoice,
        "stream_asr": stream_asr,
    }


@app.get("/api/ready")
async def ready() -> JSONResponse:
    payload = await health()
    return JSONResponse(
        status_code=200 if payload["ready"] else 503,
        content=payload,
    )


@app.get("/metrics")
async def prometheus_metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/api/config")
async def config() -> dict[str, Any]:
    mt = await mt_health(app.state.mt_client)
    audiocpp = await audiocpp_health(app.state.audiocpp_client)
    cosyvoice = await cosyvoice_health(app.state.cosyvoice_client)
    stream_asr = await stream_asr_health()
    engine = app.state.engine
    e2e_avail = bool(PROFILE == "cascade" and await e2e_available())
    simul_avail = bool(PROFILE == "simul" and await simul_available())
    cascade_avail = bool(
        PROFILE == "cascade" and engine.ready and mt.get("ready")
    )
    cosyvoice_avail = bool(
        PROFILE == "cosyvoice"
        and engine.ready
        and mt.get("ready")
        and cosyvoice.get("ready")
    )
    stream_avail = bool(
        PROFILE == "cascade-stream"
        and mt.get("ready")
        and audiocpp.get("ready")
        and stream_asr.get("ready")
    )
    cosyvoice_no_tts = bool(
        PROFILE == "cosyvoice" and engine.ready and mt.get("ready")
    )
    stream_no_tts = bool(
        PROFILE == "cascade-stream" and mt.get("ready") and stream_asr.get("ready")
    )
    return {
        "source_languages": SOURCE_LANGUAGES,
        "target_languages": TARGET_LANGUAGES,
        "voices": VOICES,
        "dialects": DIALECT_NAMES,
        "engine": engine.info(),
        "profile": PROFILE,
        "supported_modes": SUPPORTED_MODES,
        "modes": {
            "cascade": {
                "supported": CASCADE_SUPPORTED,
                "available": cascade_avail,
                "available_without_tts": cascade_avail,
            },
            "e2e": {
                "supported": E2E_SUPPORTED,
                "available": e2e_avail,
                "available_without_tts": e2e_avail,
            },
            "simul": {
                "supported": SIMUL_SUPPORTED,
                "available": simul_avail,
                "available_without_tts": simul_avail,
            },
            "cosyvoice": {
                "supported": COSYVOICE_SUPPORTED,
                "available": cosyvoice_avail,
                "available_without_tts": cosyvoice_no_tts,
            },
            "cascade-stream": {
                "supported": STREAM_SUPPORTED,
                "available": stream_avail,
                "available_without_tts": stream_no_tts,
            },
        },
        "cascade": {
            "enabled": CASCADE_ENABLED,
            "supported": CASCADE_SUPPORTED,
            "available": cascade_avail,
        },
        "mt": mt,
        "tts_backend": app.state.tts_backend,
        "audiocpp": audiocpp,
        "cascade_stream": {
            "available": stream_avail,
            "available_without_tts": stream_no_tts,
            "supported": STREAM_SUPPORTED,
            "label": "Confucius4-R2T2 streaming cascade",
            "target_languages": TARGET_LANGUAGES,
            "source_languages": SOURCE_LANGUAGES,
            "asr": stream_asr,
        },
        "cosyvoice": {
            "available": cosyvoice_avail,
            "available_without_tts": cosyvoice_no_tts,
            "supported": COSYVOICE_SUPPORTED,
            "label": "CosyVoice3",
            "target_languages": cosyvoice_target_languages(),
            "dialects": COSYVOICE_DIALECTS,
            "clone_supported": True,
            "default_prompt": "bundled zero_shot_prompt.wav",
            "service": cosyvoice,
        },
        "e2e": {
            "available": e2e_avail,
            "supported": E2E_SUPPORTED,
            "label": "SeamlessStreaming",
            "target_languages": E2E_TARGET_LANGUAGES,
        },
        "simul": {
            "available": simul_avail,
            "supported": SIMUL_SUPPORTED,
            "label": "SimulS2ST-Omni",
            "target_languages": SIMUL_TARGET_LANGUAGES,
        },
        "sample_rate": 16000,
        "limits": {
            "profile": VAD_PROFILE,
            "min_speech_ms": VAD_SETTINGS["min_speech_ms"],
            "max_speech_ms": VAD_SETTINGS["max_speech_ms"],
            "silence_ms": VAD_SETTINGS["min_silence_ms"],
        },
    }


@app.post("/api/mode")
async def switch_mode(request: Request) -> JSONResponse:
    """Switch the active service profile and release the old stack's models.

    Cascade and Seamless share the cascade profile; SimulS2ST has its own
    profile on the same 8765 gateway.  A cross-profile switch is executed by
    the existing ``use_*_stack.sh`` scripts in a transient systemd user unit so
    that it survives the gateway process being stopped.  The browser polls
    ``/api/config`` and reloads when the target profile is ready.
    """
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="invalid mode request")
    mode = str(payload.get("mode") or "").strip().lower() if isinstance(payload, dict) else ""
    if mode not in MODE_PROFILE or mode not in SUPPORTED_MODES:
        raise HTTPException(status_code=400, detail=f"不支持的翻译模式：{mode or 'empty'}")
    gate: SessionGate = app.state.session_gate
    if not gate.begin_switch():
        if gate.locked or gate.has_waiters:
            return JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "detail": "当前有同传会话或排队用户；请等待全部结束后再切换模式。",
                },
            )
        return JSONResponse(
            status_code=409,
            content={"ok": False, "detail": "模式正在切换中，请稍候。"},
        )
    try:
        if await mode_available(mode):
            gate.end_switch()
            return JSONResponse(
                {
                    "ok": True,
                    "switched": False,
                    "profile": PROFILE,
                    "mode": mode,
                }
            )
        systemd_run = shutil.which("systemd-run")
        script = ROOT / "scripts" / MODE_SWITCH_SCRIPTS[mode]
        if not systemd_run or not script.exists():
            gate.end_switch()
            return JSONResponse(
                status_code=503,
                content={"ok": False, "detail": f"无法启动模式切换脚本：{script}"},
            )
        unit = f"simul-mode-switch-{int(time.time() * 1000)}"
        cmd = [
            systemd_run,
            "--user",
            "--collect",
            "--quiet",
            "--unit",
            unit,
            f"--setenv=PATH={os.environ.get('PATH', '/usr/local/bin:/usr/bin:/bin')}",
            f"--setenv=HOME={Path.home()}",
            "/bin/bash",
            str(script),
            "--enable",
        ]
        log.info("mode switch requested: mode=%s profile=%s unit=%s", mode, PROFILE, unit)
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        returncode = await process.wait()
        if returncode != 0:
            log.error("systemd-run failed for mode switch (rc=%s)", returncode)
            gate.end_switch()
            return JSONResponse(
                status_code=503,
                content={"ok": False, "detail": "无法启动模式切换任务。"},
            )
        # Leave the gate in "switching" state: this old gateway is about to be
        # stopped by the switch script and must not accept a new session.
        return JSONResponse(
            {
                "ok": True,
                "switched": True,
                "profile": PROFILE,
                "target_profile": MODE_PROFILE[mode],
                "mode": mode,
            }
        )
    except Exception:
        gate.end_switch()
        raise


@app.get("/api/preview")
async def preview(
    lang: str = Query(...),
    speaker: str | None = Query(default=None),
) -> Response:
    if not app.state.engine.ready:
        raise HTTPException(
            status_code=503,
            detail="当前为 SimulS2ST 专用网关，级联 ASR/TTS 模型未加载。",
        )
    if lang not in TARGET_CODES:
        raise HTTPException(status_code=404, detail=f"不支持的目标语言：{lang}")
    info = LANGUAGES[lang]
    if not info.preview_text:
        raise HTTPException(status_code=404, detail="该语言没有试听文本")
    if speaker is None:
        speaker = info.default_voice
    if speaker not in VOICE_IDS:
        raise HTTPException(status_code=400, detail=f"未知音色：{speaker}")
    wav: bytes | None = None
    backend = "python"
    if app.state.audiocpp_client is not None:
        try:
            response = await app.state.audiocpp_client.post(
                "/v1/audio/speech",
                json={
                    "model": app.state.audiocpp_model,
                    "input": info.preview_text,
                    "voice": speaker,
                    "language": lang,
                },
                timeout=120.0,
            )
            if response.status_code == 200:
                wav = response.content
                backend = "audiocpp"
            else:
                log.warning(
                    "audio.cpp preview failed: HTTP %s %s",
                    response.status_code,
                    response.text[:240],
                )
        except Exception:  # noqa: BLE001
            log.warning("audio.cpp preview unavailable; falling back to Python TTS")
    try:
        if wav is None:
            wav = await asyncio.to_thread(
                app.state.engine.synthesize, info.preview_text, lang, speaker
            )
            backend = "python"
    except Exception as exc:  # noqa: BLE001
        log.exception("preview synthesis failed")
        raise HTTPException(status_code=503, detail=f"语音合成失败：{exc}") from exc
    return Response(
        content=wav,
        media_type="audio/wav",
        headers={
            "Cache-Control": "no-store",
            "X-Simul-TTS-Backend": backend,
        },
    )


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
    """Wait for a queued user's turn while handling queue updates, stop and
    disconnects.  Returns True only when the active slot has been granted
    (ticket.event set); in that case the caller owns the slot and must release
    it.  A cancelled/timed-out waiter is removed from the queue here.
    """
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
                # Loop back to the deadline branch on the next iteration.
                continue
    finally:
        for task in (recv_task, event_task):
            if not task.done():
                task.cancel()
        for task in (recv_task, event_task):
            with suppress(BaseException):
                await task


async def _run_session(session: Any, websocket: WebSocket) -> None:
    """Run a session with an optional per-turn wall-clock cap."""
    if MAX_SESSION_SECONDS <= 0:
        await session.run()
        return
    try:
        await asyncio.wait_for(session.run(), timeout=MAX_SESSION_SECONDS)
    except asyncio.TimeoutError:
        log.warning(
            "session reached max duration %.0fs; ending turn",
            MAX_SESSION_SECONDS,
        )
        with suppress(Exception):
            await websocket.send_json(
                {
                    "type": "error",
                    "message": (
                        f"单次会话已达到 {int(MAX_SESSION_SECONDS)} 秒上限，已自动结束；"
                        "如需继续请重新开始。"
                    ),
                }
            )
        with suppress(Exception):
            await websocket.close(code=1000)


@app.websocket("/ws/stream")
async def stream(websocket: WebSocket) -> None:
    # Validate Origin and authentication before accepting the upgrade.  Browsers
    # cannot bypass this with a cross-site WebSocket handshake.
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
    gate: SessionGate = app.state.session_gate
    if gate.switching:
        metrics.SESSION_STATUS.labels(status="rejected").inc()
        await websocket.send_json(
            {"type": "error", "message": "模式正在切换中，请稍候再开始。"}
        )
        await websocket.close(code=1013)
        return
    engine: AppEngine = app.state.engine
    counted = False
    own_turn = False
    ticket: TurnTicket | None = None
    try:
        try:
            hello = await asyncio.wait_for(websocket.receive_json(), timeout=20.0)
        except (asyncio.TimeoutError, WebSocketDisconnect, ValidationError):
            await websocket.close(code=1002)
            return
        if hello.get("type") != "start":
            await websocket.send_json(
                {"type": "error", "message": "第一条消息必须是 start"}
            )
            await websocket.close(code=1002)
            return

        mode = str(hello.get("mode") or "cascade").strip().lower()
        if mode not in {"cascade", "e2e", "simul", "cosyvoice", "cascade-stream"}:
            await websocket.send_json(
                {"type": "error", "message": f"不支持的翻译模式：{mode}"}
            )
            await websocket.close(code=1002)
            return
        requested_tts = bool(hello.get("tts", True))
        if not await mode_available(mode, tts_required=requested_tts):
            await websocket.send_json(
                {
                    "type": "error",
                    "message": "当前服务栈不支持该模式或服务尚未就绪，请切换模式或稍候重试。",
                }
            )
            await websocket.close(code=1002)
            return

        outcome, ticket = gate.request_turn()
        if outcome == "switching":
            metrics.SESSION_STATUS.labels(status="rejected").inc()
            await websocket.send_json(
                {"type": "error", "message": "模式正在切换中，请稍候再开始。"}
            )
            await websocket.close(code=1013)
            return
        if outcome == "full":
            metrics.SESSION_STATUS.labels(status="rejected").inc()
            await websocket.send_json(
                {
                    "type": "error",
                    "message": (
                        f"排队人数已达上限（{gate.max_waiters} 人），请稍后再试。"
                    ),
                }
            )
            await websocket.close(code=1013)
            return
        if outcome == "queued":
            assert ticket is not None
            metrics.SESSION_STATUS.labels(status="queued").inc()
            log.info(
                "session queued position=%s queue=%s max=%s",
                ticket.position,
                gate.queue_length,
                gate.max_waiters,
            )
            granted = await _wait_for_turn(
                websocket, gate, ticket, QUEUE_TIMEOUT_SECONDS
            )
            metrics.QUEUE_DEPTH.set(gate.queue_length)
            if not granted:
                return
            own_turn = True
            if not await mode_available(mode, tts_required=requested_tts):
                await websocket.send_json(
                    {
                        "type": "error",
                        "message": "轮到时会话服务已不可用，请重新开始。",
                    }
                )
                await websocket.close(code=1002)
                return
            log.info(
                "queued session granted; remaining waiters=%s",
                gate.queue_length,
            )
        else:
            own_turn = True

        session: Any
        if mode == "e2e":
            if not await e2e_available():
                await websocket.send_json(
                    {
                        "type": "error",
                        "message": "SeamlessStreaming 服务未就绪；请先切换到可用的服务栈。",
                    }
                )
                await websocket.close(code=1002)
                return
            target_code = str(hello.get("target_lang") or "eng")
            if target_code not in E2E_TARGET_CODES:
                await websocket.send_json(
                    {"type": "error", "message": f"端到端模型不支持的目标语言：{target_code}"}
                )
                await websocket.close(code=1002)
                return
            session = E2ESession(websocket, target_code, E2E_URL)
            log.info("session start mode=e2e target=%s", target_code)
            metrics.SESSION_STATUS.labels(status="started").inc()
            metrics.SESSIONS_ACTIVE.inc()
            metrics.SESSION_TTS_MODE.labels(
                tts_mode="e2e",
                tts_enabled="true",
            ).inc()
            counted = True
            await _run_session(session, websocket)
            log.info("session end mode=e2e")
            return

        if mode == "simul":
            if not await simul_available():
                await websocket.send_json(
                    {
                        "type": "error",
                        "message": "SimulS2ST-Omni 服务未就绪；请先切换到可用的服务栈。",
                    }
                )
                await websocket.close(code=1002)
                return
            target_code = str(hello.get("target_lang") or "eng")
            if target_code not in SIMUL_TARGET_CODES:
                await websocket.send_json(
                    {
                        "type": "error",
                        "message": f"SimulS2ST-Omni 不支持的目标语言：{target_code}",
                    }
                )
                await websocket.close(code=1002)
                return
            session = SimulSession(
                websocket,
                target_code,
                SIMUL_URL,
                vad_settings=VAD_SETTINGS,
            )
            log.info(
                "session start mode=simul target=%s direction=%s",
                target_code,
                session.direction,
            )
            metrics.SESSION_STATUS.labels(status="started").inc()
            metrics.SESSIONS_ACTIVE.inc()
            metrics.SESSION_TTS_MODE.labels(
                tts_mode="simul",
                tts_enabled="true",
            ).inc()
            counted = True
            await _run_session(session, websocket)
            log.info("session end mode=simul")
            return

        if mode == "cosyvoice":
            if PROFILE != "cosyvoice" or not await mode_available(
                "cosyvoice", tts_required=requested_tts
            ):
                await websocket.send_json(
                    {
                        "type": "error",
                        "message": "CosyVoice3 方言/克隆服务未就绪；请先切换到该模式。",
                    }
                )
                await websocket.close(code=1002)
                return
            source_code = str(hello.get("source_lang") or "auto")
            raw_target = str(hello.get("target_lang") or "zh")
            dialect = str(hello.get("dialect") or "").strip().lower()
            clone_voice = bool(hello.get("clone_voice", False))
            try:
                mt_target, dialect_id = parse_cosyvoice_target(raw_target, dialect)
            except ValueError as exc:
                await websocket.send_json({"type": "error", "message": str(exc)})
                await websocket.close(code=1002)
                return
            if source_code != "auto" and source_code not in SOURCE_CODES:
                await websocket.send_json(
                    {"type": "error", "message": f"不支持的源语言：{source_code}"}
                )
                await websocket.close(code=1002)
                return
            if mt_target not in TARGET_CODES:
                await websocket.send_json(
                    {"type": "error", "message": f"不支持的目标语言：{raw_target}"}
                )
                await websocket.close(code=1002)
                return
            speaker = LANGUAGES[mt_target].default_voice or "Vivian"
            tts_enabled = bool(hello.get("tts", True))
            if tts_enabled and not await cosyvoice_available():
                await websocket.send_json(
                    {"type": "error", "message": "CosyVoice3 TTS 服务未就绪"}
                )
                await websocket.close(code=1002)
                return
            tts_mode = "cosyvoice" if tts_enabled else "python"
            config = StartConfig(
                source_code=source_code,
                target_code=mt_target,
                speaker=speaker,
                tts_enabled=tts_enabled,
                tts_mode=tts_mode,
                dialect=dialect_id,
                clone_voice=clone_voice,
                vad_min_silence_ms=VAD_SETTINGS["min_silence_ms"],
                vad_max_speech_ms=VAD_SETTINGS["max_speech_ms"],
                vad_min_speech_ms=VAD_SETTINGS["min_speech_ms"],
            )
            session = LiveSession(
                websocket,
                engine,
                app.state.mt_client,
                config,
                cosyvoice_client=app.state.cosyvoice_client,
                mt_glossary=app.state.mt_glossary,
                mt_context_turns=app.state.mt_context_turns,
                tts_normalizer=app.state.tts_normalizer,
            )
            log.info(
                "session start mode=cosyvoice source=%s target=%s dialect=%s clone=%s tts=%s",
                source_code,
                mt_target,
                dialect_id or "-",
                clone_voice,
                tts_enabled,
            )
            metrics.SESSION_STATUS.labels(status="started").inc()
            metrics.SESSIONS_ACTIVE.inc()
            metrics.SESSION_TTS_MODE.labels(
                tts_mode="cosyvoice" if tts_enabled else "disabled",
                tts_enabled=str(tts_enabled).lower(),
            ).inc()
            counted = True
            await _run_session(session, websocket)
            log.info("session end mode=cosyvoice")
            return

        if mode == "cascade-stream":
            if PROFILE != "cascade-stream" or not await mode_available(
                "cascade-stream", tts_required=requested_tts
            ):
                await websocket.send_json(
                    {
                        "type": "error",
                        "message": "流式级联服务未就绪；请先切换到该模式。",
                    }
                )
                await websocket.close(code=1002)
                return
            source_code = str(hello.get("source_lang") or "auto")
            target_code = str(hello.get("target_lang") or "en")
            if source_code != "auto" and source_code not in SOURCE_CODES:
                await websocket.send_json(
                    {"type": "error", "message": f"不支持的源语言：{source_code}"}
                )
                await websocket.close(code=1002)
                return
            if target_code not in TARGET_CODES:
                await websocket.send_json(
                    {"type": "error", "message": f"流式级联不支持的目标语言：{target_code}"}
                )
                await websocket.close(code=1002)
                return
            speaker = str(
                hello.get("speaker")
                or LANGUAGES[target_code].default_voice
                or "Ryan"
            )
            if speaker not in VOICE_IDS:
                await websocket.send_json(
                    {"type": "error", "message": f"未知音色：{speaker}"}
                )
                await websocket.close(code=1002)
                return
            tts_enabled = bool(hello.get("tts", True))
            config = StartConfig(
                source_code=source_code,
                target_code=target_code,
                speaker=speaker,
                tts_enabled=tts_enabled,
                tts_mode="stream" if tts_enabled else "python",
            )
            session = CascadeStreamSession(
                websocket,
                app.state.mt_client,
                config,
                asr_url=STREAM_ASR_URL,
                asr_model=STREAM_ASR_MODEL,
                tts_client=app.state.audiocpp_client if tts_enabled else None,
                tts_model=AUDIOCPP_MODEL if tts_enabled else None,
                mt_glossary=app.state.mt_glossary,
                mt_context_turns=app.state.mt_context_turns,
                tts_normalizer=app.state.tts_normalizer,
            )
            log.info(
                "session start mode=cascade-stream source=%s target=%s voice=%s tts=%s",
                source_code,
                target_code,
                speaker,
                tts_enabled,
            )
            metrics.SESSION_STATUS.labels(status="started").inc()
            metrics.SESSIONS_ACTIVE.inc()
            metrics.SESSION_TTS_MODE.labels(
                tts_mode="stream" if tts_enabled else "disabled",
                tts_enabled=str(tts_enabled).lower(),
            ).inc()
            counted = True
            await _run_session(session, websocket)
            log.info("session end mode=cascade-stream")
            return

        if not engine.ready:
            await websocket.send_json(
                {
                    "type": "error",
                    "message": "当前为 SimulS2ST 专用网关，级联 ASR/MT/TTS 模型未加载。",
                }
            )
            await websocket.close(code=1002)
            return

        source_code = str(hello.get("source_lang") or "auto")
        target_code = str(hello.get("target_lang") or "en")
        if source_code != "auto" and source_code not in SOURCE_CODES:
            await websocket.send_json(
                {"type": "error", "message": f"不支持的源语言：{source_code}"}
            )
            await websocket.close(code=1002)
            return
        if target_code not in TARGET_CODES:
            await websocket.send_json(
                {"type": "error", "message": f"不支持的目标语言：{target_code}"}
            )
            await websocket.close(code=1002)
            return
        speaker = str(
            hello.get("speaker")
            or LANGUAGES[target_code].default_voice
            or "Vivian"
        )
        if speaker not in VOICE_IDS:
            await websocket.send_json(
                {"type": "error", "message": f"未知音色：{speaker}"}
            )
            await websocket.close(code=1002)
            return
        tts_enabled = bool(hello.get("tts", True))
        stream_audio = bool(hello.get("stream_audio", False))

        tts_mode = "python"
        if tts_enabled and app.state.audiocpp_client is not None:
            tts_health = await audiocpp_health(app.state.audiocpp_client)
            if tts_health.get("ready"):
                tts_mode = "stream" if stream_audio else "audiocpp"

        config = StartConfig(
            source_code=source_code,
            target_code=target_code,
            speaker=speaker,
            tts_enabled=tts_enabled,
            tts_mode=tts_mode,
            vad_min_silence_ms=VAD_SETTINGS["min_silence_ms"],
            vad_max_speech_ms=VAD_SETTINGS["max_speech_ms"],
            vad_min_speech_ms=VAD_SETTINGS["min_speech_ms"],
        )
        session = LiveSession(
            websocket,
            engine,
            app.state.mt_client,
            config,
            tts_client=(
                app.state.audiocpp_client if tts_mode != "python" else None
            ),
            tts_model=app.state.audiocpp_model if tts_mode != "python" else None,
            mt_glossary=app.state.mt_glossary,
            mt_context_turns=app.state.mt_context_turns,
            tts_normalizer=app.state.tts_normalizer,
        )
        log.info(
            "session start source=%s target=%s voice=%s tts=%s tts_mode=%s "
            "stream_capable=%s",
            source_code,
            target_code,
            speaker,
            tts_enabled,
            tts_mode,
            stream_audio,
        )
        metrics.SESSION_STATUS.labels(status="started").inc()
        metrics.SESSIONS_ACTIVE.inc()
        metrics.SESSION_TTS_MODE.labels(
            tts_mode=tts_mode,
            tts_enabled=str(tts_enabled).lower(),
        ).inc()
        counted = True
        await _run_session(session, websocket)
        log.info("session end")
    except WebSocketDisconnect:
        log.info("session disconnected")
    except Exception as exc:  # noqa: BLE001
        metrics.ERRORS_TOTAL.labels(stage="session").inc()
        log.exception("websocket session failed")
        try:
            await websocket.send_json(
                {"type": "error", "message": f"服务内部错误：{exc}"}
            )
        except Exception:  # noqa: BLE001
            pass
    finally:
        if counted:
            metrics.SESSIONS_ACTIVE.dec()
            metrics.SESSION_STATUS.labels(status="finished").inc()
        if own_turn:
            promoted = gate.release()
            metrics.QUEUE_DEPTH.set(gate.queue_length)
            if promoted is not None:
                log.info(
                    "queue promoted next waiter; remaining waiters=%s",
                    gate.queue_length,
                )
        elif ticket is not None:
            if gate.cancel_waiter(ticket):
                metrics.QUEUE_DEPTH.set(gate.queue_length)
        try:
            await websocket.close()
        except Exception:  # noqa: BLE001
            pass


def main() -> None:
    import uvicorn

    host = os.environ.get("SIMUL_HOST", "127.0.0.1")
    port = int(os.environ.get("SIMUL_PORT", "8765"))
    if host not in {"127.0.0.1", "localhost", "::1"} and not auth.enabled():
        log.error(
            "refusing to bind SIMUL_HOST=%s without SIMUL_ACCESS_TOKEN; "
            "set a token in ~/.config/simul-interpreter.env",
            host,
        )
        raise SystemExit(2)
    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="info",
        ws_ping_interval=20,
        ws_ping_timeout=20,
    )


if __name__ == "__main__":
    main()

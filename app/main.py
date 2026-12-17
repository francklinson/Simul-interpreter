"""FastAPI gateway for the local simultaneous interpreter."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query, Response, WebSocket
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect

from .engine import AppEngine
from .languages import (
    DIALECT_NAMES,
    LANGUAGES,
    SOURCE_CODES,
    SOURCE_LANGUAGES,
    TARGET_CODES,
    TARGET_LANGUAGES,
    VOICES,
)
from .session import LiveSession, StartConfig

logging.basicConfig(
    level=os.environ.get("SIMUL_LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("simul.app")

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = Path(__file__).resolve().parent / "static"
MT_URL = os.environ.get("SIMUL_MT_URL", "http://127.0.0.1:8002").rstrip("/")
VOICE_IDS = {voice["id"] for voice in VOICES}


async def mt_health(client: httpx.AsyncClient) -> dict[str, Any]:
    try:
        response = await client.get("/health", timeout=2.0)
        response.raise_for_status()
        return response.json()
    except Exception as exc:  # noqa: BLE001
        return {"ready": False, "error": str(exc)}


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("starting local interpreter; loading ASR and TTS...")
    engine = AppEngine()
    await asyncio.to_thread(engine.load)
    app.state.engine = engine
    app.state.mt_client = httpx.AsyncClient(
        base_url=MT_URL,
        timeout=httpx.Timeout(120.0, connect=3.0),
    )
    app.state.session_gate = asyncio.Lock()
    log.info("gateway ready: %s", engine.info())
    yield
    await app.state.mt_client.aclose()


app = FastAPI(title="本地同声传译", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


@app.get("/favicon.ico")
async def favicon() -> Response:
    return Response(status_code=204)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    mt = await mt_health(app.state.mt_client)
    return {
        "ok": bool(app.state.engine.ready),
        "asr": app.state.engine.info(),
        "mt": mt,
    }


@app.get("/api/config")
async def config() -> dict[str, Any]:
    mt = await mt_health(app.state.mt_client)
    engine = app.state.engine
    return {
        "source_languages": SOURCE_LANGUAGES,
        "target_languages": TARGET_LANGUAGES,
        "voices": VOICES,
        "dialects": DIALECT_NAMES,
        "engine": engine.info(),
        "mt": mt,
        "sample_rate": 16000,
        "limits": {
            "min_speech_ms": 300,
            "max_speech_ms": 5500,
            "silence_ms": 550,
        },
    }


@app.get("/api/preview")
async def preview(
    lang: str = Query(...),
    speaker: str | None = Query(default=None),
) -> Response:
    if lang not in TARGET_CODES:
        raise HTTPException(status_code=404, detail=f"不支持的目标语言：{lang}")
    info = LANGUAGES[lang]
    if not info.preview_text:
        raise HTTPException(status_code=404, detail="该语言没有试听文本")
    if speaker is None:
        speaker = info.default_voice
    if speaker not in VOICE_IDS:
        raise HTTPException(status_code=400, detail=f"未知音色：{speaker}")
    try:
        wav = await asyncio.to_thread(
            app.state.engine.synthesize, info.preview_text, lang, speaker
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("preview synthesis failed")
        raise HTTPException(status_code=503, detail=f"语音合成失败：{exc}") from exc
    return Response(
        content=wav,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store"},
    )


@app.websocket("/ws/stream")
async def stream(websocket: WebSocket) -> None:
    await websocket.accept()
    gate: asyncio.Lock = app.state.session_gate
    if gate.locked():
        await websocket.send_json(
            {
                "type": "error",
                "message": "已有一个同传会话正在进行。请先停止另一个标签页中的会话。",
            }
        )
        await websocket.close(code=1013)
        return
    await gate.acquire()
    engine: AppEngine = app.state.engine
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
        speaker = hello.get("speaker") or LANGUAGES[target_code].default_voice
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
        )
        session = LiveSession(
            websocket,
            engine,
            app.state.mt_client,
            config,
        )
        log.info(
            "session start source=%s target=%s voice=%s tts=%s",
            source_code, target_code, speaker, tts_enabled,
        )
        await session.run()
        log.info("session end")
    except WebSocketDisconnect:
        log.info("session disconnected")
    except Exception as exc:  # noqa: BLE001
        log.exception("websocket session failed")
        try:
            await websocket.send_json(
                {"type": "error", "message": f"服务内部错误：{exc}"}
            )
        except Exception:  # noqa: BLE001
            pass
    finally:
        gate.release()
        try:
            await websocket.close()
        except Exception:  # noqa: BLE001
            pass


def main() -> None:
    import uvicorn

    host = os.environ.get("SIMUL_HOST", "127.0.0.1")
    port = int(os.environ.get("SIMUL_PORT", "8765"))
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

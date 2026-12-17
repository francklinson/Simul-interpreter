"""Per-connection streaming speech pipeline."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import httpx
import numpy as np
from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect

from .engine import AppEngine, SAMPLE_RATE
from .languages import LANGUAGES
from .vad import StreamingVad

log = logging.getLogger("simul.session")


@dataclass
class StartConfig:
    source_code: str
    target_code: str
    speaker: str
    tts_enabled: bool


@dataclass
class Segment:
    id: int
    audio: np.ndarray
    duration_s: float


class LiveSession:
    def __init__(
        self,
        websocket: WebSocket,
        engine: AppEngine,
        mt_client: httpx.AsyncClient,
        config: StartConfig,
    ) -> None:
        self.ws = websocket
        self.engine = engine
        self.mt = mt_client
        self.config = config
        self.vad = StreamingVad()
        self.queue: asyncio.Queue[Segment | None] = asyncio.Queue()
        self._send_lock = asyncio.Lock()
        self._closed = False
        self._worker_task: asyncio.Task[None] | None = None
        self._next_id = 0

    async def _send(self, payload: dict[str, Any]) -> bool:
        if self._closed:
            return False
        async with self._send_lock:
            try:
                await self.ws.send_json(payload)
                return True
            except Exception:  # noqa: BLE001 - client may have gone away
                self._closed = True
                return False

    async def _status(self, stage: str, message: str) -> None:
        await self._send(
            {"type": "status", "stage": stage, "message": message}
        )

    async def _worker(self) -> None:
        while True:
            item = await self.queue.get()
            if item is None:
                self.queue.task_done()
                break
            try:
                await self._process(item)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - report and keep the session alive
                log.exception("segment %s failed", item.id)
                await self._send(
                    {
                        "type": "error",
                        "id": item.id,
                        "message": f"处理失败：{exc}",
                    }
                )
            finally:
                self.queue.task_done()
            if self.queue.empty():
                await self._status("listening", "正在聆听…")

    async def _translate(
        self, text: str, source_code: str, target_code: str
    ) -> tuple[str, float]:
        started = time.perf_counter()
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                response = await self.mt.post(
                    "/translate",
                    json={
                        "text": text,
                        "source_lang": source_code,
                        "target_lang": target_code,
                    },
                    timeout=120.0,
                )
                if response.status_code >= 400:
                    detail = response.text
                    with suppress(Exception):
                        detail = response.json().get("detail", detail)
                    raise RuntimeError(f"翻译服务错误：{detail}")
                data = response.json()
                return str(data["text"]), (time.perf_counter() - started) * 1000.0
            except (httpx.ConnectError, httpx.ReadTimeout) as exc:
                last_error = exc
                if attempt == 0:
                    await asyncio.sleep(0.6)
                    continue
                raise
        raise RuntimeError(f"翻译服务不可用：{last_error}")

    async def _process(self, item: Segment) -> None:
        t0 = time.perf_counter()
        target_code = self.config.target_code
        source_code = self.config.source_code

        await self._status("recognizing", "正在识别…")
        asr_started = time.perf_counter()
        source_text, reported_language, detected_code = await asyncio.to_thread(
            self.engine.transcribe, item.audio, source_code
        )
        asr_ms = (time.perf_counter() - asr_started) * 1000.0
        if not source_text:
            log.info("segment %s: empty ASR result", item.id)
            return

        if detected_code and detected_code not in LANGUAGES:
            await self._send(
                {
                    "type": "source",
                    "id": item.id,
                    "text": source_text,
                    "language": reported_language or detected_code,
                    "language_code": detected_code,
                    "asr_ms": round(asr_ms, 1),
                    "speech_ms": round(item.duration_s * 1000, 1),
                }
            )
            await self._send(
                {
                    "type": "error",
                    "id": item.id,
                    "message": (
                        f"识别为 {reported_language or detected_code}，"
                        "当前翻译语言表未包含该语言。"
                    ),
                }
            )
            return

        source_label = (
            LANGUAGES[detected_code].label
            if detected_code and detected_code in LANGUAGES
            else (reported_language or "未知语言")
        )
        await self._send(
            {
                "type": "source",
                "id": item.id,
                "text": source_text,
                "language": source_label,
                "language_code": detected_code,
                "asr_ms": round(asr_ms, 1),
                "speech_ms": round(item.duration_s * 1000, 1),
            }
        )

        translation_text = source_text
        translated = False
        mt_ms = 0.0
        same_language = bool(detected_code and detected_code == target_code)
        if not same_language:
            await self._status("translating", "正在翻译…")
            effective_code = detected_code or (
                source_code if source_code != "auto" else "auto"
            )
            try:
                translation_text, mt_ms = await self._translate(
                    source_text, effective_code, target_code
                )
                translated = True
            except Exception as exc:  # noqa: BLE001
                await self._send(
                    {"type": "error", "id": item.id, "message": f"翻译失败：{exc}"}
                )
                return

        await self._send(
            {
                "type": "translation",
                "id": item.id,
                "text": translation_text,
                "translated": translated,
                "same_language": same_language,
                "mt_ms": round(mt_ms, 1),
                "total_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
        )

        if not self.config.tts_enabled:
            return

        await self._status("synthesizing", "正在合成语音…")
        tts_started = time.perf_counter()
        try:
            wav = await asyncio.to_thread(
                self.engine.synthesize,
                translation_text,
                target_code,
                self.config.speaker,
            )
        except Exception as exc:  # noqa: BLE001
            await self._send(
                {"type": "error", "id": item.id, "message": f"语音合成失败：{exc}"}
            )
            return
        tts_ms = (time.perf_counter() - tts_started) * 1000.0
        await self._send(
            {
                "type": "audio",
                "id": item.id,
                "mime": "audio/wav",
                "data": base64.b64encode(wav).decode("ascii"),
                "tts_ms": round(tts_ms, 1),
                "total_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
        )

    async def _feed_audio(self, data: bytes) -> None:
        if len(data) < 2:
            return
        pcm = np.frombuffer(data[: len(data) // 2 * 2], dtype=np.int16)
        audio = pcm.astype(np.float32) / 32768.0
        for event in self.vad.feed(audio):
            if event.kind == "start":
                await self._send({"type": "vad", "active": True})
            elif event.audio is not None:
                self._next_id += 1
                await self.queue.put(
                    Segment(self._next_id, event.audio, event.duration_s)
                )
                await self._send({"type": "vad", "active": False})

    async def _handle_stop(self) -> None:
        await self._status("finishing", "正在处理剩余语音…")
        for event in self.vad.flush():
            if event.audio is not None:
                self._next_id += 1
                await self.queue.put(
                    Segment(self._next_id, event.audio, event.duration_s)
                )
        await self.queue.put(None)
        if self._worker_task is not None:
            await self._worker_task
        await self._send({"type": "done"})

    async def run(self) -> None:
        self._worker_task = asyncio.create_task(self._worker())
        await self._send(
            {
                "type": "ready",
                "sample_rate": SAMPLE_RATE,
                "source_lang": self.config.source_code,
                "target_lang": self.config.target_code,
                "speaker": self.config.speaker,
                "tts": self.config.tts_enabled,
            }
        )
        await self._status("listening", "正在聆听…")
        stopped = False
        try:
            while True:
                message = await self.ws.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                payload = message.get("bytes")
                if payload is not None:
                    await self._feed_audio(payload)
                    continue
                text = message.get("text")
                if text is None:
                    continue
                try:
                    data = json.loads(text)
                except json.JSONDecodeError:
                    continue
                kind = data.get("type")
                if kind == "stop":
                    stopped = True
                    await self._handle_stop()
                    break
                if kind == "ping":
                    await self._send({"type": "pong"})
                elif kind == "start":
                    await self._send(
                        {
                            "type": "error",
                            "message": "会话已经启动；请停止后重新连接以修改语言或音色设置。",
                        }
                    )
        except WebSocketDisconnect:
            pass
        finally:
            self._closed = True
            if not stopped and self._worker_task is not None:
                self._worker_task.cancel()
                with suppress(asyncio.CancelledError):
                    await self._worker_task

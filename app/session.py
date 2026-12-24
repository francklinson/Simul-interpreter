"""Per-connection streaming speech pipeline."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import time
import wave
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import httpx
import numpy as np
from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect

from . import metrics
from .engine import SAMPLE_RATE, AppEngine
from .languages import LANGUAGES, is_chinese_related
from .vad import StreamingVad

log = logging.getLogger("simul.session")


@dataclass
class StartConfig:
    source_code: str
    target_code: str
    speaker: str
    tts_enabled: bool
    # "python" (full WAV fallback), "audiocpp" (audio.cpp full WAV),
    # "stream" (audio.cpp SSE PCM streaming), or "cosyvoice" (CosyVoice3
    # streaming for dialects / source-voice cloning).
    tts_mode: str = "python"
    dialect: str = ""
    clone_voice: bool = False
    vad_min_silence_ms: int = 550
    vad_max_speech_ms: int = 5500
    vad_min_speech_ms: int = 300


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
        tts_client: httpx.AsyncClient | None = None,
        tts_model: str | None = None,
        cosyvoice_client: httpx.AsyncClient | None = None,
        mt_glossary: list[dict[str, str]] | None = None,
        mt_context_turns: int = 0,
        tts_normalizer: Any = None,
    ) -> None:
        self.ws = websocket
        self.engine = engine
        self.mt = mt_client
        self.config = config
        self.tts_client = tts_client
        self.tts_model = tts_model
        self.cosyvoice_client = cosyvoice_client
        self._clone_prompt_audio: str | None = None
        self.mt_glossary = mt_glossary or []
        self.mt_context_turns = max(0, int(mt_context_turns))
        self._mt_history: list[tuple[str, str]] = []
        self.tts_normalizer = tts_normalizer
        self.vad = StreamingVad(
            min_silence_ms=config.vad_min_silence_ms,
            max_speech_ms=config.vad_max_speech_ms,
            min_speech_ms=config.vad_min_speech_ms,
        )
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
                payload: dict[str, Any] = {
                    "text": text,
                    "source_lang": source_code,
                    "target_lang": target_code,
                }
                if self.mt_glossary:
                    payload["glossary"] = self.mt_glossary[:50]
                context = self._mt_context(source_code, target_code)
                if context:
                    payload["context"] = context
                response = await self.mt.post(
                    "/translate",
                    json=payload,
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

    def _mt_context(self, source_code: str, target_code: str) -> str:
        if not self.mt_context_turns or not self._mt_history:
            return ""
        chinese = is_chinese_related(source_code) or is_chinese_related(target_code)
        source_label = "上一段原文" if chinese else "Previous source"
        target_label = "上一段译文" if chinese else "Previous translation"
        chunks: list[str] = []
        total = 0
        for source, translation in reversed(
            self._mt_history[-self.mt_context_turns :]
        ):
            chunk = f"{source_label}: {source}\n{target_label}: {translation}"
            if chunks and total + len(chunk) > 1500:
                break
            chunks.append(chunk)
            total += len(chunk) + 2
        return "\n\n".join(reversed(chunks))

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
        metrics.STAGE_SECONDS.labels(
            stage="asr", tts_mode=self.config.tts_mode
        ).observe(asr_ms / 1000.0)
        if not source_text:
            metrics.ASR_EMPTY_TOTAL.inc()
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
                metrics.STAGE_SECONDS.labels(
                    stage="mt", tts_mode=self.config.tts_mode
                ).observe(mt_ms / 1000.0)
            except Exception as exc:  # noqa: BLE001
                metrics.ERRORS_TOTAL.labels(stage="mt").inc()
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
        if translated:
            self._mt_history.append((source_text, translation_text))
            self._mt_history = self._mt_history[-8:]

        if not self.config.tts_enabled:
            return

        tts_text = translation_text
        if self.tts_normalizer is not None:
            normalized = self.tts_normalizer.normalize(translation_text, target_code)
            if normalized:
                tts_text = normalized
        if (
            self.config.tts_mode == "cosyvoice"
            and self.config.clone_voice
            and self._clone_prompt_audio is None
        ):
            self._clone_prompt_audio = self._encode_prompt_audio(item.audio)
        await self._status("synthesizing", "正在合成语音…")
        if self.config.tts_mode == "stream":
            await self._tts_stream(item, tts_text, target_code, t0)
        elif self.config.tts_mode == "audiocpp":
            await self._tts_audiocpp(item, tts_text, target_code, t0)
        elif self.config.tts_mode == "cosyvoice":
            await self._tts_cosyvoice(item, tts_text, target_code, t0)
        else:
            await self._tts_python(item, tts_text, target_code, t0)

    @staticmethod
    def _encode_prompt_audio(audio: np.ndarray) -> str:
        """Encode the first source utterance as a 16 kHz mono WAV for cloning."""
        pcm = (np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0) * 32767).astype("<i2")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(SAMPLE_RATE)
            writer.writeframes(pcm.tobytes())
        return base64.b64encode(buf.getvalue()).decode("ascii")

    @staticmethod
    def _error_detail(payload: Any) -> str:
        if isinstance(payload, (bytes, bytearray)):
            payload = payload.decode("utf-8", errors="replace")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception:
                return payload[:300] or "audio.cpp returned an error"
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                return str(error.get("message") or error)
            if error:
                return str(error)
            return str(payload)[:300]
        return str(payload)[:300]

    def _audiocpp_payload(
        self, text: str, target_code: str, *, streaming: bool
    ) -> dict[str, Any]:
        if self.tts_client is None or not self.tts_model:
            raise RuntimeError("audio.cpp TTS 未配置")
        payload: dict[str, Any] = {
            "model": self.tts_model,
            "input": text,
            "voice": self.config.speaker,
            "language": target_code,
        }
        if streaming:
            payload.update(
                stream=True,
                stream_format="sse",
                response_format="pcm",
            )
        return payload

    async def _tts_python(
        self, item: Segment, text: str, target_code: str, t0: float
    ) -> None:
        tts_started = time.perf_counter()
        try:
            wav = await asyncio.to_thread(
                self.engine.synthesize,
                text,
                target_code,
                self.config.speaker,
            )
        except Exception as exc:  # noqa: BLE001
            metrics.ERRORS_TOTAL.labels(stage="tts").inc()
            await self._send(
                {"type": "error", "id": item.id, "message": f"语音合成失败：{exc}"}
            )
            return
        tts_ms = (time.perf_counter() - tts_started) * 1000.0
        metrics.STAGE_SECONDS.labels(
            stage="tts", tts_mode=self.config.tts_mode
        ).observe(tts_ms / 1000.0)
        metrics.FIRST_AUDIO_PROCESSING_SECONDS.labels(
            tts_mode=self.config.tts_mode
        ).observe(time.perf_counter() - t0)
        await self._send(
            {
                "type": "audio",
                "id": item.id,
                "mime": "audio/wav",
                "data": base64.b64encode(wav).decode("ascii"),
                "tts_ms": round(tts_ms, 1),
                "total_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "backend": "python",
            }
        )

    async def _tts_audiocpp(
        self, item: Segment, text: str, target_code: str, t0: float
    ) -> None:
        if self.tts_client is None:
            await self._send(
                {"type": "error", "id": item.id, "message": "audio.cpp TTS 未配置"}
            )
            return
        started = time.perf_counter()
        try:
            payload = self._audiocpp_payload(text, target_code, streaming=False)
            response = await self.tts_client.post(
                "/v1/audio/speech", json=payload, timeout=120.0
            )
            if response.status_code >= 400:
                raise RuntimeError(self._error_detail(response.text))
            wav = response.content
        except Exception as exc:  # noqa: BLE001
            metrics.ERRORS_TOTAL.labels(stage="tts").inc()
            await self._send(
                {
                    "type": "error",
                    "id": item.id,
                    "message": f"语音合成失败（audio.cpp）：{exc}",
                }
            )
            return
        tts_ms = (time.perf_counter() - started) * 1000.0
        metrics.STAGE_SECONDS.labels(
            stage="tts", tts_mode=self.config.tts_mode
        ).observe(tts_ms / 1000.0)
        metrics.FIRST_AUDIO_PROCESSING_SECONDS.labels(
            tts_mode=self.config.tts_mode
        ).observe(time.perf_counter() - t0)
        await self._send(
            {
                "type": "audio",
                "id": item.id,
                "mime": "audio/wav",
                "data": base64.b64encode(wav).decode("ascii"),
                "tts_ms": round(tts_ms, 1),
                "total_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "backend": "audiocpp",
            }
        )

    async def _tts_stream(
        self, item: Segment, text: str, target_code: str, t0: float
    ) -> None:
        if self.tts_client is None:
            await self._send(
                {"type": "error", "id": item.id, "message": "audio.cpp TTS 未配置"}
            )
            return
        started = time.perf_counter()
        await self._send(
            {
                "type": "tts_start",
                "id": item.id,
                "sample_rate": 24000,
                "channels": 1,
                "format": "pcm_s16le",
                "backend": "audiocpp",
            }
        )
        got_audio = False
        ttft_ms: float | None = None
        try:
            payload = self._audiocpp_payload(text, target_code, streaming=True)
            async with self.tts_client.stream(
                "POST",
                "/v1/audio/speech",
                json=payload,
                headers={"Accept": "text/event-stream"},
                timeout=120.0,
            ) as response:
                if response.status_code >= 400:
                    body = await response.aread()
                    raise RuntimeError(self._error_detail(body))
                async for line in response.aiter_lines():
                    if self._closed:
                        break
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw:
                        continue
                    if raw == "[DONE]":
                        break
                    try:
                        event = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    kind = event.get("type")
                    if kind == "speech.audio.delta":
                        audio = event.get("audio")
                        if audio:
                            if not got_audio:
                                got_audio = True
                                metrics.FIRST_AUDIO_PROCESSING_SECONDS.labels(
                                    tts_mode=self.config.tts_mode
                                ).observe(time.perf_counter() - t0)
                            metrics.AUDIO_CHUNKS_TOTAL.inc()
                            await self._send(
                                {
                                    "type": "pcm",
                                    "id": item.id,
                                    "data": audio,
                                    "sample_rate": 24000,
                                    "channels": 1,
                                }
                            )
                    elif kind in ("error", "speech.error") or "error" in event:
                        raise RuntimeError(self._error_detail(event))
                    elif kind == "speech.audio.done":
                        timing = event.get("timing") or {}
                        if timing.get("ttft_ms") is not None:
                            ttft_ms = float(timing["ttft_ms"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            metrics.ERRORS_TOTAL.labels(stage="tts").inc()
            await self._send(
                {
                    "type": "error",
                    "id": item.id,
                    "message": f"语音合成失败（audio.cpp）：{exc}",
                }
            )
            return
        if not got_audio:
            metrics.ERRORS_TOTAL.labels(stage="tts").inc()
            await self._send(
                {
                    "type": "error",
                    "id": item.id,
                    "message": "语音合成失败（audio.cpp）：没有返回音频",
                }
            )
            return
        tts_ms = (time.perf_counter() - started) * 1000.0
        metrics.STAGE_SECONDS.labels(
            stage="tts", tts_mode=self.config.tts_mode
        ).observe(tts_ms / 1000.0)
        await self._send(
            {
                "type": "tts_end",
                "id": item.id,
                "tts_ms": round(tts_ms, 1),
                "ttft_ms": round(ttft_ms, 1) if ttft_ms is not None else None,
                "total_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "backend": "audiocpp",
            }
        )

    async def _tts_cosyvoice(
        self, item: Segment, text: str, target_code: str, t0: float
    ) -> None:
        if self.cosyvoice_client is None:
            await self._send(
                {"type": "error", "id": item.id, "message": "CosyVoice3 TTS 未配置"}
            )
            return
        started = time.perf_counter()
        await self._send(
            {
                "type": "tts_start",
                "id": item.id,
                "sample_rate": 24000,
                "channels": 1,
                "format": "pcm_s16le",
                "backend": "cosyvoice",
            }
        )
        got_audio = False
        ttft_ms: float | None = None
        try:
            payload: dict[str, Any] = {
                "text": text,
                "target_lang": target_code,
                "dialect": self.config.dialect,
                "stream": True,
            }
            if self.config.clone_voice and self._clone_prompt_audio:
                payload["prompt_audio"] = self._clone_prompt_audio
            async with self.cosyvoice_client.stream(
                "POST",
                "/synthesize",
                json=payload,
                timeout=180.0,
            ) as response:
                if response.status_code >= 400:
                    body = await response.aread()
                    raise RuntimeError(self._error_detail(body))
                carry = bytearray()
                async for chunk in response.aiter_bytes():
                    if self._closed:
                        break
                    if not chunk:
                        continue
                    carry.extend(chunk)
                    usable = len(carry) - (len(carry) % 2)
                    if not usable:
                        continue
                    aligned = bytes(carry[:usable])
                    del carry[:usable]
                    if not got_audio:
                        got_audio = True
                        ttft_ms = (time.perf_counter() - started) * 1000.0
                        metrics.FIRST_AUDIO_PROCESSING_SECONDS.labels(
                            tts_mode=self.config.tts_mode
                        ).observe(time.perf_counter() - t0)
                    metrics.AUDIO_CHUNKS_TOTAL.inc()
                    await self._send(
                        {
                            "type": "pcm",
                            "id": item.id,
                            "data": base64.b64encode(aligned).decode("ascii"),
                            "sample_rate": 24000,
                            "channels": 1,
                        }
                    )
                if carry:
                    log.warning(
                        "dropping %d trailing byte(s) of unaligned CosyVoice PCM",
                        len(carry),
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            metrics.ERRORS_TOTAL.labels(stage="tts").inc()
            await self._send(
                {
                    "type": "error",
                    "id": item.id,
                    "message": f"语音合成失败（CosyVoice3）：{exc}",
                }
            )
            return
        if not got_audio:
            metrics.ERRORS_TOTAL.labels(stage="tts").inc()
            await self._send(
                {
                    "type": "error",
                    "id": item.id,
                    "message": "语音合成失败（CosyVoice3）：没有返回音频",
                }
            )
            return
        tts_ms = (time.perf_counter() - started) * 1000.0
        metrics.STAGE_SECONDS.labels(
            stage="tts", tts_mode=self.config.tts_mode
        ).observe(tts_ms / 1000.0)
        await self._send(
            {
                "type": "tts_end",
                "id": item.id,
                "tts_ms": round(tts_ms, 1),
                "ttft_ms": round(ttft_ms, 1) if ttft_ms is not None else None,
                "total_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "backend": "cosyvoice",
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
                "tts_mode": self.config.tts_mode,
                "pcm_stream": bool(
                    self.config.tts_enabled
                    and self.config.tts_mode in {"stream", "cosyvoice"}
                ),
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

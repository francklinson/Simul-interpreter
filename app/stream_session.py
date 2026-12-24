"""Streaming cascade session: Confucius4-R2T2 live ASR -> incremental MT -> TTS.

Unlike ``LiveSession`` this session does not wait for a VAD silence gap.  The
browser audio is sent to audio.cpp's live transcription endpoint continuously;
append-only partial text is committed on punctuation or after a short stability
window, translated, and synthesized immediately.  The first audio can therefore
start while the speaker is still talking.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import shutil
import time
from contextlib import suppress
from typing import Any, AsyncIterator

import httpx
import numpy as np
from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect

from . import metrics
from .languages import LANGUAGES, is_chinese_related
from .session import StartConfig

log = logging.getLogger("simul.stream")

PUNCTUATION = set("。！？，；：.!?,;:")
STABLE_SECONDS = 0.55
MIN_STABLE_CHARS = 4


def committable_prefix(remaining: str, *, final: bool = False) -> str:
    """Return the prefix that can be committed from uncommitted ASR text.

    Committed text is append-only for Confucius4-R2T2.  On normal deltas we
    commit through the last punctuation mark; on the final event we commit
    everything.  The stability fallback is handled by the session loop.
    """
    if not remaining:
        return ""
    if final:
        return remaining
    cut = -1
    for index, char in enumerate(remaining):
        if char in PUNCTUATION:
            cut = index + 1
    return remaining[:cut] if cut > 0 else ""


class CascadeStreamSession:
    def __init__(
        self,
        websocket: WebSocket,
        mt_client: httpx.AsyncClient,
        config: StartConfig,
        *,
        asr_url: str,
        asr_model: str,
        tts_client: httpx.AsyncClient | None = None,
        tts_model: str | None = None,
        mt_glossary: list[dict[str, str]] | None = None,
        mt_context_turns: int = 0,
        tts_normalizer: Any = None,
    ) -> None:
        self.ws = websocket
        self.mt = mt_client
        self.config = config
        self.asr_url = asr_url.rstrip("/")
        self.asr_model = asr_model
        self.tts_client = tts_client
        self.tts_model = tts_model
        self.mt_glossary = mt_glossary or []
        self.mt_context_turns = max(0, int(mt_context_turns))
        self.tts_normalizer = tts_normalizer

        self.audio_queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.segment_queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._mt_history: list[tuple[str, str]] = []
        self._send_lock = asyncio.Lock()
        self._closed = False
        self._next_id = 0
        self.cumulative = ""
        self.committed = ""
        self._last_new = time.perf_counter()
        self._asr_task: asyncio.Task[None] | None = None
        self._worker_task: asyncio.Task[None] | None = None
        self._stability_task: asyncio.Task[None] | None = None
        self._proc: asyncio.subprocess.Process | None = None

    async def _send(self, payload: dict[str, Any]) -> bool:
        if self._closed:
            return False
        async with self._send_lock:
            try:
                await self.ws.send_json(payload)
                return True
            except Exception:  # noqa: BLE001
                self._closed = True
                return False

    async def _status(self, stage: str, message: str) -> None:
        await self._send({"type": "status", "stage": stage, "message": message})

    # ------------------------------------------------------------------
    # ASR live stream (audio.cpp live endpoint via curl full-duplex pipe)
    # ------------------------------------------------------------------
    def _asr_url(self) -> str:
        params = [
            f"model={self.asr_model}",
            "sample_rate=16000",
            "channels=1",
            "sample_format=s16le",
        ]
        source = self.config.source_code
        if source != "auto" and source in LANGUAGES:
            name = LANGUAGES[source].asr_name
            if name:
                params.append(f"language={httpx.QueryParams({'language': name})['language']}")
        return f"{self.asr_url}/v1/audio/transcriptions/live?{'&'.join(params)}"

    async def _feed_stdin(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdin is not None
        while True:
            chunk = await self.audio_queue.get()
            if chunk is None:
                break
            try:
                proc.stdin.write(chunk)
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                break
        with suppress(Exception):
            proc.stdin.close()

    async def _enqueue_committable(self, *, final: bool = False) -> None:
        remaining = self.cumulative[len(self.committed) :]
        segment = committable_prefix(remaining, final=final)
        if segment:
            self.committed += segment
            await self.segment_queue.put(segment)

    async def _asr_stream(self) -> None:
        curl = shutil.which("curl")
        if not curl:
            await self._send({"type": "error", "message": "缺少 curl，无法启动流式 ASR"})
            await self.segment_queue.put(None)
            return
        proc: asyncio.subprocess.Process | None = None
        feed: asyncio.Task[None] | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                curl,
                "-sS",
                "-N",
                "-X",
                "POST",
                "-H",
                "Expect:",
                "-T",
                "-",
                self._asr_url(),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._proc = proc
            feed = asyncio.create_task(self._feed_stdin(proc))
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text.startswith("data:"):
                    continue
                raw = text[5:].strip()
                if not raw or raw == "[DONE]":
                    continue
                try:
                    event = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                kind = event.get("type")
                if kind in ("transcript.text.partial", "transcript.text.delta"):
                    delta = event.get("delta")
                    if delta is None:
                        delta = event.get("text", "")
                    if delta:
                        self.cumulative += delta
                        self._last_new = time.perf_counter()
                        await self._enqueue_committable()
                elif kind == "transcript.text.done":
                    final_text = str(event.get("text") or "")
                    if final_text and len(final_text) >= len(self.cumulative):
                        self.cumulative = final_text
                    await self._enqueue_committable(final=True)
                    break
                elif kind == "error":
                    await self._send(
                        {"type": "error", "message": f"流式 ASR 错误：{self._error_detail(event)}"}
                    )
                    break
            if feed is not None:
                with suppress(Exception):
                    await feed
            with suppress(Exception):
                await proc.wait()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.exception("streaming ASR failed")
            await self._send({"type": "error", "message": f"流式 ASR 失败：{exc}"})
        finally:
            if proc is not None and proc.returncode is None:
                with suppress(Exception):
                    proc.kill()
                with suppress(Exception):
                    await proc.wait()
            if feed is not None and not feed.done():
                feed.cancel()
                with suppress(BaseException):
                    await feed
            self._proc = None
            # If an error/EOF interrupted the stream before a done event,
            # commit whatever text was already recognized.
            if self.cumulative and len(self.committed) < len(self.cumulative):
                with suppress(Exception):
                    await self._enqueue_committable(final=True)
            await self.segment_queue.put(None)

    # ------------------------------------------------------------------
    # Incremental MT / TTS
    # ------------------------------------------------------------------
    async def _translate(self, text: str) -> tuple[str, float]:
        started = time.perf_counter()
        source_code = self.config.source_code
        target_code = self.config.target_code
        payload: dict[str, Any] = {
            "text": text,
            "source_lang": source_code if source_code != "auto" else "auto",
            "target_lang": target_code,
        }
        if self.mt_glossary:
            payload["glossary"] = self.mt_glossary[:50]
        context = self._mt_context(source_code, target_code)
        if context:
            payload["context"] = context
        response = await self.mt.post("/translate", json=payload, timeout=120.0)
        if response.status_code >= 400:
            detail = response.text
            with suppress(Exception):
                detail = response.json().get("detail", detail)
            raise RuntimeError(f"翻译服务错误：{detail}")
        data = response.json()
        return str(data["text"]), (time.perf_counter() - started) * 1000.0

    def _mt_context(self, source_code: str, target_code: str) -> str:
        if not self.mt_context_turns or not self._mt_history:
            return ""
        chinese = is_chinese_related(source_code) or is_chinese_related(target_code)
        source_label = "上一段原文" if chinese else "Previous source"
        target_label = "上一段译文" if chinese else "Previous translation"
        chunks: list[str] = []
        total = 0
        for source, translation in reversed(self._mt_history[-self.mt_context_turns :]):
            chunk = f"{source_label}: {source}\n{target_label}: {translation}"
            if chunks and total + len(chunk) > 1500:
                break
            chunks.append(chunk)
            total += len(chunk) + 2
        return "\n\n".join(reversed(chunks))

    @staticmethod
    def _error_detail(payload: Any) -> str:
        if isinstance(payload, (bytes, bytearray)):
            payload = payload.decode("utf-8", errors="replace")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception:
                return payload[:300]
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                return str(error.get("message") or error)
            if error:
                return str(error)
            return str(payload)[:300]
        return str(payload)[:300]

    async def _tts_stream(self, item_id: int, text: str, target_code: str, t0: float) -> None:
        if self.tts_client is None:
            await self._send({"type": "error", "id": item_id, "message": "audio.cpp TTS 未配置"})
            return
        started = time.perf_counter()
        await self._send(
            {
                "type": "tts_start",
                "id": item_id,
                "sample_rate": 24000,
                "channels": 1,
                "format": "pcm_s16le",
                "backend": "audiocpp",
            }
        )
        got_audio = False
        ttft_ms: float | None = None
        try:
            payload = {
                "model": self.tts_model,
                "input": text,
                "voice": self.config.speaker,
                "language": target_code,
                "stream": True,
                "stream_format": "sse",
                "response_format": "pcm",
            }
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
                    if not raw or raw == "[DONE]":
                        continue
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
                                    tts_mode="stream"
                                ).observe(time.perf_counter() - t0)
                            metrics.AUDIO_CHUNKS_TOTAL.inc()
                            await self._send(
                                {
                                    "type": "pcm",
                                    "id": item_id,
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
                {"type": "error", "id": item_id, "message": f"语音合成失败（audio.cpp）：{exc}"}
            )
            return
        if not got_audio:
            metrics.ERRORS_TOTAL.labels(stage="tts").inc()
            await self._send(
                {"type": "error", "id": item_id, "message": "语音合成失败（audio.cpp）：没有返回音频"}
            )
            return
        tts_ms = (time.perf_counter() - started) * 1000.0
        metrics.STAGE_SECONDS.labels(stage="tts", tts_mode="stream").observe(tts_ms / 1000.0)
        await self._send(
            {
                "type": "tts_end",
                "id": item_id,
                "tts_ms": round(tts_ms, 1),
                "ttft_ms": round(ttft_ms, 1) if ttft_ms is not None else None,
                "total_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "backend": "audiocpp",
            }
        )

    async def _commit(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        self._next_id += 1
        item_id = self._next_id
        t0 = time.perf_counter()
        source_code = self.config.source_code
        target_code = self.config.target_code
        source_label = (
            LANGUAGES[source_code].label
            if source_code in LANGUAGES
            else "自动识别"
        )
        await self._send(
            {
                "type": "source",
                "id": item_id,
                "text": text,
                "language": source_label,
                "language_code": source_code if source_code != "auto" else None,
                "speech_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
        )
        same_language = source_code != "auto" and source_code == target_code
        translation_text = text
        compiled = False
        mt_ms = 0.0
        if not same_language:
            await self._status("translating", "正在翻译…")
            try:
                translation_text, mt_ms = await self._translate(text)
                compiled = True
                metrics.STAGE_SECONDS.labels(stage="mt", tts_mode="stream").observe(mt_ms / 1000.0)
            except Exception as exc:  # noqa: BLE001
                metrics.ERRORS_TOTAL.labels(stage="mt").inc()
                await self._send(
                    {"type": "error", "id": item_id, "message": f"翻译失败：{exc}"}
                )
                return
        await self._send(
            {
                "type": "translation",
                "id": item_id,
                "text": translation_text,
                "translated": compiled,
                "same_language": same_language,
                "mt_ms": round(mt_ms, 1),
                "total_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
        )
        if compiled:
            self._mt_history.append((text, translation_text))
            self._mt_history = self._mt_history[-8:]
        if not self.config.tts_enabled:
            return
        tts_text = translation_text
        if self.tts_normalizer is not None:
            normalized = self.tts_normalizer.normalize(translation_text, target_code)
            if normalized:
                tts_text = normalized
        await self._status("synthesizing", "正在合成语音…")
        await self._tts_stream(item_id, tts_text, target_code, t0)

    async def _worker(self) -> None:
        while True:
            segment = await self.segment_queue.get()
            if segment is None:
                self.segment_queue.task_done()
                break
            try:
                await self._commit(segment)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("stream commit failed")
                await self._send({"type": "error", "message": f"流式处理失败：{exc}"})
            finally:
                self.segment_queue.task_done()

    async def _stability_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(0.1)
                remaining = self.cumulative[len(self.committed) :]
                if (
                    remaining
                    and len(remaining) >= MIN_STABLE_CHARS
                    and time.perf_counter() - self._last_new >= STABLE_SECONDS
                ):
                    # No punctuation yet, but the tail has been stable long
                    # enough; commit it so audio does not wait indefinitely.
                    self.committed += remaining
                    await self.segment_queue.put(remaining)
        except asyncio.CancelledError:
            raise

    async def _handle_stop(self) -> None:
        await self._status("finishing", "正在处理剩余语音…")
        await self.audio_queue.put(None)
        if self._asr_task is not None:
            with suppress(Exception):
                await self._asr_task
        if self._worker_task is not None:
            await self._worker_task
        if self._stability_task is not None:
            self._stability_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._stability_task
        await self._send({"type": "done"})

    async def run(self) -> None:
        self._asr_task = asyncio.create_task(self._asr_stream())
        self._worker_task = asyncio.create_task(self._worker())
        self._stability_task = asyncio.create_task(self._stability_loop())
        await self._send(
            {
                "type": "ready",
                "sample_rate": 16000,
                "source_lang": self.config.source_code,
                "target_lang": self.config.target_code,
                "speaker": self.config.speaker,
                "tts": self.config.tts_enabled,
                "tts_mode": self.config.tts_mode,
                "mode": "cascade-stream",
            }
        )
        await self._status("listening", "正在聆听（流式）…")
        stopped = False
        try:
            while True:
                message = await self.ws.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                payload = message.get("bytes")
                if payload is not None:
                    await self.audio_queue.put(payload)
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
            await self.audio_queue.put(None)
            for task in (self._stability_task, self._asr_task, self._worker_task):
                if task is not None and not task.done():
                    if task is self._stability_task:
                        task.cancel()
                    elif not stopped:
                        task.cancel()
            if self._proc is not None and self._proc.returncode is None:
                with suppress(Exception):
                    self._proc.kill()
            for task in (self._stability_task, self._asr_task, self._worker_task):
                if task is not None:
                    with suppress(BaseException):
                        await task

    async def _unused(self) -> AsyncIterator[bytes]:  # pragma: no cover
        if False:
            yield b""

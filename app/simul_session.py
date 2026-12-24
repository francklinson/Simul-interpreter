"""Bridge the browser's streaming protocol to the SimulS2ST-Omni demo server.

SimulS2ST-Omni runs in its own Python 3.12 environment and exposes a binary
WebSocket protocol on 127.0.0.1:8766.  The model is an utterance-level E2E
translator: its official file client sends one utterance followed by EOS.  If
silence keeps being streamed into the model, its history window can make it
repeat and recursively grow its own previous output.

To keep the live microphone path safe, this adapter uses the gateway's existing
Silero VAD to cut speech into utterances.  Each utterance is sent, while it is
still being spoken, to a fresh SimulS2ST upstream session; on end-of-speech the
gateway sends EOS and waits for the final chunk before opening the next
utterance.  Long silence is never fed to the model; only the VAD's bounded
trailing window (about 550 ms, needed for the final policy chunk) is included
before EOS.

The browser-facing protocol stays the existing one: each utterance gets its own
entry id (``translation`` / ``tts_start`` / ``pcm`` / ``tts_end``); ``done`` is
only sent when the user stops the browser session.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections import deque
from contextlib import suppress
from typing import Any, Awaitable, Callable

import numpy as np
from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.client import connect

from .languages import SIMUL_DIRECTIONS
from .vad import FRAME_SAMPLES, StreamingVad

log = logging.getLogger("simul.simul")

MODEL_SAMPLE_RATE = 16_000
OUTPUT_SAMPLE_RATE = 24_000
SIMUL_LATENCY_MULTIPLIER = 2
# The browser capture worklet emits 512-sample (32 ms) frames.  VAD consumes
# those frames; the processor batches accepted audio into 200 ms chunks for the
# model, matching the previous integration and the model's policy cadence.
INPUT_FRAME_BYTES = FRAME_SAMPLES * 2
SIMUL_INPUT_BATCH_BYTES = 6400

TYPE_JSON = 0x00
TYPE_PCM = 0x01
TYPE_TEXT = 0x02
TYPE_EOS = 0x03

_END = object()
_STOP = object()

SendFn = Callable[[dict[str, Any]], Awaitable[bool]]


def _pack_frame(frame_type: int, payload: bytes = b"") -> bytes:
    return bytes((frame_type,)) + payload


def _pack_json(obj: dict[str, Any]) -> bytes:
    return _pack_frame(TYPE_JSON, json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _pack_pcm(payload: bytes) -> bytes:
    return _pack_frame(TYPE_PCM, payload)


def _pack_eos() -> bytes:
    return _pack_frame(TYPE_EOS)


class SimulUtterance:
    """One upstream SimulS2ST session for one VAD-delimited utterance."""

    def __init__(
        self,
        target_code: str,
        url: str,
        entry_id: int,
        send: SendFn,
        *,
        latency_multiplier: int = SIMUL_LATENCY_MULTIPLIER,
    ) -> None:
        if target_code not in SIMUL_DIRECTIONS:
            raise ValueError(f"SimulS2ST does not support target: {target_code}")
        self.target_code = target_code
        self.url = url
        self.entry_id = int(entry_id)
        self.direction = SIMUL_DIRECTIONS[target_code]
        self.source_lang = "zh" if self.direction == "zh2en" else "en"
        self.latency_multiplier = int(latency_multiplier)
        self._send = send

        self._upstream: Any = None
        self._recv_task: asyncio.Task | None = None
        self._server_done = asyncio.Event()
        self._closing = False
        self._finalized = False
        self._audio_started = False
        self._audio_ended = False
        self._entry_text = ""

    async def _emit(self, payload: dict[str, Any]) -> bool:
        return await self._send(payload)

    def _append_text(self, chunk: str) -> str:
        chunk = chunk.strip()
        if not chunk:
            return self._entry_text
        if not self._entry_text:
            self._entry_text = chunk
        elif self.target_code == "cmn":
            # Chinese chunks are sentence fragments; do not insert spaces.
            self._entry_text += chunk
        elif self._entry_text.endswith((" ", "\n")) or chunk.startswith((" ", "\n")):
            self._entry_text += chunk
        else:
            self._entry_text += " " + chunk
        return self._entry_text

    async def _on_text(self, payload: bytes) -> None:
        if self._closing or self._finalized:
            return
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError:
            return
        combined = self._append_text(text)
        if not combined:
            return
        await self._emit(
            {
                "type": "translation",
                "id": self.entry_id,
                "text": combined,
                "same_language": False,
            }
        )

    async def _on_pcm(self, payload: bytes) -> None:
        if self._closing or self._finalized or not payload:
            return
        if len(payload) % 2:
            payload = payload[:-1]
        if not payload:
            return
        if not self._audio_started:
            self._audio_started = True
            await self._emit(
                {
                    "type": "tts_start",
                    "id": self.entry_id,
                    "backend": "simul",
                }
            )
        frame_bytes = 8192 * 2
        for offset in range(0, len(payload), frame_bytes):
            chunk = payload[offset : offset + frame_bytes]
            await self._emit(
                {
                    "type": "pcm",
                    "id": self.entry_id,
                    "data": base64.b64encode(chunk).decode("ascii"),
                    "sample_rate": OUTPUT_SAMPLE_RATE,
                    "channels": 1,
                }
            )

    async def _finish_entry(self) -> None:
        """Send the entry's tts_end once; ``done`` is the browser-session end."""
        if self._finalized:
            return
        self._finalized = True
        if self._audio_started and not self._audio_ended:
            await self._emit(
                {
                    "type": "tts_end",
                    "id": self.entry_id,
                    "backend": "simul",
                }
            )
            self._audio_ended = True

    async def _recv_loop(self) -> None:
        upstream = self._upstream
        if upstream is None:
            return
        try:
            async for message in upstream:
                if self._closing:
                    break
                if isinstance(message, str):
                    message = message.encode("utf-8")
                if not message:
                    continue
                frame_type, payload = message[0], message[1:]
                if frame_type == TYPE_TEXT:
                    await self._on_text(payload)
                elif frame_type == TYPE_PCM:
                    await self._on_pcm(payload)
                elif frame_type == TYPE_JSON:
                    try:
                        data = json.loads(payload.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if data.get("ok") is False:
                        message_text = str(
                            data.get("error") or "SimulS2ST 服务返回错误。"
                        )
                        log.warning(
                            "SimulS2ST server error (entry %s): %s",
                            self.entry_id,
                            message_text,
                        )
                        await self._emit(
                            {
                                "type": "error",
                                "id": self.entry_id,
                                "message": message_text,
                            }
                        )
                        await self._finish_entry()
                        self._server_done.set()
                        break
                    if data.get("done"):
                        await self._finish_entry()
                        self._server_done.set()
                        break
                # Other JSON events are timing/diagnostics only.
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            if not self._closing:
                log.warning(
                    "SimulS2ST receive failed (entry %s): %s",
                    self.entry_id,
                    exc,
                )
                await self._emit(
                    {
                        "type": "error",
                        "id": self.entry_id,
                        "message": "与 SimulS2ST 服务的连接已断开。",
                    }
                )
                await self._finish_entry()
                self._server_done.set()
        else:
            if not self._closing and not self._server_done.is_set():
                log.info("SimulS2ST stream ended without done (entry %s)", self.entry_id)
                await self._emit(
                    {
                        "type": "error",
                        "id": self.entry_id,
                        "message": "SimulS2ST 服务提前结束了会话。",
                    }
                )
                await self._finish_entry()
                self._server_done.set()

    async def connect(self) -> None:
        upstream = await connect(
            self.url,
            max_size=None,
            open_timeout=10,
            close_timeout=5,
        )
        self._upstream = upstream
        try:
            await upstream.send(
                _pack_json(
                    {
                        "direction": self.direction,
                        "latency_multiplier": self.latency_multiplier,
                        "sample_rate": MODEL_SAMPLE_RATE,
                    }
                )
            )
            ready = await asyncio.wait_for(upstream.recv(), timeout=20.0)
            if isinstance(ready, str):
                ready = ready.encode("utf-8")
            if not ready or ready[0] != TYPE_JSON:
                raise RuntimeError("SimulS2ST 服务未返回 ready JSON")
            data = json.loads(ready[1:].decode("utf-8"))
            if data.get("ok") is False:
                raise RuntimeError(str(data.get("error") or "SimulS2ST 配置失败"))
        except Exception:
            with suppress(Exception):
                await upstream.close()
            self._upstream = None
            raise
        self._recv_task = asyncio.create_task(self._recv_loop())

    async def send_pcm(self, payload: bytes) -> None:
        if self._upstream is None:
            raise RuntimeError("SimulS2ST upstream is not connected")
        await self._upstream.send(_pack_pcm(payload))

    async def finish(self) -> None:
        """Send EOS and wait for the model's final text/audio chunk."""
        if not self._server_done.is_set():
            try:
                if self._upstream is None:
                    raise RuntimeError("SimulS2ST upstream is not connected")
                await self._upstream.send(_pack_eos())
            except Exception as exc:  # noqa: BLE001
                log.warning("SimulS2ST EOS send failed (entry %s): %s", self.entry_id, exc)
                if not self._closing:
                    await self._emit(
                        {
                            "type": "error",
                            "id": self.entry_id,
                            "message": "SimulS2ST 发送结束帧失败。",
                        }
                    )
                await self._finish_entry()
                return
            try:
                await asyncio.wait_for(self._server_done.wait(), timeout=60.0)
            except asyncio.TimeoutError:
                log.warning("SimulS2ST finalization timed out (entry %s)", self.entry_id)
                if not self._closing:
                    await self._emit(
                        {
                            "type": "error",
                            "id": self.entry_id,
                            "message": "SimulS2ST 收尾超时，可能还有结果未返回。",
                        }
                    )
        if self._recv_task is not None:
            with suppress(Exception, asyncio.CancelledError):
                await asyncio.wait_for(self._recv_task, timeout=5.0)
        await self._finish_entry()

    async def close(self) -> None:
        self._closing = True
        if self._recv_task is not None and not self._recv_task.done():
            self._recv_task.cancel()
            with suppress(Exception, asyncio.CancelledError):
                await self._recv_task
        upstream = self._upstream
        self._upstream = None
        if upstream is not None:
            with suppress(Exception):
                await upstream.close()


class SimulSession:
    """Browser session: VAD segmentation + one fresh upstream per utterance."""

    def __init__(
        self,
        websocket: WebSocket,
        target_code: str,
        url: str,
        *,
        latency_multiplier: int = SIMUL_LATENCY_MULTIPLIER,
        vad_settings: dict[str, Any] | None = None,
    ) -> None:
        if target_code not in SIMUL_DIRECTIONS:
            raise ValueError(f"SimulS2ST does not support target: {target_code}")
        self.ws = websocket
        self.target_code = target_code
        self.url = url
        self.direction = SIMUL_DIRECTIONS[target_code]
        self.source_lang = "zh" if self.direction == "zh2en" else "en"
        self.latency_multiplier = int(latency_multiplier)
        self._vad_settings = dict(vad_settings or {})

        self._send_lock = asyncio.Lock()
        self._closed = False
        self._done_sent = False
        self._vad: StreamingVad | None = None
        self._vad_active = False
        self._ring: deque[bytes] = deque(maxlen=9)
        self._pcm_pending = bytearray()
        self._queue: asyncio.Queue[Any] = asyncio.Queue()
        self._processor_task: asyncio.Task | None = None
        self._initial_utterance: SimulUtterance | None = None
        self._next_id = 1

    async def _send(self, payload: dict[str, Any]) -> bool:
        if self._closed:
            return False
        async with self._send_lock:
            try:
                await self.ws.send_json(payload)
                return True
            except Exception:  # noqa: BLE001 - browser may have gone away
                self._closed = True
                return False

    async def _status(self, stage: str, message: str) -> None:
        await self._send({"type": "status", "stage": stage, "message": message})

    async def _make_utterance(self, entry_id: int) -> SimulUtterance:
        utterance = SimulUtterance(
            self.target_code,
            self.url,
            entry_id,
            self._send,
            latency_multiplier=self.latency_multiplier,
        )
        await utterance.connect()
        return utterance

    async def _process_frame(self, frame_bytes: bytes) -> None:
        """Run VAD on one 32 ms frame and queue accepted speech frames."""
        vad = self._vad
        if vad is None:
            return
        self._ring.append(frame_bytes)
        audio = (
            np.frombuffer(frame_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        )
        was_active = self._vad_active
        events = vad.feed(audio)
        started = any(event.kind == "start" for event in events)
        ended = any(event.kind == "segment" for event in events)

        if started and not was_active:
            self._vad_active = True
            # VAD's pre-roll ring and this mirror have the same span; replay our
            # own buffered frames so the model hears the start of the utterance.
            for frame in self._ring:
                self._queue.put_nowait(frame)
            await self._send({"type": "vad", "active": True})
        elif was_active:
            # Keep the VAD's short trailing silence: SimulS2ST's policy needs a
            # small final chunk (min_final_chunk_sec=0.32) to finish the last
            # words.  The 550 ms VAD end window is bounded; only long silence
            # (the previous integration kept streaming indefinitely) caused the
            # recursive self-conditioning loop.
            self._queue.put_nowait(frame_bytes)

        if ended:
            self._queue.put_nowait(_END)
            self._vad_active = False
            self._ring.clear()
            await self._send({"type": "vad", "active": False})

    async def _processor(self) -> None:
        """Sequentially stream each VAD utterance to a fresh upstream session."""
        initial: SimulUtterance | None = self._initial_utterance
        self._initial_utterance = None
        current: SimulUtterance | None = None
        buffer = bytearray()

        async def flush_buffer() -> None:
            if current is not None and buffer:
                await current.send_pcm(bytes(buffer))
                buffer.clear()

        try:
            while True:
                item = await self._queue.get()
                if item is _STOP:
                    if current is not None:
                        await flush_buffer()
                        await current.finish()
                        await current.close()
                        current = None
                    if initial is not None:
                        await initial.close()
                        initial = None
                    return
                if item is _END:
                    if current is not None:
                        await flush_buffer()
                        await current.finish()
                        await current.close()
                        current = None
                    continue
                # A PCM frame starts a new utterance when none is open.
                if current is None:
                    try:
                        if initial is not None:
                            current = initial
                            initial = None
                        else:
                            entry_id = self._next_id
                            self._next_id += 1
                            current = await self._make_utterance(entry_id)
                        buffer.clear()
                    except Exception as exc:  # noqa: BLE001
                        log.exception("could not open SimulS2ST upstream")
                        await self._send(
                            {
                                "type": "error",
                                "message": f"SimulS2ST 服务连接失败：{exc}",
                            }
                        )
                        await self._send({"type": "done"})
                        self._done_sent = True
                        return
                buffer.extend(item)
                while len(buffer) >= SIMUL_INPUT_BATCH_BYTES:
                    chunk = bytes(buffer[:SIMUL_INPUT_BATCH_BYTES])
                    del buffer[:SIMUL_INPUT_BATCH_BYTES]
                    await current.send_pcm(chunk)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.exception("SimulS2ST utterance processor failed")
            await self._send(
                {"type": "error", "message": f"SimulS2ST 处理中断：{exc}"}
            )
            await self._send({"type": "done"})
            self._done_sent = True
        finally:
            if current is not None:
                await current.close()
            if initial is not None:
                await initial.close()

    async def run(self) -> None:
        try:
            vad_kwargs = {
                key: int(value)
                for key, value in self._vad_settings.items()
                if key in {"min_silence_ms", "max_speech_ms", "min_speech_ms"}
            }
            self._vad = StreamingVad(**vad_kwargs)
            self._ring = deque(maxlen=self._vad.pre_roll_frames)
        except Exception as exc:  # noqa: BLE001
            log.exception("could not initialize SimulS2ST VAD")
            await self._send(
                {"type": "error", "message": f"VAD 初始化失败：{exc}"}
            )
            self._closed = True
            return

        try:
            self._initial_utterance = await self._make_utterance(1)
            self._next_id = 2
        except Exception as exc:  # noqa: BLE001
            log.exception("could not connect to SimulS2ST")
            await self._send(
                {"type": "error", "message": f"SimulS2ST 服务连接失败：{exc}"}
            )
            self._closed = True
            return

        await self._send(
            {
                "type": "ready",
                "sample_rate": MODEL_SAMPLE_RATE,
                "source_lang": self.source_lang,
                "target_lang": self.target_code,
                "speaker": None,
                "tts": True,
                "tts_mode": "stream",
                "pcm_stream": True,
                "mode": "simul",
            }
        )
        await self._status("listening", "正在聆听…")
        self._processor_task = asyncio.create_task(self._processor())

        stopped = False
        try:
            while True:
                message = await self.ws.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                payload = message.get("bytes")
                if payload is not None:
                    self._pcm_pending.extend(payload)
                    while len(self._pcm_pending) >= INPUT_FRAME_BYTES:
                        frame = bytes(self._pcm_pending[:INPUT_FRAME_BYTES])
                        del self._pcm_pending[:INPUT_FRAME_BYTES]
                        await self._process_frame(frame)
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
                    break
                if kind == "ping":
                    await self._send({"type": "pong"})
                elif kind == "start":
                    await self._send(
                        {
                            "type": "error",
                            "message": "会话已经启动；请停止后重新连接以修改设置。",
                        }
                    )
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001
            log.warning("SimulS2ST browser receive failed: %s", exc)
            stopped = False
        finally:
            if stopped:
                await self._status("finishing", "正在处理剩余语音…")
                try:
                    self._vad.flush()
                except Exception:  # noqa: BLE001
                    log.exception("SimulS2ST VAD flush failed")
                if self._vad_active:
                    self._queue.put_nowait(_END)
                    self._vad_active = False
                    await self._send({"type": "vad", "active": False})
                self._queue.put_nowait(_STOP)
                if self._processor_task is not None:
                    try:
                        await asyncio.wait_for(self._processor_task, timeout=60.0)
                    except asyncio.TimeoutError:
                        if not self._processor_task.done():
                            self._processor_task.cancel()
                            with suppress(Exception, asyncio.CancelledError):
                                await self._processor_task
                        await self._send(
                            {
                                "type": "error",
                                "message": "SimulS2ST 收尾超时，可能还有结果未返回。",
                            }
                        )
                if not self._done_sent:
                    await self._send({"type": "done"})
            else:
                self._closed = True
                if self._processor_task is not None and not self._processor_task.done():
                    self._processor_task.cancel()
                    with suppress(Exception, asyncio.CancelledError):
                        await self._processor_task
                with suppress(Exception):
                    if self._initial_utterance is not None:
                        await self._initial_utterance.close()
                        self._initial_utterance = None
            self._closed = True

"""Bridge the browser's streaming protocol to the SeamlessStreaming server.

The end-to-end model runs in its own Python 3.9 environment because its
fairseq2 stack does not coexist with the cascade services.  The gateway talks
to that service over the local Socket.IO interface and relays 16 kHz PCM,
translation text and generated speech to the existing browser UI.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
import uuid
from contextlib import suppress
from typing import Any

import numpy as np
import socketio
from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect

log = logging.getLogger("simul.e2e")

MODEL_SAMPLE_RATE = 16_000
SILENCE_FOR_FLUSH_SECONDS = 2.0
E2E_MODEL_NAME = "SeamlessStreaming"
# The browser capture worklet emits 512-sample (32 ms) frames.  The
# SeamlessStreaming streaming policy degrades badly when it is fed frames that
# small (repeated partial words), while 200 ms batches behave well.  Aggregate
# in the gateway without changing the cascade path's low-latency framing.
E2E_INPUT_BATCH_BYTES = 6400


class E2ESession:
    def __init__(
        self,
        websocket: WebSocket,
        target_code: str,
        base_url: str,
    ) -> None:
        self.ws = websocket
        self.target_code = target_code
        self.base_url = base_url.rstrip("/")
        self._client_id = f"simul-{uuid.uuid4()}"
        self._sio = socketio.AsyncClient(
            reconnection=False,
            logger=False,
            engineio_logger=False,
        )
        self._send_lock = asyncio.Lock()
        self._closed = False
        self._next_id = 0
        self._entry_id: int | None = None
        self._entry_text = ""
        self._final_text = False
        self._final_speech = False
        self._entry_closed = False
        self._audio_started = False
        self._audio_ended = False
        self._input_buffer = bytearray()
        self._last_audio_activity = 0.0
        self._sio.on("translation_text", self._on_text)
        self._sio.on("translation_speech", self._on_speech)
        self._sio.on("server_exception", self._on_server_exception)
        self._sio.on("disconnect", self._on_disconnect)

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

    def _ensure_entry(self) -> int:
        if self._entry_id is None or self._entry_closed:
            self._next_id += 1
            self._entry_id = self._next_id
            self._entry_text = ""
            self._final_text = False
            self._final_speech = False
            self._entry_closed = False
            self._audio_started = False
            self._audio_ended = False
        return self._entry_id

    def _maybe_close_entry(self) -> None:
        if self._final_text and self._final_speech:
            self._entry_closed = True

    def _append_text(self, text: str) -> str:
        """Join streaming text chunks; CJK targets need no inserted spaces."""
        text = text.strip()
        if not text:
            return self._entry_text
        if not self._entry_text:
            self._entry_text = text
        elif self.target_code in {"cmn", "jpn", "kor"}:
            self._entry_text += text
        else:
            self._entry_text = f"{self._entry_text.rstrip()} {text}"
        return self._entry_text

    async def _on_text(self, data: dict[str, Any]) -> None:
        if self._closed:
            return
        text = str(data.get("payload") or "").strip()
        eos = bool(data.get("eos"))
        entry_id = self._ensure_entry()
        if text:
            self._append_text(text)
            await self._send(
                {
                    "type": "translation",
                    "id": entry_id,
                    "text": self._entry_text,
                    "same_language": False,
                }
            )
        if eos:
            self._final_text = True
            self._maybe_close_entry()

    async def _on_speech(self, data: dict[str, Any]) -> None:
        if self._closed:
            return
        payload = data.get("payload") or []
        if not payload:
            return
        eos = bool(data.get("eos"))
        entry_id = self._ensure_entry()
        samples = np.asarray(payload, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return
        pcm16 = (
            np.clip(samples, -1.0, 1.0) * 32767.0
        ).astype("<i2").tobytes()
        if not self._audio_started:
            self._audio_started = True
            await self._send(
                {
                    "type": "tts_start",
                    "id": entry_id,
                    "backend": "seamless",
                }
            )
        # Keep individual WebSocket frames modest while preserving order.
        frame_bytes = 8192 * 2
        for offset in range(0, len(pcm16), frame_bytes):
            chunk = pcm16[offset : offset + frame_bytes]
            await self._send(
                {
                    "type": "pcm",
                    "id": entry_id,
                    "data": base64.b64encode(chunk).decode("ascii"),
                    "sample_rate": MODEL_SAMPLE_RATE,
                    "channels": 1,
                }
            )
        self._last_audio_activity = time.monotonic()
        if eos:
            self._final_speech = True
            await self._send(
                {
                    "type": "tts_end",
                    "id": entry_id,
                    "backend": "seamless",
                }
            )
            self._audio_ended = True
            self._maybe_close_entry()

    async def _on_server_exception(self, data: Any) -> None:
        log.warning("Seamless server exception: %s", data)
        await self._send(
            {"type": "error", "message": "端到端服务发生错误，请查看服务日志。"}
        )

    async def _on_disconnect(self, *args: Any) -> None:
        if not self._closed:
            log.warning("Seamless Socket.IO disconnected: %s", args)
            await self._send(
                {"type": "error", "message": "与端到端服务的连接已断开。"}
            )
            self._closed = True

    async def _connect(self) -> None:
        url = f"{self.base_url}?clientID={self._client_id}"
        await self._sio.connect(
            url,
            socketio_path="/ws/socket.io",
            transports=["websocket"],
            wait_timeout=10,
        )
        join = await self._sio.call(
            "join_room",
            (
                self._client_id,
                None,
                {"roles": ["speaker", "listener"], "lockServerName": None},
            ),
            timeout=30,
        )
        if not join or join.get("status") == "error":
            raise RuntimeError(f"无法加入端到端房间：{join}")
        dynamic = await self._sio.call(
            "set_dynamic_config",
            {"targetLanguage": self.target_code, "expressive": None},
            timeout=30,
        )
        if not dynamic or dynamic.get("status") != "ok":
            raise RuntimeError(f"无法设置端到端目标语言：{dynamic}")
        configured = await self._sio.call(
            "configure_stream",
            {
                "event": "config",
                "rate": MODEL_SAMPLE_RATE,
                "model_name": E2E_MODEL_NAME,
                "debug": False,
                "async_processing": True,
                "buffer_limit": 30,
                "model_type": "s2s&t",
            },
            timeout=30,
        )
        if not configured or configured.get("status") != "ok":
            raise RuntimeError(f"无法配置端到端模型：{configured}")

    async def _finish(self, *, stopped: bool) -> None:
        if stopped:
            await self._status("finishing", "正在处理剩余语音…")
            if self._input_buffer:
                await self._sio.emit("incoming_audio", bytes(self._input_buffer))
                self._input_buffer.clear()
            silence = b"\x00\x00" * MODEL_SAMPLE_RATE * 2
            for offset in range(0, len(silence), 6400):
                with suppress(Exception):
                    await self._sio.emit(
                        "incoming_audio", silence[offset : offset + 6400]
                    )
            # Give the server VAD time to emit the final text/speech events.
            await asyncio.sleep(SILENCE_FOR_FLUSH_SECONDS)
            if (
                self._audio_started
                and not self._audio_ended
                and self._entry_id is not None
            ):
                await self._send(
                    {
                        "type": "tts_end",
                        "id": self._entry_id,
                        "backend": "seamless",
                    }
                )
                self._audio_ended = True
        with suppress(Exception):
            await self._sio.call("stop_stream", timeout=10)
        if stopped:
            await self._send({"type": "done"})

    async def run(self) -> None:
        try:
            await self._connect()
        except Exception as exc:  # noqa: BLE001
            log.exception("could not connect to SeamlessStreaming")
            await self._send(
                {"type": "error", "message": f"端到端服务连接失败：{exc}"}
            )
            with suppress(Exception):
                await self._sio.disconnect()
            return

        await self._send(
            {
                "type": "ready",
                "sample_rate": MODEL_SAMPLE_RATE,
                "source_lang": "auto",
                "target_lang": self.target_code,
                "speaker": None,
                "tts": True,
                "tts_mode": "stream",
                "pcm_stream": True,
                "mode": "e2e",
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
                    self._input_buffer.extend(payload)
                    while len(self._input_buffer) >= E2E_INPUT_BATCH_BYTES:
                        chunk = bytes(
                            self._input_buffer[:E2E_INPUT_BATCH_BYTES]
                        )
                        del self._input_buffer[:E2E_INPUT_BATCH_BYTES]
                        await self._sio.emit("incoming_audio", chunk)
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
        finally:
            await self._finish(stopped=stopped)
            self._closed = True
            with suppress(Exception):
                await self._sio.disconnect()

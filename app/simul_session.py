"""Bridge the browser's streaming protocol to the SimulS2ST-Omni demo server.

SimulS2ST-Omni runs in its own Python 3.12 environment and exposes a binary
WebSocket protocol on 127.0.0.1:8766.  This adapter deliberately stays thin:
it feeds 16 kHz PCM to the model, relays 24 kHz PCM / text to the existing
browser player, and maps the bilingual target language to the model's
``zh2en`` / ``en2zh`` direction.

The model only performs one direction per session.  Unlike SeamlessStreaming
there is no source-language auto detection and no speaker/voice selection.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from contextlib import suppress
from typing import Any

from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.client import connect

from .languages import SIMUL_DIRECTIONS

log = logging.getLogger("simul.simul")

MODEL_SAMPLE_RATE = 16_000
OUTPUT_SAMPLE_RATE = 24_000
SIMUL_LATENCY_MULTIPLIER = 2
# The browser capture worklet emits 512-sample (32 ms) frames.  Feed the model
# in 200 ms batches, matching the gateway's existing streaming cadence.
SIMUL_INPUT_BATCH_BYTES = 6400

TYPE_JSON = 0x00
TYPE_PCM = 0x01
TYPE_TEXT = 0x02
TYPE_EOS = 0x03


def _pack_frame(frame_type: int, payload: bytes = b"") -> bytes:
    return bytes((frame_type,)) + payload


def _pack_json(obj: dict[str, Any]) -> bytes:
    return _pack_frame(TYPE_JSON, json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _pack_pcm(payload: bytes) -> bytes:
    return _pack_frame(TYPE_PCM, payload)


def _pack_eos() -> bytes:
    return _pack_frame(TYPE_EOS)


class SimulSession:
    """Relay one browser session to the SimulS2ST-Omni WebSocket server."""

    def __init__(
        self,
        websocket: WebSocket,
        target_code: str,
        url: str,
        *,
        latency_multiplier: int = SIMUL_LATENCY_MULTIPLIER,
    ) -> None:
        if target_code not in SIMUL_DIRECTIONS:
            raise ValueError(f"SimulS2ST does not support target: {target_code}")
        self.ws = websocket
        self.target_code = target_code
        self.url = url
        self.direction = SIMUL_DIRECTIONS[target_code]
        self.source_lang = "zh" if self.direction == "zh2en" else "en"
        self.latency_multiplier = int(latency_multiplier)

        self._send_lock = asyncio.Lock()
        self._closed = False
        self._entry_id = 1
        self._entry_text = ""
        self._audio_started = False
        self._audio_ended = False
        self._finalized = False
        self._input_buffer = bytearray()
        self._server_done = asyncio.Event()
        self._recv_task: asyncio.Task | None = None
        self._upstream: Any = None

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
        if self._closed:
            return
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError:
            return
        combined = self._append_text(text)
        if not combined:
            return
        await self._send(
            {
                "type": "translation",
                "id": self._entry_id,
                "text": combined,
                "same_language": False,
            }
        )

    async def _on_pcm(self, payload: bytes) -> None:
        if self._closed or not payload:
            return
        if len(payload) % 2:
            payload = payload[:-1]
        if not payload:
            return
        if not self._audio_started:
            self._audio_started = True
            await self._send(
                {
                    "type": "tts_start",
                    "id": self._entry_id,
                    "backend": "simul",
                }
            )
        frame_bytes = 8192 * 2
        for offset in range(0, len(payload), frame_bytes):
            chunk = payload[offset : offset + frame_bytes]
            await self._send(
                {
                    "type": "pcm",
                    "id": self._entry_id,
                    "data": base64.b64encode(chunk).decode("ascii"),
                    "sample_rate": OUTPUT_SAMPLE_RATE,
                    "channels": 1,
                }
            )

    async def _finish_to_browser(self) -> None:
        """Send tts_end + done once, after all relayed audio."""
        if self._finalized or self._closed:
            return
        self._finalized = True
        if self._audio_started and not self._audio_ended:
            await self._send(
                {
                    "type": "tts_end",
                    "id": self._entry_id,
                    "backend": "simul",
                }
            )
            self._audio_ended = True
        await self._send({"type": "done"})

    async def _recv_loop(self) -> None:
        upstream = self._upstream
        if upstream is None:
            return
        try:
            async for message in upstream:
                if self._closed:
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
                        log.warning("SimulS2ST server error: %s", message_text)
                        await self._send(
                            {"type": "error", "message": message_text}
                        )
                        await self._finish_to_browser()
                        self._server_done.set()
                        break
                    if data.get("done"):
                        await self._finish_to_browser()
                        self._server_done.set()
                        break
                # Other JSON events are timing/diagnostics only.
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            if not self._closed:
                log.warning("SimulS2ST receive failed: %s", exc)
                await self._send(
                    {"type": "error", "message": "与 SimulS2ST 服务的连接已断开。"}
                )
                await self._finish_to_browser()
                self._server_done.set()
        else:
            if not self._closed and not self._server_done.is_set():
                log.info("SimulS2ST stream ended without done")
                await self._send(
                    {"type": "error", "message": "SimulS2ST 服务提前结束了会话。"}
                )
                await self._finish_to_browser()
                self._server_done.set()

    async def _connect(self) -> None:
        upstream = await connect(
            self.url,
            max_size=None,
            open_timeout=10,
            close_timeout=5,
        )
        self._upstream = upstream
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

    async def _flush_input(self, upstream: Any) -> None:
        if self._input_buffer:
            await upstream.send(_pack_pcm(bytes(self._input_buffer)))
            self._input_buffer.clear()

    async def run(self) -> None:
        try:
            await self._connect()
        except Exception as exc:  # noqa: BLE001
            log.exception("could not connect to SimulS2ST")
            await self._send(
                {"type": "error", "message": f"SimulS2ST 服务连接失败：{exc}"}
            )
            self._closed = True
            with suppress(Exception):
                if self._upstream is not None:
                    await self._upstream.close()
            return

        upstream = self._upstream
        await self._send(
            {
                "type": "ready",
                "sample_rate": MODEL_SAMPLE_RATE,
                "source_lang": self.source_lang,
                "target_lang": self.target_code,
                "speaker": None,
                "tts": True,
                "tts_mode": "stream",
                "mode": "simul",
            }
        )
        await self._status("listening", "正在聆听…")
        self._recv_task = asyncio.create_task(self._recv_loop())

        stopped = False
        try:
            while True:
                message = await self.ws.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                payload = message.get("bytes")
                if payload is not None:
                    self._input_buffer.extend(payload)
                    while len(self._input_buffer) >= SIMUL_INPUT_BATCH_BYTES:
                        chunk = bytes(self._input_buffer[:SIMUL_INPUT_BATCH_BYTES])
                        del self._input_buffer[:SIMUL_INPUT_BATCH_BYTES]
                        await upstream.send(_pack_pcm(chunk))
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
            if stopped:
                await self._status("finishing", "正在处理剩余语音…")
                try:
                    async with asyncio.timeout(10):
                        await self._flush_input(upstream)
                        await upstream.send(_pack_eos())
                except Exception as exc:  # noqa: BLE001
                    log.warning("SimulS2ST stop send failed: %s", exc)
                try:
                    await asyncio.wait_for(self._server_done.wait(), timeout=60.0)
                except asyncio.TimeoutError:
                    log.warning("SimulS2ST finalization timed out")
                    await self._send(
                        {
                            "type": "error",
                            "message": "SimulS2ST 收尾超时，可能还有结果未返回。",
                        }
                    )
                if self._recv_task is not None:
                    with suppress(Exception, asyncio.CancelledError):
                        await asyncio.wait_for(self._recv_task, timeout=5.0)
                await self._finish_to_browser()
            else:
                self._closed = True
            if self._recv_task is not None and not self._recv_task.done():
                self._recv_task.cancel()
                with suppress(Exception, asyncio.CancelledError):
                    await self._recv_task
            with suppress(Exception):
                await upstream.close()
            self._closed = True

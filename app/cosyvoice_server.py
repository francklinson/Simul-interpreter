"""Optional CosyVoice3 TTS service for the cascade dialect / voice-clone mode.

Runs in the dedicated CosyVoice environment (Python + transformers 4.51.3).
The gateway talks to ``POST /synthesize`` and consumes raw 24 kHz s16le PCM.
"""

from __future__ import annotations

import base64
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Iterator

import numpy as np
import torch
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from .cosyvoice_catalog import (
    COSYVOICE_DIALECTS,
    COSYVOICE_LANGUAGES,
    dialect_instruct,
    parse_cosyvoice_target,
)

logging.basicConfig(
    level=os.environ.get("COSYVOICE_LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("simul.cosyvoice")

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPO = Path.home() / "Audio" / "cascade-research" / "repos" / "CosyVoice"
DEFAULT_WEIGHTS = (
    Path.home()
    / "Audio"
    / "cascade-research"
    / "weights"
    / "Fun-CosyVoice3-0.5B-2512"
)
REPO = Path(os.environ.get("COSYVOICE_REPO", str(DEFAULT_REPO))).expanduser()
WEIGHTS = Path(os.environ.get("COSYVOICE_WEIGHTS", str(DEFAULT_WEIGHTS))).expanduser()
DEFAULT_PROMPT = Path(
    os.environ.get(
        "COSYVOICE_DEFAULT_PROMPT", str(REPO / "asset" / "zero_shot_prompt.wav")
    )
).expanduser()
_CONFIGURED_PROMPT_DIR = os.environ.get("COSYVOICE_PROMPT_DIR", "").strip()
if _CONFIGURED_PROMPT_DIR:
    PROMPT_DIR = Path(_CONFIGURED_PROMPT_DIR).expanduser()
    PROMPT_DIR.mkdir(parents=True, exist_ok=True)
    _OWN_PROMPT_DIR = False
else:
    PROMPT_DIR = Path(tempfile.mkdtemp(prefix="simul-cosyvoice-prompts-"))
    _OWN_PROMPT_DIR = True
try:
    PROMPT_DIR.chmod(0o700)
except OSError:  # pragma: no cover - best effort on unusual filesystems
    pass

# The repository must be importable for cosyvoice.* and matcha.*; the wrapper
# script also sets PYTHONPATH so torch/transformers come from the right env.
for extra in (REPO, REPO / "third_party" / "Matcha-TTS"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

try:
    import pykakasi
except Exception:  # pragma: no cover - optional dependency
    pykakasi = None  # type: ignore[assignment]

MODEL: Any = None
LOAD_SECONDS: float | None = None
VAULT_LOCK = threading.Lock()
KAKASI = pykakasi.kakasi() if pykakasi is not None else None
SAMPLE_RATE = 24000


def _to_katakana(text: str) -> str:
    if KAKASI is None:
        return text
    try:
        return "".join(item.get("kana", "") for item in KAKASI.convert(text))
    except Exception:  # noqa: BLE001
        return text


def _prompt_path(prompt_audio: str | None) -> tuple[Path, bool]:
    """Resolve reference audio; uploaded prompts live only for one request.

    The clone reference is written to a private 0700 directory as a 0600 file
    and unlinked in the synthesis path's ``finally`` block.  It is never
    reused across sessions or keyed by content in a shared directory.
    """
    if not prompt_audio:
        if not DEFAULT_PROMPT.exists():
            raise HTTPException(status_code=503, detail=f"默认参考音频不存在：{DEFAULT_PROMPT}")
        return DEFAULT_PROMPT, False
    if len(prompt_audio) > 16_000_000:
        raise HTTPException(status_code=413, detail="克隆参考音频过大")
    try:
        raw = base64.b64decode(prompt_audio, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="克隆参考音频不是有效的 base64") from exc
    if len(raw) < 256 or len(raw) > 8_000_000:
        raise HTTPException(status_code=400, detail="克隆参考音频长度不合法")
    fd, name = tempfile.mkstemp(prefix="prompt-", suffix=".wav", dir=PROMPT_DIR)
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        os.chmod(path, 0o600)
        import soundfile as sf

        sf.info(str(path))
    except Exception as exc:  # noqa: BLE001
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="克隆参考音频不是可解码的音频") from exc
    return path, True


def _pcm_bytes(tensor: torch.Tensor) -> bytes:
    arr = tensor.detach().to(torch.float32).clamp(-1.0, 1.0).cpu().numpy()
    return (arr.reshape(-1) * 32767.0).astype("<i2").tobytes()


def _load_model() -> None:
    global MODEL, LOAD_SECONDS
    if MODEL is not None:
        return
    if not (WEIGHTS / "cosyvoice3.yaml").exists():
        raise RuntimeError(f"CosyVoice3 权重缺少 cosyvoice3.yaml：{WEIGHTS}")
    started = time.perf_counter()
    from cosyvoice.cli.cosyvoice import AutoModel

    log.info("loading CosyVoice3 from %s", WEIGHTS)
    MODEL = AutoModel(model_dir=str(WEIGHTS))
    LOAD_SECONDS = round(time.perf_counter() - started, 2)
    log.info("CosyVoice3 ready in %.1fs (sample_rate=%s)", LOAD_SECONDS, MODEL.sample_rate)
    # Warm CUDA graphs / tokenizer paths so the first live request is not slow.
    try:
        for _ in MODEL.inference_cross_lingual(
            "You are a helpful assistant.<|endofprompt|>你好，这是一次预热。",
            str(DEFAULT_PROMPT),
            stream=False,
        ):
            pass
        log.info("CosyVoice3 warmup completed")
    except Exception:  # noqa: BLE001
        log.exception("CosyVoice3 warmup failed (service will still try)")


def _synthesize_iter(
    text: str,
    target_lang: str,
    dialect: str,
    prompt: Path,
) -> Iterator[bytes]:
    """Yield PCM chunks; caller must hold VAULT_LOCK."""
    if MODEL is None:
        raise RuntimeError("CosyVoice3 model is not loaded")
    if dialect:
        instruct = dialect_instruct(dialect)
        gen = MODEL.inference_instruct2(text, instruct, str(prompt), stream=True)
    else:
        tts_text = _to_katakana(text) if target_lang == "ja" else text
        gen = MODEL.inference_cross_lingual(
            "You are a helpful assistant.<|endofprompt|>" + tts_text,
            str(prompt),
            stream=True,
        )
    for item in gen:
        speech = item.get("tts_speech")
        if speech is not None and speech.numel() > 0:
            yield _pcm_bytes(speech)


class SynthesizeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    target_lang: str = Field(default="zh")
    dialect: str = Field(default="")
    prompt_audio: str | None = Field(default=None)
    stream: bool = Field(default=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await __import__("asyncio").to_thread(_load_model)
        app.state.ready = True
    except Exception as exc:  # noqa: BLE001
        log.exception("failed to load CosyVoice3")
        app.state.ready = False
        app.state.error = str(exc)
    yield
    if _OWN_PROMPT_DIR:
        shutil.rmtree(PROMPT_DIR, ignore_errors=True)


app = FastAPI(title="Local CosyVoice3 TTS", lifespan=lifespan)
app.state.ready = False
app.state.error = ""


@app.get("/health")
def health() -> dict[str, Any]:
    vram = None
    if torch.cuda.is_available():
        vram = round(torch.cuda.memory_allocated() / (1024 * 1024), 1)
    return {
        "ready": bool(app.state.ready and MODEL is not None),
        "model": "Fun-CosyVoice3-0.5B-2512",
        "sample_rate": SAMPLE_RATE,
        "device": "cuda" if torch.cuda.is_available() else "cpu",
        "load_seconds": LOAD_SECONDS,
        "vram_allocated_mib": vram,
        "languages": [item["code"] for item in COSYVOICE_LANGUAGES],
        "dialects": [item["id"] for item in COSYVOICE_DIALECTS],
        "error": app.state.error or None,
    }


@app.post("/synthesize")
async def synthesize(request: SynthesizeRequest) -> Response:
    if not (app.state.ready and MODEL is not None):
        raise HTTPException(status_code=503, detail="CosyVoice3 模型尚未就绪")
    text = request.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="合成文本为空")
    try:
        target_code, dialect_id = parse_cosyvoice_target(request.target_lang, request.dialect)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    prompt, temporary_prompt = _prompt_path(request.prompt_audio)
    headers = {
        "X-Sample-Rate": str(SAMPLE_RATE),
        "X-Channels": "1",
        "X-Audio-Format": "pcm_s16le",
        "Cache-Control": "no-store",
    }
    log.info(
        "synthesize target=%s dialect=%s chars=%d clone=%s",
        target_code,
        dialect_id or "-",
        len(text),
        bool(request.prompt_audio),
    )

    def gen() -> Iterator[bytes]:
        acquired = False
        try:
            VAULT_LOCK.acquire()
            acquired = True
            yield from _synthesize_iter(text, target_code, dialect_id, prompt)
        except Exception as exc:  # noqa: BLE001
            log.exception("CosyVoice3 synthesis failed")
            # Headers may already be sent; the gateway will report a truncated
            # stream as an error if no usable audio arrived.
            if isinstance(exc, HTTPException):
                raise
            raise RuntimeError(str(exc)) from exc
        finally:
            if acquired:
                VAULT_LOCK.release()
            if temporary_prompt:
                try:
                    prompt.unlink(missing_ok=True)
                except OSError:
                    log.warning("could not remove temporary clone prompt", exc_info=True)

    if request.stream:
        return StreamingResponse(gen(), media_type="audio/L16", headers=headers)
    chunks = list(gen())
    return Response(content=b"".join(chunks), media_type="audio/L16", headers=headers)


def main() -> None:
    import uvicorn

    host = os.environ.get("COSYVOICE_HOST", "127.0.0.1")
    port = int(os.environ.get("COSYVOICE_PORT", "8095"))
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()

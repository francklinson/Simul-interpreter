"""GPU model wrappers for Qwen3-ASR and Qwen3-TTS."""

from __future__ import annotations

import io
import logging
import os
import threading
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
import torch

from .languages import LANGUAGES, VOICES, code_from_asr_language

log = logging.getLogger("simul.engine")

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models"
SAMPLE_RATE = 16000


def _wav_bytes(wav: np.ndarray, sample_rate: int) -> bytes:
    data: np.ndarray = np.asarray(wav, dtype=np.float32).reshape(-1)
    data = np.nan_to_num(data, nan=0.0, posinf=1.0, neginf=-1.0)
    data = np.clip(data, -1.0, 1.0)
    pcm = (data * 32767.0).astype(np.int16)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(sample_rate))
        handle.writeframes(pcm.tobytes())
    return buffer.getvalue()


class AppEngine:
    """Loads Qwen3-ASR and Qwen3-TTS and exposes blocking inference calls."""

    def __init__(self, *, device: str | None = None) -> None:
        self.device = device or os.environ.get("SIMUL_DEVICE", "cuda:0")
        self.asr_path = Path(
            os.environ.get("SIMUL_ASR_MODEL", str(MODELS / "Qwen3-ASR-0.6B"))
        )
        self.tts_path = Path(
            os.environ.get(
                "SIMUL_TTS_MODEL",
                str(MODELS / "Qwen3-TTS-12Hz-0.6B-CustomVoice"),
            )
        )
        self.asr: Any = None
        self.tts: Any = None
        self.tts_sample_rate = 24000
        self._lock = threading.Lock()
        self.ready = False
        self.load_seconds: dict[str, float] = {}

    def load(self) -> None:
        if self.ready:
            return
        from qwen_asr import Qwen3ASRModel
        from qwen_tts import Qwen3TTSModel

        log.info("loading ASR from %s", self.asr_path)
        started = time.perf_counter()
        self.asr = Qwen3ASRModel.from_pretrained(
            str(self.asr_path),
            dtype=torch.bfloat16,
            device_map=self.device,
            max_inference_batch_size=1,
            max_new_tokens=512,
        )
        self.load_seconds["asr"] = time.perf_counter() - started
        log.info("ASR ready in %.1fs", self.load_seconds["asr"])

        log.info("loading TTS from %s", self.tts_path)
        started = time.perf_counter()
        self.tts = Qwen3TTSModel.from_pretrained(
            str(self.tts_path),
            dtype=torch.bfloat16,
            device_map=self.device,
        )
        self.tts_sample_rate = 24000
        self.load_seconds["tts"] = time.perf_counter() - started
        log.info("TTS ready in %.1fs", self.load_seconds["tts"])
        self.ready = True

    def info(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "device": self.device,
            "asr": self.asr_path.name,
            "tts": self.tts_path.name,
            "tts_sample_rate": self.tts_sample_rate,
            "load_seconds": self.load_seconds,
        }

    def transcribe(
        self, wav: np.ndarray, source_code: str
    ) -> tuple[str, str | None, str | None]:
        """Return (text, reported_language_name, canonical_language_code)."""
        if not self.ready:
            raise RuntimeError("ASR model is not loaded")
        language = (
            None
            if source_code == "auto"
            else LANGUAGES[source_code].asr_name
        )
        audio = np.asarray(wav, dtype=np.float32).reshape(-1)
        with self._lock, torch.inference_mode():
            result = self.asr.transcribe(
                audio=(audio, SAMPLE_RATE),
                language=language,
            )[0]
        text = (result.text or "").strip()
        reported = (result.language or "").strip() or None
        return text, reported, code_from_asr_language(reported) or (
            source_code if source_code != "auto" else None
        )

    def synthesize(
        self, text: str, target_code: str, speaker: str | None = None
    ) -> bytes:
        if not self.ready:
            raise RuntimeError("TTS model is not loaded")
        language_info = LANGUAGES[target_code]
        language_name = language_info.tts_name
        if not language_name:
            raise ValueError(f"TTS does not support target language: {target_code}")
        speaker = speaker or language_info.default_voice or "Vivian"
        speaker = speaker.strip()
        valid = {v["id"] for v in VOICES}
        if speaker not in valid:
            raise ValueError(f"Unknown voice: {speaker}")
        text = " ".join(text.split())
        if not text:
            raise ValueError("No text to synthesize")
        with self._lock, torch.inference_mode():
            wavs, sr = self.tts.generate_custom_voice(
                text=text,
                speaker=speaker,
                language=language_name,
            )
        if not wavs:
            raise RuntimeError("TTS returned no audio")
        self.tts_sample_rate = int(sr)
        return _wav_bytes(wavs[0], self.tts_sample_rate)

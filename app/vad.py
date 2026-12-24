"""Streaming voice activity detection with a tiny state machine.

Silero VAD is used frame by frame.  The state machine keeps a short pre-roll
buffer, waits for a little silence before closing an utterance, and hard-caps
very long utterances so the voice pipeline can stay responsive.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Literal

import numpy as np
import torch
from silero_vad import load_silero_vad

SAMPLE_RATE = 16000
FRAME_SAMPLES = 512
FRAME_MS = FRAME_SAMPLES / SAMPLE_RATE * 1000.0


@dataclass
class VadEvent:
    kind: Literal["start", "segment"]
    audio: np.ndarray | None = None
    duration_s: float = 0.0


class StreamingVad:
    def __init__(
        self,
        *,
        start_threshold: float = 0.50,
        end_threshold: float = 0.35,
        start_frames: int = 2,
        min_silence_ms: int = 550,
        min_speech_ms: int = 300,
        max_speech_ms: int = 5500,
        pre_roll_ms: int = 280,
        speech_pad_ms: int = 120,
    ) -> None:
        self.start_threshold = start_threshold
        self.end_threshold = end_threshold
        self.start_frames = start_frames
        self.min_silence_frames = max(1, round(min_silence_ms / FRAME_MS))
        self.min_speech_samples = int(min_speech_ms * SAMPLE_RATE / 1000)
        self.max_speech_frames = max(1, round(max_speech_ms / FRAME_MS))
        self.pad_frames = max(0, round(speech_pad_ms / FRAME_MS))
        self.pre_roll_frames = max(1, round(pre_roll_ms / FRAME_MS))

        self._model = load_silero_vad(onnx=True, sampling_rate=SAMPLE_RATE)
        self._pending: np.ndarray = np.empty(0, dtype=np.float32)
        self._ring: deque[np.ndarray] = deque(maxlen=self.pre_roll_frames)
        self._candidate: deque[np.ndarray] = deque(maxlen=max(2, start_frames))
        self._active = False
        self._segment: list[np.ndarray] = []
        self._last_speech_frame = -1
        self._silence_frames = 0
        self._skip_pre_roll = False
        self._speech_frames = 0
        self._last_probability = 0.0
        self._model.reset_states()

    def reset(self) -> None:
        self._pending = np.empty(0, dtype=np.float32)
        self._ring.clear()
        self._candidate.clear()
        self._active = False
        self._segment.clear()
        self._last_speech_frame = -1
        self._silence_frames = 0
        self._skip_pre_roll = False
        self._speech_frames = 0
        self._model.reset_states()

    def _speech_probability(self, frame: np.ndarray) -> float:
        tensor = torch.from_numpy(frame).unsqueeze(0)
        with torch.inference_mode():
            return float(self._model(tensor, SAMPLE_RATE).item())

    def _finalize(self, events: list[VadEvent], *, trim: bool) -> None:
        if not self._segment:
            return
        frames = self._segment
        if trim and self._last_speech_frame >= 0:
            end = min(len(frames), self._last_speech_frame + 1 + self.pad_frames)
            frames = frames[: max(end, 1)]
        audio = np.concatenate(frames).astype(np.float32, copy=False)
        if audio.shape[0] >= self.min_speech_samples:
            events.append(
                VadEvent("segment", audio=audio, duration_s=audio.shape[0] / SAMPLE_RATE)
            )
        self._active = False
        self._segment = []
        self._last_speech_frame = -1
        self._silence_frames = 0
        self._speech_frames = 0

    def _process_frame(self, frame: np.ndarray, events: list[VadEvent]) -> None:
        frame = np.ascontiguousarray(frame, dtype=np.float32)
        prob = self._speech_probability(frame)
        self._last_probability = prob
        self._ring.append(frame)

        if not self._active:
            if prob >= self.start_threshold:
                self._candidate.append(frame)
                if len(self._candidate) >= self.start_frames:
                    if self._skip_pre_roll:
                        seed = list(self._candidate)[-self.start_frames :]
                    else:
                        seed = list(self._ring)
                    self._skip_pre_roll = False
                    self._segment = seed
                    self._last_speech_frame = len(seed) - 1
                    self._silence_frames = 0
                    self._speech_frames = len(seed)
                    self._active = True
                    self._candidate.clear()
                    events.append(VadEvent("start"))
            else:
                self._candidate.clear()
            return

        # Active speech.
        self._segment.append(frame)
        self._speech_frames += 1
        if prob >= self.end_threshold:
            self._silence_frames = 0
            self._last_speech_frame = len(self._segment) - 1
        else:
            self._silence_frames += 1

        if self._silence_frames >= self.min_silence_frames:
            self._finalize(events, trim=True)
            return

        if self._speech_frames >= self.max_speech_frames:
            self._finalize(events, trim=False)
            # Continuous speech starts a new segment on the next frames.
            self._skip_pre_roll = True

    def feed(self, audio: np.ndarray) -> list[VadEvent]:
        """Consume float32 audio at 16 kHz and return VAD events."""
        if audio.size == 0:
            return []
        data: np.ndarray = np.concatenate(
            (self._pending, np.asarray(audio, dtype=np.float32).reshape(-1))
        )
        usable = (data.shape[0] // FRAME_SAMPLES) * FRAME_SAMPLES
        events: list[VadEvent] = []
        for offset in range(0, usable, FRAME_SAMPLES):
            self._process_frame(data[offset : offset + FRAME_SAMPLES], events)
        self._pending = data[usable:]
        return events

    def flush(self) -> list[VadEvent]:
        """Finish the current utterance (used when the user presses Stop)."""
        events: list[VadEvent] = []
        if self._pending.size:
            padded = np.zeros(FRAME_SAMPLES, dtype=np.float32)
            padded[: self._pending.size] = self._pending
            self._pending = np.empty(0, dtype=np.float32)
            self._process_frame(padded, events)
        if self._active:
            self._finalize(events, trim=False)
            self._skip_pre_roll = True
        return events

    @property
    def last_probability(self) -> float:
        return self._last_probability

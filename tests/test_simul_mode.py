import asyncio
import base64
import unittest
from collections import deque

from app.languages import (
    SIMUL_DIRECTIONS,
    SIMUL_TARGET_CODES,
    SIMUL_TARGET_LANGUAGES,
)
from app.simul_session import SimulSession, SimulUtterance, _END
from app.vad import VadEvent


class _FakeWebSocket:
    def __init__(self) -> None:
        self.messages = []

    async def send_json(self, payload) -> None:
        self.messages.append(payload)


class _FakeSend:
    def __init__(self) -> None:
        self.messages = []

    async def __call__(self, payload) -> bool:
        self.messages.append(payload)
        return True


class _ScriptedVad:
    """Minimal StreamingVad stand-in for frame-gating tests."""

    pre_roll_frames = 2
    end_threshold = 0.35

    def __init__(self, steps) -> None:
        self.steps = list(steps)
        self.last_probability = 0.0

    def feed(self, audio):
        probability, kind = self.steps.pop(0)
        self.last_probability = probability
        return [VadEvent(kind)] if kind else []

    def flush(self):
        return []


def _frame(index: int) -> bytes:
    return (index.to_bytes(2, "little")) * 512


class SimulTargetTests(unittest.TestCase):
    def test_bilingual_targets_and_directions(self) -> None:
        self.assertEqual(SIMUL_TARGET_CODES, ["eng", "cmn"])
        self.assertEqual(SIMUL_DIRECTIONS, {"eng": "zh2en", "cmn": "en2zh"})
        self.assertEqual(len(SIMUL_TARGET_LANGUAGES), 2)
        self.assertTrue(all(item["label"] for item in SIMUL_TARGET_LANGUAGES))


class SimulUtteranceTests(unittest.IsolatedAsyncioTestCase):
    async def test_english_chunks_are_spaced(self) -> None:
        send = _FakeSend()
        utterance = SimulUtterance("eng", "ws://127.0.0.1:8766", 1, send)
        await utterance._on_text(b"Nice to")
        await utterance._on_text(b"meet you.")

        translations = [m for m in send.messages if m["type"] == "translation"]
        self.assertEqual(
            [m["text"] for m in translations],
            ["Nice to", "Nice to meet you."],
        )
        self.assertEqual(utterance.direction, "zh2en")

    async def test_chinese_chunks_are_concatenated(self) -> None:
        send = _FakeSend()
        utterance = SimulUtterance("cmn", "ws://127.0.0.1:8766", 2, send)
        await utterance._on_text("今天天气很好。我们".encode("utf-8"))
        await utterance._on_text("去公园散步吧。".encode("utf-8"))

        translations = [m for m in send.messages if m["type"] == "translation"]
        self.assertEqual(
            translations[-1]["text"],
            "今天天气很好。我们去公园散步吧。",
        )
        self.assertEqual(translations[-1]["id"], 2)
        self.assertEqual(utterance.direction, "en2zh")

    async def test_pcm_is_relayed_as_24khz_int16(self) -> None:
        send = _FakeSend()
        utterance = SimulUtterance("eng", "ws://127.0.0.1:8766", 3, send)
        raw = b"\x00\x00\xff\x7f\x00\x80"
        await utterance._on_pcm(raw)

        starts = [m for m in send.messages if m["type"] == "tts_start"]
        pcm = [m for m in send.messages if m["type"] == "pcm"]
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0]["backend"], "simul")
        self.assertEqual(starts[0]["id"], 3)
        self.assertEqual(len(pcm), 1)
        self.assertEqual(pcm[0]["sample_rate"], 24000)
        self.assertEqual(pcm[0]["id"], 3)
        self.assertEqual(base64.b64decode(pcm[0]["data"]), raw)

    async def test_tts_end_is_sent_once_without_session_done(self) -> None:
        send = _FakeSend()
        utterance = SimulUtterance("eng", "ws://127.0.0.1:8766", 1, send)
        await utterance._on_pcm(b"\x00\x00" * 4)
        await utterance._finish_entry()
        await utterance._finish_entry()

        types = [m["type"] for m in send.messages]
        self.assertEqual(types.count("tts_start"), 1)
        self.assertEqual(types.count("tts_end"), 1)
        self.assertNotIn("done", types)


class SimulVadGatingTests(unittest.IsolatedAsyncioTestCase):
    async def _manager(self, steps):
        ws = _FakeWebSocket()
        session = SimulSession(ws, "eng", "ws://127.0.0.1:8766")
        session._vad = _ScriptedVad(steps)
        session._ring = deque(maxlen=2)
        session._queue = asyncio.Queue()
        return session, ws

    async def _drain(self, session):
        items = []
        while not session._queue.empty():
            items.append(session._queue.get_nowait())
        return items

    async def test_speech_and_bounded_vad_tail_are_queued(self) -> None:
        session, ws = await self._manager(
            [
                (0.05, None),
                (0.60, "start"),  # pre-roll [f0, f1] + current f1
                (0.60, None),  # speech f2
                (0.20, None),  # trailing silence f3
                (0.20, "segment"),  # end at f4; VAD's bounded window ends here
            ]
        )
        frames = [_frame(i) for i in range(5)]
        for frame in frames:
            await session._process_frame(frame)

        items = await self._drain(session)
        self.assertEqual(items[:-1], frames)
        self.assertIs(items[-1], _END)
        self.assertFalse(session._vad_active)
        vad_messages = [m for m in ws.messages if m["type"] == "vad"]
        self.assertEqual([m["active"] for m in vad_messages], [True, False])

    async def test_short_pause_within_utterance_is_preserved(self) -> None:
        session, _ = await self._manager(
            [
                (0.60, "start"),  # f0
                (0.60, None),  # f1
                (0.20, None),  # f2 short pause inside the same segment
                (0.60, None),  # f3 speech resumes
                (0.20, "segment"),  # f4 end
            ]
        )
        frames = [_frame(i) for i in range(5)]
        for frame in frames:
            await session._process_frame(frame)

        items = await self._drain(session)
        self.assertEqual(items[:-1], frames)
        self.assertIs(items[-1], _END)

    async def test_second_utterance_gets_its_own_frames_and_end(self) -> None:
        session, _ = await self._manager(
            [
                (0.60, "start"),
                (0.60, None),
                (0.20, "segment"),
                (0.05, None),
                (0.60, "start"),
                (0.60, None),
                (0.20, "segment"),
            ]
        )
        frames = [_frame(i) for i in range(7)]
        for frame in frames:
            await session._process_frame(frame)

        items = await self._drain(session)
        ends = [i for i, item in enumerate(items) if item is _END]
        self.assertEqual(len(ends), 2)
        self.assertEqual(ends[1], len(items) - 1)


if __name__ == "__main__":
    unittest.main()

import base64
import unittest

from app.languages import (
    SIMUL_DIRECTIONS,
    SIMUL_TARGET_CODES,
    SIMUL_TARGET_LANGUAGES,
)
from app.simul_session import SimulSession


class _FakeWebSocket:
    def __init__(self) -> None:
        self.messages = []

    async def send_json(self, payload) -> None:
        self.messages.append(payload)


class SimulTargetTests(unittest.TestCase):
    def test_bilingual_targets_and_directions(self) -> None:
        self.assertEqual(SIMUL_TARGET_CODES, ["eng", "cmn"])
        self.assertEqual(SIMUL_DIRECTIONS, {"eng": "zh2en", "cmn": "en2zh"})
        self.assertEqual(len(SIMUL_TARGET_LANGUAGES), 2)
        self.assertTrue(all(item["label"] for item in SIMUL_TARGET_LANGUAGES))


class SimulSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_english_chunks_are_spaced(self) -> None:
        ws = _FakeWebSocket()
        session = SimulSession(ws, "eng", "ws://127.0.0.1:8766")
        await session._on_text(b"Nice to")
        await session._on_text(b"meet you.")

        translations = [m for m in ws.messages if m["type"] == "translation"]
        self.assertEqual(
            [m["text"] for m in translations],
            ["Nice to", "Nice to meet you."],
        )
        self.assertEqual(session.direction, "zh2en")

    async def test_chinese_chunks_are_concatenated(self) -> None:
        ws = _FakeWebSocket()
        session = SimulSession(ws, "cmn", "ws://127.0.0.1:8766")
        await session._on_text("今天天气很好。我们".encode("utf-8"))
        await session._on_text("去公园散步吧。".encode("utf-8"))

        translations = [m for m in ws.messages if m["type"] == "translation"]
        self.assertEqual(
            translations[-1]["text"],
            "今天天气很好。我们去公园散步吧。",
        )
        self.assertEqual(session.direction, "en2zh")

    async def test_pcm_is_relayed_as_24khz_int16(self) -> None:
        ws = _FakeWebSocket()
        session = SimulSession(ws, "eng", "ws://127.0.0.1:8766")
        raw = b"\x00\x00\xff\x7f\x00\x80"
        await session._on_pcm(raw)

        starts = [m for m in ws.messages if m["type"] == "tts_start"]
        pcm = [m for m in ws.messages if m["type"] == "pcm"]
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0]["backend"], "simul")
        self.assertEqual(len(pcm), 1)
        self.assertEqual(pcm[0]["sample_rate"], 24000)
        self.assertEqual(base64.b64decode(pcm[0]["data"]), raw)

    async def test_tts_end_and_done_are_sent_once(self) -> None:
        ws = _FakeWebSocket()
        session = SimulSession(ws, "eng", "ws://127.0.0.1:8766")
        await session._on_pcm(b"\x00\x00" * 4)
        await session._finish_to_browser()
        await session._finish_to_browser()

        types = [m["type"] for m in ws.messages]
        self.assertEqual(types.count("tts_start"), 1)
        self.assertEqual(types.count("tts_end"), 1)
        self.assertEqual(types.count("done"), 1)
        self.assertLess(types.index("tts_end"), types.index("done"))


if __name__ == "__main__":
    unittest.main()

import unittest

from app.e2e_session import E2ESession
from app.languages import E2E_TARGET_CODES, E2E_TARGET_LANGUAGES


class _FakeWebSocket:
    def __init__(self) -> None:
        self.messages = []

    async def send_json(self, payload) -> None:
        self.messages.append(payload)


class E2ESessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_text_entry_is_reused_until_final_and_then_rotated(self) -> None:
        ws = _FakeWebSocket()
        session = E2ESession(ws, "eng", "http://127.0.0.1:8000")

        await session._on_text({"payload": "Hello", "eos": False})
        await session._on_text({"payload": "world", "eos": True})
        await session._on_speech({"payload": [0.0], "eos": True})
        await session._on_text({"payload": "Next", "eos": False})

        translations = [m for m in ws.messages if m["type"] == "translation"]
        self.assertEqual(
            [(m["id"], m["text"]) for m in translations],
            [(1, "Hello"), (1, "Hello world"), (2, "Next")],
        )
        self.assertEqual(
            [m["id"] for m in ws.messages if m["type"] == "tts_start"], [1]
        )
        self.assertEqual(
            [m["id"] for m in ws.messages if m["type"] == "tts_end"], [1]
        )

    async def test_chinese_chunks_are_joined_without_spaces(self) -> None:
        ws = _FakeWebSocket()
        session = E2ESession(ws, "cmn", "http://127.0.0.1:8000")
        await session._on_text({"payload": "你好", "eos": False})
        await session._on_text({"payload": "世界", "eos": True})
        translations = [m for m in ws.messages if m["type"] == "translation"]
        self.assertEqual(translations[-1]["text"], "你好世界")

    async def test_speech_is_encoded_as_16khz_pcm(self) -> None:
        ws = _FakeWebSocket()
        session = E2ESession(ws, "eng", "http://127.0.0.1:8000")
        await session._on_speech({"payload": [0.0, 0.5, -0.5], "eos": False})

        pcm = [m for m in ws.messages if m["type"] == "pcm"]
        self.assertEqual(len(pcm), 1)
        self.assertEqual(pcm[0]["sample_rate"], 16000)
        self.assertEqual(pcm[0]["id"], 1)


class E2ETargetTests(unittest.TestCase):
    def test_target_list_covers_model_speech_languages(self) -> None:
        self.assertEqual(len(E2E_TARGET_CODES), 36)
        self.assertEqual(len(set(E2E_TARGET_CODES)), 36)
        self.assertIn("cmn", E2E_TARGET_CODES)
        self.assertIn("eng", E2E_TARGET_CODES)
        self.assertIn("jpn", E2E_TARGET_CODES)
        self.assertTrue(all(item["label"] for item in E2E_TARGET_LANGUAGES))


if __name__ == "__main__":
    unittest.main()

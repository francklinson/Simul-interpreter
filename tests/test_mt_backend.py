import unittest

from app import mt_server
from app.mt_server import GlossaryTerm, OllamaTranslator, Translator


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.status_code = 200
        self.text = ""
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class FakeClient:
    def __init__(self, response: str) -> None:
        self.response = response
        self.calls: list[tuple[str, dict]] = []

    def post(self, url: str, json: dict) -> FakeResponse:
        self.calls.append((url, json))
        return FakeResponse({"response": self.response})


class OllamaBackendTests(unittest.TestCase):
    def test_request_uses_prompt_and_sampling(self) -> None:
        previous = Translator.online_model
        Translator.online_model = True
        try:
            translator = OllamaTranslator()
            translator.ready = True
            fake = FakeClient("Hello")
            translator._client = fake  # type: ignore[assignment]
            text, prompt = translator.translate(
                "你好",
                "zh",
                "en",
                glossary=[GlossaryTerm(source="耳机", target="headphones")],
            )
        finally:
            Translator.online_model = previous

        self.assertEqual(text, "Hello")
        self.assertIn("将以下文本翻译为英语", prompt)
        self.assertIn("耳机 翻译成 headphones", prompt)
        self.assertEqual(len(fake.calls), 1)
        url, payload = fake.calls[0]
        self.assertTrue(url.endswith("/api/generate"))
        self.assertEqual(payload["prompt"], prompt)
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["keep_alive"], -1)
        self.assertGreater(payload["options"]["temperature"], 0)
        self.assertEqual(payload["options"]["num_predict"], mt_server.MAX_NEW_TOKENS)

    def test_max_new_tokens_config_applies_to_both_backends(self) -> None:
        previous = mt_server.MAX_NEW_TOKENS
        had_attribute = hasattr(mt_server, "MAX_NEW_TOKENS")
        try:
            mt_server.MAX_NEW_TOKENS = 64
            self.assertEqual(mt_server._max_new_for_input(10), 64)
            self.assertEqual(mt_server._max_new_for_input(500), 64)
            mt_server.MAX_NEW_TOKENS = 2048
            self.assertEqual(mt_server._max_new_for_input(10), 128)
            self.assertEqual(mt_server._max_new_for_input(500), 1064)

            translator = OllamaTranslator()
            translator.ready = True
            fake = FakeClient("Hello")
            translator._client = fake  # type: ignore[assignment]
            mt_server.MAX_NEW_TOKENS = 77
            translator.translate("你好", "zh", "en")
            self.assertEqual(fake.calls[0][1]["options"]["num_predict"], 77)
        finally:
            mt_server.MAX_NEW_TOKENS = previous
            _ = had_attribute

    def test_cleans_official_7b_control_tokens(self) -> None:
        translator = OllamaTranslator()
        translator.ready = True
        translator._client = FakeClient("<|startoftext|>Bonjour<|extra_0|><|eos|>")  # type: ignore[assignment]
        text, _ = translator.translate("Hello", "en", "fr")
        self.assertEqual(text, "Bonjour")


if __name__ == "__main__":
    unittest.main()

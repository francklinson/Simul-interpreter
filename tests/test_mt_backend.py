import unittest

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

    def test_cleans_official_7b_control_tokens(self) -> None:
        translator = OllamaTranslator()
        translator.ready = True
        translator._client = FakeClient("<|startoftext|>Bonjour<|extra_0|><|eos|>")  # type: ignore[assignment]
        text, _ = translator.translate("Hello", "en", "fr")
        self.assertEqual(text, "Bonjour")


if __name__ == "__main__":
    unittest.main()

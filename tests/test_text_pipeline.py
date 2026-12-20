import unittest

from app.mt_server import GlossaryTerm, Translator
from app.tts_text import TTSTextNormalizer


class TTSTextNormalizerTests(unittest.TestCase):
    def test_markdown_is_cleaned(self) -> None:
        normalizer = TTSTextNormalizer()
        self.assertEqual(
            normalizer.normalize("# Hello **world** [link](https://example.com)", "en"),
            "Hello world link",
        )

    def test_lexicon_applies_without_substring_damage(self) -> None:
        normalizer = TTSTextNormalizer({"en": {"API": "A P I"}})
        self.assertEqual(normalizer.normalize("The API is fine.", "en"), "The A P I is fine.")
        self.assertEqual(normalizer.normalize("APIs are fine.", "en"), "APIs are fine.")

    def test_cjk_lexicon(self) -> None:
        normalizer = TTSTextNormalizer({"zh": {"API": "A P I"}})
        self.assertEqual(normalizer.normalize("这个 API 可用。", "zh"), "这个 A P I 可用。")


class MTPromptTests(unittest.TestCase):
    def test_default_prompts(self) -> None:
        text = Translator._prompt("Hello", "zh", "en")
        self.assertIn("将以下文本翻译为英语", text)
        self.assertIn("Hello", text)
        text = Translator._prompt("Hello", "en", "fr")
        self.assertIn("Translate the following text into French", text)

    def test_glossary_prompt(self) -> None:
        text = Translator._prompt(
            "Hello",
            "zh",
            "en",
            glossary=[GlossaryTerm(source="耳机", target="headphones")],
        )
        self.assertIn("参考下面的翻译", text)
        self.assertIn("耳机 翻译成 headphones", text)

    def test_context_prompt(self) -> None:
        text = Translator._prompt(
            "Hello",
            "en",
            "fr",
            context="Previous source: Hi\nPrevious translation: Salut",
        )
        self.assertIn("[Background Information]", text)
        self.assertIn("Previous translation: Salut", text)

    def test_context_and_glossary_prompt(self) -> None:
        text = Translator._prompt(
            "Hello",
            "zh",
            "en",
            context="上一段原文：你好\u3000上一段译文：Hello",
            glossary=[GlossaryTerm(source="API", target="API")],
        )
        self.assertIn("【背景信息】", text)
        self.assertIn("API 翻译成 API", text)
        self.assertIn("请结合背景信息并参考上面的术语", text)


if __name__ == "__main__":
    unittest.main()

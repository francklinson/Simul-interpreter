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

    def test_chinese_dates_units_and_currency(self) -> None:
        normalizer = TTSTextNormalizer()
        self.assertEqual(
            normalizer.normalize(
                "会议定于2026-12-23 14:30开始，预算增加12.5%，距离5km，"
                "重量3kg，气温30°C，费用$12.5。",
                "zh",
            ),
            "会议定于2026年12月23日 14点30分开始,预算增加百分之12.5,"
            "距离5公里,重量3公斤,气温30摄氏度,费用12.5美元。",
        )

    def test_english_dates_units_and_currency(self) -> None:
        normalizer = TTSTextNormalizer()
        self.assertEqual(
            normalizer.normalize(
                "The meeting on 2026-12-23 costs $1,250.50, is 12.5% over "
                "budget, 5km away, 3kg, 30°C, e.g. this.",
                "en",
            ),
            "The meeting on December 23, 2026 costs 1,250.50 dollars, is "
            "12.5 percent over budget, 5 kilometers away, 3 kilograms, "
            "30 degrees Celsius, for example this.",
        )

    def test_invalid_dates_are_not_rewritten(self) -> None:
        normalizer = TTSTextNormalizer()
        self.assertEqual(normalizer.normalize("2026-13-45 and 2026-02-30", "zh"), "2026-13-45 and 2026-02-30")
        self.assertEqual(normalizer.normalize("2026-99-99 and 2026-02-30", "en"), "2026-99-99 and 2026-02-30")
        self.assertEqual(normalizer.normalize("25:99 and 14:30", "zh"), "25:99 and 14点30分")

    def test_currency_with_thousands(self) -> None:
        normalizer = TTSTextNormalizer()
        self.assertEqual(
            normalizer.normalize("€1,234.50 £1,234.50 $1,250.50", "en"),
            "1,234.50 euros 1,234.50 pounds 1,250.50 dollars",
        )
        self.assertEqual(
            normalizer.normalize("€1,234.50 £1,234.50 ¥1,200", "zh"),
            "1,234.50欧元 1,234.50英镑 1,200元",
        )

    def test_heading_after_newline_is_removed(self) -> None:
        normalizer = TTSTextNormalizer()
        self.assertEqual(normalizer.normalize("a\n# b\n## c", "en"), "a b c")
        self.assertEqual(normalizer.normalize("a\n# b", "zh"), "a b")

    def test_symbol_rules_leave_other_languages_alone(self) -> None:
        normalizer = TTSTextNormalizer()
        self.assertEqual(
            normalizer.normalize("Le 2026-12-23 coûte 5km et 12.5%.", "fr"),
            "Le 2026-12-23 coûte 5km et 12.5%.",
        )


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

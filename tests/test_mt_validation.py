import unittest

from pydantic import ValidationError

from app.mt_server import (
    MAX_INPUT_CHARS,
    TranslateRequest,
    _validate_languages,
)


class MTValidationTests(unittest.TestCase):
    def test_text_length_is_bounded(self) -> None:
        with self.assertRaises(ValidationError):
            TranslateRequest(text="x" * (MAX_INPUT_CHARS + 1), target_lang="en")
        request = TranslateRequest(text="hello", source_lang="en", target_lang="zh")
        self.assertEqual(request.target_lang, "zh")

    def test_language_codes_are_validated(self) -> None:
        source, target = _validate_languages("auto", "en")
        self.assertEqual((source, target), ("auto", "en"))
        self.assertEqual(_validate_languages("zh", "fr"), ("zh", "fr"))
        with self.assertRaises(ValueError):
            _validate_languages("xx", "en")
        with self.assertRaises(ValueError):
            _validate_languages("en", "xx")


if __name__ == "__main__":
    unittest.main()

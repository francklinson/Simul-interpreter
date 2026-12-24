import base64
import io
import unittest
import wave

import numpy as np

from app.cosyvoice_catalog import (
    COSYVOICE_DIALECTS,
    COSYVOICE_LANGUAGES,
    cosyvoice_target_languages,
    dialect_instruct,
    parse_cosyvoice_target,
)
from app.session import LiveSession, StartConfig


class CosyVoiceCatalogTests(unittest.TestCase):
    def test_target_catalog(self) -> None:
        targets = cosyvoice_target_languages()
        self.assertEqual(len(targets), len(COSYVOICE_LANGUAGES) + len(COSYVOICE_DIALECTS))
        self.assertEqual(len({item["code"] for item in targets}), len(targets))
        self.assertEqual(len(COSYVOICE_LANGUAGES), 9)
        self.assertEqual(len(COSYVOICE_DIALECTS), 17)
        self.assertNotIn("pt", {item["code"] for item in COSYVOICE_LANGUAGES})
        dialects = [item for item in targets if item["dialect"]]
        self.assertTrue(all(item["mt_code"] == "zh" for item in dialects))
        self.assertTrue(any(item["code"] == "zh|sichuan" for item in targets))

    def test_parse_target(self) -> None:
        self.assertEqual(parse_cosyvoice_target("zh|sichuan"), ("zh", "sichuan"))
        self.assertEqual(parse_cosyvoice_target("zh", "guangdong"), ("zh", "guangdong"))
        self.assertEqual(parse_cosyvoice_target("en"), ("en", ""))
        # An explicit dialect field wins over the UI value suffix.
        self.assertEqual(parse_cosyvoice_target("zh|shanghai", "sichuan"), ("zh", "sichuan"))
        with self.assertRaises(ValueError):
            parse_cosyvoice_target("pt")
        with self.assertRaises(ValueError):
            parse_cosyvoice_target("en", "sichuan")
        with self.assertRaises(ValueError):
            parse_cosyvoice_target("zh", "unknown")

    def test_dialect_instruct(self) -> None:
        self.assertEqual(
            dialect_instruct("sichuan"),
            "You are a helpful assistant. 请用四川话表达。<|endofprompt|>",
        )
        with self.assertRaises(ValueError):
            dialect_instruct("unknown")


class CosyVoiceSessionHelperTests(unittest.TestCase):
    def test_start_config_defaults(self) -> None:
        config = StartConfig(
            source_code="auto",
            target_code="zh",
            speaker="Vivian",
            tts_enabled=True,
            tts_mode="cosyvoice",
            dialect="sichuan",
            clone_voice=True,
        )
        self.assertEqual(config.dialect, "sichuan")
        self.assertTrue(config.clone_voice)

    def test_clone_prompt_is_16khz_mono_wav(self) -> None:
        samples = (np.sin(np.linspace(0, np.pi, 1600)) * 0.5).astype(np.float32)
        encoded = LiveSession._encode_prompt_audio(samples)
        raw = base64.b64decode(encoded)
        with wave.open(io.BytesIO(raw), "rb") as reader:
            self.assertEqual(reader.getnchannels(), 1)
            self.assertEqual(reader.getsampwidth(), 2)
            self.assertEqual(reader.getframerate(), 16000)
            self.assertEqual(reader.getnframes(), 1600)


if __name__ == "__main__":
    unittest.main()

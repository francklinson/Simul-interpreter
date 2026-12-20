"""Conservative TTS text cleanup and optional pronunciation lexicon."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path


class TTSTextNormalizer:
    def __init__(self, lexicon: dict[str, dict[str, str]] | None = None) -> None:
        self.lexicon = {
            lang: dict(entries)
            for lang, entries in (lexicon or {}).items()
            if isinstance(entries, dict)
        }

    @classmethod
    def from_file(cls, path: str) -> "TTSTextNormalizer":
        if not path:
            return cls()
        raw = json.loads(Path(path).read_text())
        if not isinstance(raw, dict):
            raise ValueError("TTS lexicon must be a JSON object keyed by language")
        lexicon: dict[str, dict[str, str]] = {}
        for lang, entries in raw.items():
            if not isinstance(entries, dict):
                raise ValueError(f"TTS lexicon for {lang} must be an object")
            lexicon[str(lang)] = {
                str(source): str(target)
                for source, target in entries.items()
                if str(source).strip() and str(target).strip()
            }
        return cls(lexicon)

    def normalize(self, text: str, lang: str) -> str:
        if not text:
            return text
        normalized = unicodedata.normalize("NFKC", text)
        for char in ("\u200b", "\u200c", "\u200d", "\ufeff"):
            normalized = normalized.replace(char, "")
        normalized = re.sub(r"\s+", " ", normalized)
        # Strip common Markdown syntax without changing the displayed subtitle.
        normalized = re.sub(r"```.*?```", " ", normalized, flags=re.DOTALL)
        normalized = re.sub(r"`([^`]*)`", r"\1", normalized)
        normalized = re.sub(r"\*\*([^*]+)\*\*", r"\1", normalized)
        normalized = re.sub(r"__([^_]+)__", r"\1", normalized)
        normalized = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", normalized)
        normalized = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", normalized)
        normalized = re.sub(r"\s+", " ", normalized).strip()
        entries = self.lexicon.get(lang, {})
        if entries:
            cjk = lang in {"zh", "yue", "ja", "ko"}
            for source in sorted(entries, key=len, reverse=True):
                target = entries[source]
                if cjk:
                    normalized = normalized.replace(source, target)
                else:
                    normalized = re.sub(
                        rf"(?<![\w]){re.escape(source)}(?![\w])",
                        lambda _match, replacement=target: replacement,
                        normalized,
                    )
        return normalized

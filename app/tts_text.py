"""Conservative TTS text cleanup and optional pronunciation lexicon."""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import date
from pathlib import Path

_MONEY = r"(\d+(?:,\d{3})*(?:\.\d+)?)"


def _valid_date(year: str, month: str, day: str) -> bool:
    try:
        date(int(year), int(month), int(day))
    except (TypeError, ValueError):
        return False
    return True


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

    @staticmethod
    def _normalize_symbols(text: str, lang: str) -> str:
        """Expand unambiguous dates, units, currency and common abbreviations.

        Numbers stay as digits because the local TTS models read them natively;
        only symbols that are known to be read poorly are expanded.  The rules
        are intentionally restricted to Chinese/English so they cannot damage
        other target languages.
        """
        if lang in {"zh", "yue"}:
            def _cn_date(match: re.Match[str]) -> str:
                year, month, day = match.group(1), match.group(2), match.group(3)
                if not _valid_date(year, month, day):
                    return match.group(0)
                return f"{year}年{int(month)}月{int(day)}日"

            def _cn_time(match: re.Match[str]) -> str:
                hour, minute = int(match.group(1)), int(match.group(2))
                if not (0 <= hour <= 23 and 0 <= minute <= 59):
                    return match.group(0)
                return f"{hour}点{minute:02d}分"

            text = re.sub(
                r"(?<!\d)(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?!\d)",
                _cn_date,
                text,
            )
            text = re.sub(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)", _cn_time, text)
            text = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"百分之\1", text)
            units = {
                "km/h": "公里每小时", "km": "公里", "cm": "厘米", "mm": "毫米",
                "kg": "公斤", "mg": "毫克", "ml": "毫升", "L": "升", "GB": "吉字节", "MB": "兆字节",
            }
            for unit in sorted(units, key=len, reverse=True):
                text = re.sub(rf"(?<=\d)\s*{re.escape(unit)}(?![A-Za-z])", units[unit], text)
            text = re.sub(r"°\s*C|℃", "摄氏度", text)
            text = re.sub(rf"\${_MONEY}", r"\1美元", text)
            text = re.sub(rf"€{_MONEY}", r"\1欧元", text)
            text = re.sub(rf"¥{_MONEY}", r"\1元", text)
            text = re.sub(rf"£{_MONEY}", r"\1英镑", text)
            return text
        if lang == "en":
            months = ["", "January", "February", "March", "April", "May", "June", "July",
                      "August", "September", "October", "November", "December"]

            def _en_date(match: re.Match[str]) -> str:
                year, month, day = match.group(1), match.group(2), match.group(3)
                if not _valid_date(year, month, day):
                    return match.group(0)
                return f"{months[int(month)]} {int(day)}, {year}"

            text = re.sub(
                r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)",
                _en_date,
                text,
            )
            text = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1 percent", text)
            units = {
                "km/h": " kilometers per hour", "km": " kilometers", "cm": " centimeters",
                "mm": " millimeters", "kg": " kilograms", "mg": " milligrams", "ml": " milliliters",
                "GB": " gigabytes", "MB": " megabytes",
            }
            for unit in sorted(units, key=len, reverse=True):
                text = re.sub(rf"(?<=\d)\s*{re.escape(unit)}(?![A-Za-z])", units[unit], text)
            text = re.sub(r"°\s*C|℃", " degrees Celsius", text)
            text = re.sub(rf"\${_MONEY}", r"\1 dollars", text)
            text = re.sub(rf"€{_MONEY}", r"\1 euros", text)
            text = re.sub(rf"£{_MONEY}", r"\1 pounds", text)
            text = text.replace("&", " and ")
            text = re.sub(r"\be\.g\.", "for example", text)
            text = re.sub(r"\bi\.e\.", "that is", text)
            text = re.sub(r"\bvs\.", "versus", text)
            text = re.sub(r"\bNo\.\s*(?=\d)", "Number ", text)
            return text
        return text

    def normalize(self, text: str, lang: str) -> str:
        if not text:
            return text
        normalized = unicodedata.normalize("NFKC", text)
        for char in ("\u200b", "\u200c", "\u200d", "\ufeff"):
            normalized = normalized.replace(char, "")
        # Strip common Markdown syntax without changing the displayed subtitle.
        # Line-start headings must be handled before whitespace is collapsed,
        # otherwise "a\n# b" turns into "a # b" and loses the heading marker.
        normalized = re.sub(r"```.*?```", " ", normalized, flags=re.DOTALL)
        normalized = re.sub(r"`([^`]*)`", r"\1", normalized)
        normalized = re.sub(r"\*\*([^*]+)\*\*", r"\1", normalized)
        normalized = re.sub(r"__([^_]+)__", r"\1", normalized)
        normalized = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", normalized)
        normalized = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", normalized)
        normalized = re.sub(r"\s+", " ", normalized).strip()
        normalized = self._normalize_symbols(normalized, lang)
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

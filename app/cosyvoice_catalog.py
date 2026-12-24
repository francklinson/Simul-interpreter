"""Target catalogue for the optional CosyVoice3 cascade profile.

CosyVoice3 supports nine standard languages and a set of Chinese dialects.  The
gateway exposes these as target entries whose ``code`` is a unique UI value
(``zh`` or ``zh|sichuan``); the actual MT target is ``mt_code`` and the TTS
dialect instruction is looked up by ``dialect``.
"""

from __future__ import annotations

from typing import Any

# Standard languages supported by Fun-CosyVoice3-0.5B.  Portuguese is not in
# the CosyVoice3 language list, so it is intentionally absent here.
COSYVOICE_LANGUAGES: list[dict[str, str]] = [
    {"code": "zh", "label": "中文（普通话）", "native": "中文"},
    {"code": "en", "label": "英语", "native": "English"},
    {"code": "ja", "label": "日语", "native": "日本語"},
    {"code": "ko", "label": "韩语", "native": "한국어"},
    {"code": "de", "label": "德语", "native": "Deutsch"},
    {"code": "es", "label": "西班牙语", "native": "Español"},
    {"code": "fr", "label": "法语", "native": "Français"},
    {"code": "it", "label": "意大利语", "native": "Italiano"},
    {"code": "ru", "label": "俄语", "native": "Русский"},
]

# Dialect ids and the exact instruction phrases accepted by CosyVoice3's
# instruct2 API (see CosyVoice/cosyvoice/utils/common.py instruct_list).
COSYVOICE_DIALECTS: list[dict[str, str]] = [
    {"id": "guangdong", "label": "中文（广东话）", "native": "粤语", "instruct": "广东话"},
    {"id": "dongbei", "label": "中文（东北话）", "native": "东北话", "instruct": "东北话"},
    {"id": "gansu", "label": "中文（甘肃话）", "native": "甘肃话", "instruct": "甘肃话"},
    {"id": "guizhou", "label": "中文（贵州话）", "native": "贵州话", "instruct": "贵州话"},
    {"id": "henan", "label": "中文（河南话）", "native": "河南话", "instruct": "河南话"},
    {"id": "hubei", "label": "中文（湖北话）", "native": "湖北话", "instruct": "湖北话"},
    {"id": "hunan", "label": "中文（湖南话）", "native": "湖南话", "instruct": "湖南话"},
    {"id": "jiangxi", "label": "中文（江西话）", "native": "江西话", "instruct": "江西话"},
    {"id": "minnan", "label": "中文（闽南话）", "native": "闽南话", "instruct": "闽南话"},
    {"id": "ningxia", "label": "中文（宁夏话）", "native": "宁夏话", "instruct": "宁夏话"},
    {"id": "shanxi", "label": "中文（山西话）", "native": "山西话", "instruct": "山西话"},
    {"id": "shaanxi", "label": "中文（陕西话）", "native": "陕西话", "instruct": "陕西话"},
    {"id": "shandong", "label": "中文（山东话）", "native": "山东话", "instruct": "山东话"},
    {"id": "shanghai", "label": "中文（上海话）", "native": "上海话", "instruct": "上海话"},
    {"id": "sichuan", "label": "中文（四川话）", "native": "四川话", "instruct": "四川话"},
    {"id": "tianjin", "label": "中文（天津话）", "native": "天津话", "instruct": "天津话"},
    {"id": "yunnan", "label": "中文（云南话）", "native": "云南话", "instruct": "云南话"},
]

DIALECT_BY_ID = {item["id"]: item for item in COSYVOICE_DIALECTS}
LANGUAGE_BY_CODE = {item["code"]: item for item in COSYVOICE_LANGUAGES}


def cosyvoice_target_languages() -> list[dict[str, Any]]:
    """Return UI target entries (standard languages first, then dialects)."""
    targets: list[dict[str, Any]] = []
    for item in COSYVOICE_LANGUAGES:
        targets.append(
            {
                "code": item["code"],
                "mt_code": item["code"],
                "dialect": "",
                "label": item["label"],
                "native": item["native"],
            }
        )
    for item in COSYVOICE_DIALECTS:
        targets.append(
            {
                "code": f"zh|{item['id']}",
                "mt_code": "zh",
                "dialect": item["id"],
                "label": item["label"],
                "native": item["native"],
            }
        )
    return targets


def parse_cosyvoice_target(code: str, dialect: str = "") -> tuple[str, str]:
    """Validate a UI target/dialect pair and return ``(mt_code, dialect_id)``.

    The gateway sends the MT language code in ``target_lang`` and the dialect id
    in a separate ``dialect`` field.  Both the UI value (``zh|sichuan``) and the
    explicit pair are accepted for convenience.
    """
    code = (code or "").strip().lower()
    dialect = (dialect or "").strip().lower()
    if "|" in code:
        code, embedded = code.split("|", 1)
        dialect = dialect or embedded
    if dialect:
        item = DIALECT_BY_ID.get(dialect)
        if item is None:
            raise ValueError(f"不支持的方言：{dialect}")
        if code and code != "zh":
            raise ValueError("方言目标只能与中文配合使用")
        return "zh", item["id"]
    if code not in LANGUAGE_BY_CODE:
        raise ValueError(f"CosyVoice3 不支持的目标语言：{code}")
    return code, ""


def dialect_instruct(dialect: str) -> str:
    item = DIALECT_BY_ID.get((dialect or "").strip().lower())
    if item is None:
        raise ValueError(f"不支持的方言：{dialect}")
    return f"You are a helpful assistant. 请用{item['instruct']}表达。<|endofprompt|>"

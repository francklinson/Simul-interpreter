"""Language metadata shared by the ASR, translation and TTS services."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class LanguageInfo:
    code: str
    label: str
    native: str
    # Qwen3-ASR uses full English language names (e.g. "Chinese").
    asr_name: str | None
    # Hy-MT2 language code.
    mt_code: str | None
    mt_en: str | None
    mt_zh: str | None
    # Qwen3-TTS uses full English language names.
    tts_name: str | None = None
    default_voice: str | None = None
    preview_text: str | None = None

    def public_dict(self, *, target: bool = False) -> dict:
        data = asdict(self)
        data["label"] = self.label
        if target:
            data.pop("mt_code", None)
        return data


# Source languages are the intersection of Qwen3-ASR and Hy-MT2 coverage.
# Chinese dialects beyond Cantonese are handled by forcing/predicting "Chinese".
LANGUAGES: dict[str, LanguageInfo] = {
    "zh": LanguageInfo(
        "zh", "中文（普通话 / 方言）", "中文", "Chinese", "zh", "Chinese", "中文",
        "Chinese", "Vivian", "你好，耳机音频工作正常。",
    ),
    "yue": LanguageInfo(
        "yue", "粤语", "粵語", "Cantonese", "yue", "Cantonese", "粤语",
    ),
    "en": LanguageInfo(
        "en", "英语", "English", "English", "en", "English", "英语",
        "English", "Ryan", "Hello, the headset audio is working.",
    ),
    "ja": LanguageInfo(
        "ja", "日语", "日本語", "Japanese", "ja", "Japanese", "日语",
        "Japanese", "Ono_Anna", "こんにちは。ヘッドホンの音声は正常です。",
    ),
    "ko": LanguageInfo(
        "ko", "韩语", "한국어", "Korean", "ko", "Korean", "韩语",
        "Korean", "Sohee", "안녕하세요. 헤드폰 소리가 정상입니다.",
    ),
    "fr": LanguageInfo(
        "fr", "法语", "Français", "French", "fr", "French", "法语",
        "French", "Ryan", "Bonjour, l'audio du casque fonctionne.",
    ),
    "de": LanguageInfo(
        "de", "德语", "Deutsch", "German", "de", "German", "德语",
        "German", "Ryan", "Hallo, die Kopfhörer funktionieren.",
    ),
    "es": LanguageInfo(
        "es", "西班牙语", "Español", "Spanish", "es", "Spanish", "西班牙语",
        "Spanish", "Ryan", "Hola, el audio de los auriculares funciona.",
    ),
    "it": LanguageInfo(
        "it", "意大利语", "Italiano", "Italian", "it", "Italian", "意大利语",
        "Italian", "Ryan", "Ciao, l'audio delle cuffie funziona.",
    ),
    "pt": LanguageInfo(
        "pt", "葡萄牙语", "Português", "Portuguese", "pt", "Portuguese", "葡萄牙语",
        "Portuguese", "Ryan", "Olá, o áudio do fone de ouvido está funcionando.",
    ),
    "ru": LanguageInfo(
        "ru", "俄语", "Русский", "Russian", "ru", "Russian", "俄语",
        "Russian", "Ryan", "Здравствуйте, звук в наушниках работает.",
    ),
    "ar": LanguageInfo(
        "ar", "阿拉伯语", "العربية", "Arabic", "ar", "Arabic", "阿拉伯语",
    ),
    "th": LanguageInfo(
        "th", "泰语", "ไทย", "Thai", "th", "Thai", "泰语",
    ),
    "vi": LanguageInfo(
        "vi", "越南语", "Tiếng Việt", "Vietnamese", "vi", "Vietnamese", "越南语",
    ),
    "id": LanguageInfo(
        "id", "印尼语", "Bahasa Indonesia", "Indonesian", "id", "Indonesian", "印尼语",
    ),
    "tr": LanguageInfo(
        "tr", "土耳其语", "Türkçe", "Turkish", "tr", "Turkish", "土耳其语",
    ),
    "hi": LanguageInfo(
        "hi", "印地语", "हिन्दी", "Hindi", "hi", "Hindi", "印地语",
    ),
    "ms": LanguageInfo(
        "ms", "马来语", "Bahasa Melayu", "Malay", "ms", "Malay", "马来语",
    ),
    "nl": LanguageInfo(
        "nl", "荷兰语", "Nederlands", "Dutch", "nl", "Dutch", "荷兰语",
    ),
    "pl": LanguageInfo(
        "pl", "波兰语", "Polski", "Polish", "pl", "Polish", "波兰语",
    ),
    "cs": LanguageInfo(
        "cs", "捷克语", "Čeština", "Czech", "cs", "Czech", "捷克语",
    ),
    "fil": LanguageInfo(
        "fil", "菲律宾语", "Filipino", "Filipino", "tl", "Filipino", "菲律宾语",
    ),
    "fa": LanguageInfo(
        "fa", "波斯语", "فارسی", "Persian", "fa", "Persian", "波斯语",
    ),
}

SOURCE_CODES = [
    "zh", "yue", "en", "ja", "ko", "fr", "de", "es", "pt", "it", "ru",
    "ar", "th", "vi", "id", "tr", "hi", "ms", "nl", "pl", "cs", "fil", "fa",
]

TARGET_CODES = ["zh", "en", "ja", "ko", "fr", "de", "es", "it", "pt", "ru"]

TARGET_LABELS = {
    "zh": "中文（普通话）",
    "en": "英语",
    "ja": "日语",
    "ko": "韩语",
    "fr": "法语",
    "de": "德语",
    "es": "西班牙语",
    "it": "意大利语",
    "pt": "葡萄牙语",
    "ru": "俄语",
}

SOURCE_LANGUAGES = [
    {
        "code": "auto",
        "label": "自动识别（推荐）",
        "native": "Auto",
        "asr_name": None,
        "note": "自动判断语言；中文方言可直接说，粤语也可单独选择",
    },
    *[LANGUAGES[c].public_dict() for c in SOURCE_CODES],
]

TARGET_LANGUAGES = [
    {
        **LANGUAGES[c].public_dict(target=True),
        "label": TARGET_LABELS[c],
        "tts_language": LANGUAGES[c].tts_name,
    }
    for c in TARGET_CODES
]

# SeamlessStreaming exposes a larger speech target set than the cascaded
# system.  Keep the UI's cascade codes mapped to Seamless' three-letter codes
# and expose the rest of the model's 36 speech targets in E2E mode.
_E2E_TARGETS = [
    ("eng", "英语", "English", "en"),
    ("arb", "阿拉伯语", "العربية", None),
    ("ben", "孟加拉语", "বাংলা", None),
    ("cat", "加泰罗尼亚语", "Català", None),
    ("ces", "捷克语", "Čeština", "cs"),
    ("cmn", "中文（普通话）", "中文", "zh"),
    ("cym", "威尔士语", "Cymraeg", None),
    ("dan", "丹麦语", "Dansk", None),
    ("deu", "德语", "Deutsch", "de"),
    ("est", "爱沙尼亚语", "Eesti", None),
    ("fin", "芬兰语", "Suomi", None),
    ("fra", "法语", "Français", "fr"),
    ("hin", "印地语", "हिन्दी", "hi"),
    ("ind", "印尼语", "Bahasa Indonesia", "id"),
    ("ita", "意大利语", "Italiano", "it"),
    ("jpn", "日语", "日本語", "ja"),
    ("kor", "韩语", "한국어", "ko"),
    ("mlt", "马耳他语", "Malti", None),
    ("nld", "荷兰语", "Nederlands", "nl"),
    ("pes", "波斯语", "فارسی", "fa"),
    ("pol", "波兰语", "Polski", "pl"),
    ("por", "葡萄牙语", "Português", "pt"),
    ("ron", "罗马尼亚语", "Română", None),
    ("rus", "俄语", "Русский", "ru"),
    ("slk", "斯洛伐克语", "Slovenčina", None),
    ("spa", "西班牙语", "Español", "es"),
    ("swe", "瑞典语", "Svenska", None),
    ("swh", "斯瓦希里语", "Kiswahili", None),
    ("tel", "泰卢固语", "తెలుగు", None),
    ("tgl", "菲律宾语", "Filipino", "fil"),
    ("tha", "泰语", "ไทย", "th"),
    ("tur", "土耳其语", "Türkçe", "tr"),
    ("ukr", "乌克兰语", "Українська", None),
    ("urd", "乌尔都语", "اردو", None),
    ("uzn", "乌兹别克语", "Oʻzbekcha", None),
    ("vie", "越南语", "Tiếng Việt", "vi"),
]

E2E_TARGET_LANGUAGES = [
    {
        "code": code,
        "label": label,
        "native": native,
        "cascade_code": cascade_code,
    }
    for code, label, native, cascade_code in _E2E_TARGETS
]

E2E_TARGET_CODES = [item["code"] for item in E2E_TARGET_LANGUAGES]

# SimulS2ST-Omni is a bilingual model: the target language determines the
# direction (Chinese -> English or English -> Chinese).  Keep the three-letter
# target codes used by the E2E UI and map them to the model protocol.
_SIMUL_TARGETS = [
    ("eng", "英语（中文→英语）", "English", "en", "zh2en"),
    ("cmn", "中文（英语→中文）", "中文", "zh", "en2zh"),
]

SIMUL_TARGET_LANGUAGES = [
    {
        "code": code,
        "label": label,
        "native": native,
        "cascade_code": cascade_code,
    }
    for code, label, native, cascade_code, _direction in _SIMUL_TARGETS
]

SIMUL_TARGET_CODES = [item["code"] for item in SIMUL_TARGET_LANGUAGES]
SIMUL_DIRECTIONS = {
    code: direction for code, _label, _native, _cascade, direction in _SIMUL_TARGETS
}


VOICES = [
    {"id": "Vivian", "label": "Vivian · 中文女声", "native": "中文"},
    {"id": "Serena", "label": "Serena · 中文女声（温柔）", "native": "中文"},
    {"id": "Uncle_Fu", "label": "Uncle_Fu · 中文男声（沉稳）", "native": "中文"},
    {"id": "Dylan", "label": "Dylan · 中文男声（北京口音）", "native": "中文"},
    {"id": "Eric", "label": "Eric · 中文男声（四川口音）", "native": "中文"},
    {"id": "Ryan", "label": "Ryan · 英文男声", "native": "English"},
    {"id": "Aiden", "label": "Aiden · 英文男声（美式）", "native": "English"},
    {"id": "Ono_Anna", "label": "Ono_Anna · 日文女声", "native": "日本語"},
    {"id": "Sohee", "label": "Sohee · 韩文女声", "native": "한국어"},
]

DIALECT_NAMES = [
    "安徽话", "东北话", "福建话", "甘肃话", "贵州话", "河北话", "河南话",
    "湖北话", "湖南话", "江西话", "宁夏话", "山东话", "陕西话", "山西话",
    "四川话", "天津话", "云南话", "浙江话", "粤语（香港口音）",
    "粤语（广东口音）", "吴语（含上海话）", "闽南语",
]

ASR_NAME_TO_CODE = {
    "Chinese": "zh", "English": "en", "Cantonese": "yue", "Arabic": "ar",
    "German": "de", "French": "fr", "Spanish": "es", "Portuguese": "pt",
    "Indonesian": "id", "Italian": "it", "Korean": "ko", "Russian": "ru",
    "Thai": "th", "Vietnamese": "vi", "Japanese": "ja", "Turkish": "tr",
    "Hindi": "hi", "Malay": "ms", "Dutch": "nl", "Polish": "pl", "Czech": "cs",
    "Filipino": "fil", "Persian": "fa",
    # ASR languages outside the MT-supported source list are kept only for lookup.
    "Swedish": "sv", "Danish": "da", "Finnish": "fi", "Greek": "el",
    "Romanian": "ro", "Hungarian": "hu", "Macedonian": "mk",
}


def source_config() -> list[dict]:
    return SOURCE_LANGUAGES


def target_config() -> list[dict]:
    return TARGET_LANGUAGES


def get_language(code: str) -> LanguageInfo | None:
    return LANGUAGES.get(code)


def is_chinese_related(code: str | None) -> bool:
    return code in {"zh", "yue"}


def code_from_asr_language(name: str | None) -> str | None:
    if not name:
        return None
    return ASR_NAME_TO_CODE.get(name.strip()) or ASR_NAME_TO_CODE.get(
        name.strip().title()
    )


def target_asr_name(code: str) -> str | None:
    info = LANGUAGES.get(code)
    return info.asr_name if info else None

"""Translation loader. All user-facing copy lives in bot/locales/{am,en}.json."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

LOCALES_DIR = Path(__file__).resolve().parent / "locales"
SUPPORTED_LANGUAGES = ("am", "en")
DEFAULT_LANGUAGE = "am"


@lru_cache(maxsize=1)
def load_locales() -> dict[str, dict[str, str]]:
    catalogs: dict[str, dict[str, str]] = {}
    for code in SUPPORTED_LANGUAGES:
        path = LOCALES_DIR / f"{code}.json"
        with path.open("r", encoding="utf-8") as handle:
            catalogs[code] = json.load(handle)
    return catalogs


def normalize_lang(lang: str | None) -> str:
    return lang if lang in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


def t(lang: str | None, key: str, **kwargs: Any) -> str:
    """Translate a key. Falls back to Amharic, then to the key itself (visible in tests)."""
    catalogs = load_locales()
    code = normalize_lang(lang)
    value = catalogs.get(code, {}).get(key)
    if value is None:
        value = catalogs.get(DEFAULT_LANGUAGE, {}).get(key, key)
    if kwargs:
        try:
            return value.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return value
    return value


def has_key(lang: str, key: str) -> bool:
    return key in load_locales().get(lang, {})

"""Locale files must stay complete and use the same placeholders."""

from __future__ import annotations

import json
import re
from pathlib import Path

LOCALES = Path(__file__).resolve().parent.parent / "bot" / "locales"
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def load(lang: str) -> dict[str, str]:
    return json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))


def test_locale_files_exist_and_are_valid_json():
    for lang in ("am", "en"):
        data = load(lang)
        assert isinstance(data, dict) and data
        assert all(isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in data.items())


def test_same_keys_in_both_languages():
    en, am = load("en"), load("am")
    assert set(en) == set(am)


def test_same_placeholders_in_both_languages():
    en, am = load("en"), load("am")
    mismatches = []
    for key in sorted(set(en) & set(am)):
        if set(PLACEHOLDER.findall(en[key])) != set(PLACEHOLDER.findall(am[key])):
            mismatches.append(key)
    assert mismatches == []


def test_core_flow_keys_exist():
    en = load("en")
    required = [
        "start.welcome",
        "buyer.individual",
        "buyer.trader",
        "cart.btn.checkout",
        "co.btn.confirm",
        "order.received",
        "product.btn.add",
        "product.btn.buy_now",
        "admin.home.title",
        "admin.alert.title",
        "reg.shop_title",
        "privacy.deleted",
        "err.generic",
    ]
    for key in required:
        assert key in en, key

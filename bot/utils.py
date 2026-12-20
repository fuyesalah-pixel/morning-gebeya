"""Small shared helpers: validation, formatting, dates and callback parsing."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

PHONE_RE = re.compile(r"^(?:\+?251[79]\d{8}|0[79]\d{8})$")
USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,31}$")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(value: str | None, max_len: int | None = None) -> str:
    text = CONTROL_RE.sub("", value or "").strip()
    text = re.sub(r"[ \t]+", " ", text)
    if max_len is not None:
        text = text[:max_len]
    return text


def normalize_phone(raw: str | None) -> str | None:
    """Return +2519XXXXXXXX / +2517XXXXXXXX, or None for an invalid number."""
    if not raw:
        return None
    compact = re.sub(r"[\s\-()]", "", raw.strip())
    if not PHONE_RE.match(compact):
        return None
    if compact.startswith("+"):
        compact = compact[1:]
    if compact.startswith("251"):
        return "+" + compact
    return "+251" + compact[1:]


def parse_money(raw: str | None, *, allow_zero: bool = False, max_value: Decimal = Decimal("99999999.99")) -> Decimal | None:
    if raw is None:
        return None
    cleaned = raw.replace(",", "").replace("ETB", "").replace("ብር", "").strip()
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    if value < 0 or (value == 0 and not allow_zero):
        return None
    if value > max_value:
        return None
    return value.quantize(Decimal("0.01"))


def parse_int(raw: str | int | None, *, minimum: int = 0, maximum: int = 1_000_000) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    if value < minimum or value > maximum:
        return None
    return value


def parse_callback_ints(data: str, prefix: str, count: int) -> tuple[int, ...] | None:
    """Parse ``prefix:int:int...`` strictly; return None on malformed/expired data."""
    if not data.startswith(prefix):
        return None
    parts = data[len(prefix):].split(":")
    if len(parts) != count:
        return None
    values: list[int] = []
    for part in parts:
        if not re.fullmatch(r"-?\d{1,12}", part):
            return None
        values.append(int(part))
    return tuple(values)


def money(value: Decimal | int | float | str) -> str:
    return f"{Decimal(str(value)):,.2f}"


def esc(value: object) -> str:
    return html.escape(str(value), quote=False)


def truncate(text: str, limit: int, suffix: str = "…") -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(suffix))].rstrip() + suffix


def utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_local(naive_utc: datetime, tz_name: str) -> datetime:
    return naive_utc.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz_name))


def format_local(naive_utc: datetime, tz_name: str, fmt: str = "%Y-%m-%d %H:%M") -> str:
    try:
        return to_local(naive_utc, tz_name).strftime(fmt)
    except Exception:
        return naive_utc.strftime(fmt)


def tier_price(product, quantity: int) -> Decimal:
    """Lowest configured tier price whose minimum quantity is met."""
    price = Decimal(str(product.wholesale_price))
    tiers = product.price_tiers or []
    best_qty: int | None = None
    for tier in tiers:
        try:
            min_qty = int(tier.get("min_qty", 0))
            tier_unit = Decimal(str(tier.get("price")))
        except (InvalidOperation, TypeError, ValueError, AttributeError):
            continue
        if quantity >= min_qty and min_qty > 0 and (best_qty is None or min_qty > best_qty):
            best_qty = min_qty
            price = tier_unit
    return price.quantize(Decimal("0.01"))

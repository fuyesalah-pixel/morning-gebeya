"""Persistent bot settings stored in the ``settings`` table as JSON values."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import PAYMENT_METHOD_IDS
from bot.models import Setting

DEFAULT_SETTINGS: dict[str, Any] = {
    "order_mode": "in_bot",
    "trader_approval_required": True,
    "sales_agent_username": "",
    "delivery_fee": "150.00",
    "other_region_delivery_fee": "300.00",
    "payment_methods": list(PAYMENT_METHOD_IDS),
    "telebirr_number": "",
    "cbe_birr_number": "",
    "bank_details": "",
    "welcome_message": "",
    "admin_group_id": None,
}


def _encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _decode(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw


async def bootstrap_settings(session: AsyncSession, initial: dict[str, Any] | None = None) -> None:
    """Insert missing settings rows. Existing rows are left untouched."""
    values = dict(DEFAULT_SETTINGS)
    for key, value in (initial or {}).items():
        if value is not None:
            values[key] = value
    existing = set((await session.scalars(select(Setting.key))).all())
    for key, value in values.items():
        if key not in existing:
            session.add(Setting(key=key, value=_encode(value)))
    await session.flush()


async def get_setting(session: AsyncSession, key: str, default: Any = None) -> Any:
    row = await session.get(Setting, key)
    if row is None:
        return default if default is not None else DEFAULT_SETTINGS.get(key)
    return _decode(row.value)


async def get_settings_map(session: AsyncSession) -> dict[str, Any]:
    rows = (await session.scalars(select(Setting))).all()
    values = dict(DEFAULT_SETTINGS)
    for row in rows:
        values[row.key] = _decode(row.value)
    return values


async def set_setting(session: AsyncSession, key: str, value: Any) -> None:
    row = await session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=_encode(value)))
    else:
        row.value = _encode(value)
    await session.flush()


def enabled_payment_methods(settings_map: dict[str, Any]) -> list[str]:
    raw = settings_map.get("payment_methods") or []
    if not isinstance(raw, list):
        raw = list(PAYMENT_METHOD_IDS)
    enabled = [m for m in PAYMENT_METHOD_IDS if m in raw]
    return enabled or ["cod"]

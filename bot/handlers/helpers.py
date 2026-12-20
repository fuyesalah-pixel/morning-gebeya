"""Small helpers shared by handler routers."""

from __future__ import annotations

from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from bot.i18n import t
from bot.keyboards.checkout import redirect_order_kb
from bot.keyboards.common import btn, kb
from bot.services.pricing import is_wholesale
from bot.services.settings import enabled_payment_methods, get_settings_map
from bot.texts import buyer_notice, buyer_type_label
from bot.ui import show


def label_set(*keys: str) -> set[str]:
    """All localized variants of reply-keyboard labels, for text matching."""
    return {t(lang, key) for lang in ("am", "en") for key in keys}


async def ctx_settings(session: AsyncSession) -> dict:
    return await get_settings_map(session)


def approval_required(settings_map: dict) -> bool:
    return bool(settings_map.get("trader_approval_required", True))


def wholesale_for(user, settings_map: dict) -> bool:
    return is_wholesale(user, approval_required(settings_map))


def agent_username(settings_map: dict) -> str:
    return str(settings_map.get("sales_agent_username") or "").strip().lstrip("@")


def main_menu_text(lang: str, user, settings_map: dict) -> str:
    text = t(lang, "menu.title")
    notice = buyer_notice(user, approval_required(settings_map), lang)
    if notice:
        text += "\n\n" + notice
    return text


async def show_redirect(callback: CallbackQuery, lang: str, prefill: str, settings_map: dict) -> None:
    from bot.keyboards.customer import ask_agent_url

    username = agent_username(settings_map)
    if not username:
        await show(
            callback,
            t(lang, "co.redirect_no_agent"),
            kb([[btn(t(lang, "common.home"), "menu:home")]]),
        )
        return
    await show(callback, t(lang, "co.redirect_intro"), redirect_order_kb(lang, ask_agent_url(username, prefill)))


def enabled_payments(settings_map: dict) -> list[str]:
    return enabled_payment_methods(settings_map)


def buyer_type_text(user, settings_map: dict, lang: str) -> str:
    return buyer_type_label(user, approval_required(settings_map), lang)

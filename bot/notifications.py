"""Outbound notifications: admin alerts and customer status updates."""

from __future__ import annotations

import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.i18n import t
from bot.keyboards.admin import admin_alert_kb, admin_bulk_alert_kb
from bot.keyboards.common import btn, kb
from bot.models import Admin, Order, User
from bot.texts import admin_order_alert_text

logger = logging.getLogger(__name__)


async def safe_send(
    bot: Bot,
    chat_id: int,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = "HTML",
) -> bool:
    """Send one message, absorbing blocked-chat and rate-limit errors."""
    for attempt in range(2):
        try:
            await bot.send_message(chat_id, text, reply_markup=reply_markup, parse_mode=parse_mode, disable_web_page_preview=True)
            return True
        except TelegramRetryAfter as exc:
            if attempt == 0:
                import asyncio

                await asyncio.sleep(float(exc.retry_after) + 0.5)
                continue
            logger.warning("Rate limited while notifying %s", chat_id)
            return False
        except TelegramForbiddenError:
            logger.info("Recipient %s blocked the bot or is unreachable", chat_id)
            return False
        except TelegramAPIError as exc:
            logger.warning("Notification to %s failed: %s", chat_id, exc)
            return False
    return False


async def admin_targets(
    session: AsyncSession,
    settings_map: dict,
    *,
    fallback_admin_ids: list[int],
    default_lang: str = "am",
) -> list[tuple[int, str]]:
    """Resolve admin group (if configured) or each admin's DM with their language."""
    group = settings_map.get("admin_group_id")
    if group:
        try:
            return [(int(group), default_lang)]
        except (TypeError, ValueError):
            logger.warning("Invalid admin_group_id setting: %r", group)
    admin_ids = list((await session.scalars(select(Admin.telegram_id))).all())
    if not admin_ids:
        admin_ids = list(fallback_admin_ids)
    if not admin_ids:
        return []
    rows = (
        await session.execute(
            select(User.telegram_id, User.language).where(User.telegram_id.in_(admin_ids))
        )
    ).all()
    languages = {row[0]: row[1] for row in rows}
    return [(tg_id, languages.get(tg_id, default_lang)) for tg_id in admin_ids]


async def notify_admins_order(
    bot: Bot,
    session: AsyncSession,
    order: Order,
    settings_map: dict,
    *,
    fallback_admin_ids: list[int],
    default_lang: str = "am",
    tz_name: str = "Africa/Addis_Ababa",
) -> int:
    targets = await admin_targets(
        session, settings_map, fallback_admin_ids=fallback_admin_ids, default_lang=default_lang
    )
    if not targets:
        logger.warning("No admin recipients configured for order %s", order.order_no)
        return 0
    sent = 0
    for chat_id, lang in targets:
        text = admin_order_alert_text(order, lang, tz_name)
        if await safe_send(bot, chat_id, text, reply_markup=admin_alert_kb(lang, order)):
            sent += 1
    return sent


async def notify_admins_simple(
    bot: Bot,
    session: AsyncSession,
    key: str,
    settings_map: dict,
    *,
    fallback_admin_ids: list[int],
    default_lang: str = "am",
    markup_builder=None,
    **kwargs: object,
) -> int:
    targets = await admin_targets(
        session, settings_map, fallback_admin_ids=fallback_admin_ids, default_lang=default_lang
    )
    sent = 0
    for chat_id, lang in targets:
        text = t(lang, key, **kwargs)
        markup = markup_builder(lang) if markup_builder else None
        if await safe_send(bot, chat_id, text, reply_markup=markup):
            sent += 1
    return sent


async def notify_bulk_request(bot: Bot, session: AsyncSession, request, settings_map: dict, *, fallback_admin_ids: list[int], default_lang: str = "am", tz_name: str = "Africa/Addis_Ababa") -> int:
    from bot.utils import format_local

    targets = await admin_targets(session, settings_map, fallback_admin_ids=fallback_admin_ids, default_lang=default_lang)
    user = request.user
    sent = 0
    for chat_id, lang in targets:
        text = t(
            lang,
            "bulk.admin_notify",
            id=request.id,
            name=user.name or "—" if user else "—",
            buyer=t(lang, "summary.trader" if user and user.buyer_type == "trader" else "summary.individual"),
            phone=(user.phone if user else None) or "—",
            shop=(user.shop_name if user else None) or "—",
            details=request.details,
            date=format_local(request.created_at, tz_name),
        )
        if await safe_send(bot, chat_id, text, reply_markup=admin_bulk_alert_kb(lang, request)):
            sent += 1
    return sent


async def notify_customer_order_status(bot: Bot, order: Order, lang: str) -> bool:
    if order.status == "cancelled":
        if order.cancel_reason:
            text = t(lang, "order.notify.cancelled", order_no=order.order_no, reason=order.cancel_reason)
        else:
            text = t(lang, "order.notify.cancelled_no_reason", order_no=order.order_no)
    else:
        text = t(lang, f"order.notify.{order.status}", order_no=order.order_no)
    markup = kb([[btn(t(lang, "order.btn.track"), f"order:view:{order.id}")]])
    return await safe_send(bot, order.user_id, text, reply_markup=markup)


async def notify_customer_simple(bot: Bot, telegram_id: int, lang: str, key: str, **kwargs: object) -> bool:
    return await safe_send(bot, telegram_id, t(lang, key, **kwargs))

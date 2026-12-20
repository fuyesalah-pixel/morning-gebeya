"""Customer settings, help, privacy, order tracking and buyer-type switching."""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, ReplyKeyboardRemove
from sqlalchemy.ext.asyncio import AsyncSession

from bot.constants import OTHER_REGION
from bot.handlers.common import show_main_menu_callback
from bot.handlers.helpers import agent_username, approval_required, buyer_type_text
from bot.i18n import t
from bot.keyboards.common import btn, kb
from bot.keyboards.customer import (
    buyer_type_kb,
    help_kb,
    language_kb,
    order_detail_kb,
    orders_list_kb,
    privacy_confirm_kb,
    privacy_kb,
    saved_clear_kb,
    saved_details_kb,
    settings_kb,
)
from bot.models import User
from bot.services import catalog as catalog_service
from bot.services.orders import get_user_order, list_user_orders
from bot.services.settings import get_settings_map
from bot.services.users import delete_user_data
from bot.texts import (
    buyer_type_label,
    order_body_text,
    order_summary_text,
)
from bot.ui import answer, show
from bot.utils import clean_text, esc

logger = logging.getLogger(__name__)
router = Router(name="customer")


def _address_value(user: User, lang: str) -> str:
    if not user.saved_city and not user.saved_address:
        return t(lang, "settings.saved_none")
    city = t(lang, "checkout.other_region") if user.saved_city == OTHER_REGION else (user.saved_city or "")
    address = user.saved_address or ""
    return f"{city} — {address}".strip(" —") or t(lang, "settings.saved_none")


def _settings_text(user: User, settings_map: dict, lang: str) -> str:
    approval = approval_required(settings_map)
    return t(
        lang,
        "settings.title",
        language=t(lang, "lang.name_am" if user.language == "am" else "lang.name_en"),
        buyer_type=buyer_type_label(user, approval, lang),
        phone=esc(user.phone or t(lang, "settings.saved_none")),
        name=esc(user.name or t(lang, "settings.saved_none")),
        address=esc(_address_value(user, lang)),
    )


# ---------------------------------------------------------------- buyer type


@router.callback_query(F.data == "menu:buyer_type")
async def menu_buyer_type(callback: CallbackQuery, lang: str) -> None:
    await answer(callback)
    await show(callback, t(lang, "buyer.choose_title"), buyer_type_kb(lang, back_cb="menu:settings"))


@router.callback_query(F.data == "bt:individual")
async def buyer_individual(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    user.buyer_type = "individual"
    await answer(callback, t(lang, "buyer.switched_individual"))
    await show_main_menu_callback(callback, session, user, lang, state)


@router.callback_query(F.data == "bt:trader")
async def buyer_trader(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    settings_map = await get_settings_map(session)
    approval = approval_required(settings_map)
    user.buyer_type = "trader"
    if not approval:
        user.trader_status = "approved"
        await answer(callback, t(lang, "buyer.switched_trader"))
        await show_main_menu_callback(callback, session, user, lang, state)
        return
    if user.trader_status in {"approved", "pending"}:
        await answer(callback, t(lang, "buyer.switched_trader"))
        await show_main_menu_callback(callback, session, user, lang, state)
        return
    await state.clear()
    await answer(callback)
    from bot.handlers.trader import start_trader_registration

    await start_trader_registration(callback, state, lang)


# ---------------------------------------------------------------- settings


@router.callback_query(F.data == "menu:settings")
async def menu_settings(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    await answer(callback)
    settings_map = await get_settings_map(session)
    await show(callback, _settings_text(user, settings_map, lang), settings_kb(lang))


@router.callback_query(F.data == "menu:language")
async def menu_language(callback: CallbackQuery, lang: str) -> None:
    await answer(callback)
    await show(callback, t(lang, "settings.language_title"), language_kb(lang, "menu:settings"))


@router.callback_query(F.data == "menu:saved")
async def menu_saved(callback: CallbackQuery, user: User, lang: str) -> None:
    await answer(callback)
    has_saved = bool(user.name or user.phone or user.saved_address or user.saved_city)
    text = t(
        lang,
        "settings.saved_title",
        name=esc(user.name or t(lang, "settings.saved_none")),
        phone=esc(user.phone or t(lang, "settings.saved_none")),
        address=esc(_address_value(user, lang)),
    )
    await show(callback, text, saved_details_kb(lang, has_saved))


@router.callback_query(F.data == "saved:clear")
async def saved_clear(callback: CallbackQuery, lang: str) -> None:
    await answer(callback)
    await show(callback, t(lang, "settings.clear_saved_confirm"), saved_clear_kb(lang))


@router.callback_query(F.data == "saved:clear:yes")
async def saved_clear_yes(callback: CallbackQuery, user: User, lang: str) -> None:
    user.name = None
    user.phone = None
    user.saved_city = None
    user.saved_address = None
    await answer(callback, t(lang, "settings.saved_cleared"))
    text = t(
        lang,
        "settings.saved_title",
        name=t(lang, "settings.saved_none"),
        phone=t(lang, "settings.saved_none"),
        address=t(lang, "settings.saved_none"),
    )
    await show(callback, text, saved_details_kb(lang, False))


# ---------------------------------------------------------------- help & privacy


@router.callback_query(F.data == "menu:help")
async def menu_help(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    await answer(callback)
    settings_map = await get_settings_map(session)
    username = agent_username(settings_map)
    text = t(lang, "help.title")
    if not username:
        text += "\n\n" + t(lang, "help.agent_missing")
    await show(
        callback,
        text,
        help_kb(
            lang,
            agent_url=f"https://t.me/{username}" if username else None,
            show_bulk=user.buyer_type == "trader",
        ),
    )


@router.callback_query(F.data.startswith("menu:privacy:"))
async def menu_privacy(callback: CallbackQuery, lang: str) -> None:
    src = callback.data.rsplit(":", 1)[-1]
    if src not in {"settings", "help"}:
        src = "help"
    await answer(callback)
    await show(callback, t(lang, "privacy.title"), privacy_kb(lang, src))


@router.callback_query(F.data.startswith("privacy:delete:"))
async def privacy_delete(callback: CallbackQuery, lang: str) -> None:
    src = callback.data.rsplit(":", 1)[-1]
    if src not in {"settings", "help"}:
        src = "help"
    await answer(callback)
    await show(callback, t(lang, "privacy.confirm"), privacy_confirm_kb(lang, src))


@router.callback_query(F.data.startswith("privacy:delete_yes:"))
async def privacy_delete_yes(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext
) -> None:
    await state.clear()
    await answer(callback)
    chat_id = callback.message.chat.id
    old_message_id = callback.message.message_id
    bot = callback.bot
    await delete_user_data(session, user)
    await session.commit()
    try:
        await bot.delete_message(chat_id, old_message_id)
    except Exception:  # noqa: BLE001
        pass
    await bot.send_message(chat_id, t(lang, "privacy.deleted"), reply_markup=ReplyKeyboardRemove())


# ---------------------------------------------------------------- orders


@router.callback_query(F.data == "orders:list")
async def orders_list(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    await answer(callback)
    orders = await list_user_orders(session, user.telegram_id, limit=10)
    if not orders:
        text = t(lang, "orders.empty")
        markup = kb(
            [
                [btn(t(lang, "cart.btn.keep"), "ct:home"), btn(t(lang, "common.home"), "menu:home")],
            ]
        )
        await show(callback, text, markup)
        return
    await show(callback, t(lang, "orders.title"), orders_list_kb(lang, orders))


@router.callback_query(F.data.startswith("order:view:"))
async def order_view(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    raw = callback.data[len("order:view:"):]
    if not raw.isdigit():
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    order = await get_user_order(session, user.telegram_id, int(raw))
    if order is None:
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    await state.clear()
    await answer(callback)
    text = (
        t(lang, "orders.detail_title", order_no=esc(order.order_no))
        + "\n\n"
        + order_body_text(order, lang)
        + "\n\n"
        + t(lang, f"orders.progress.{order.status}")
    )
    await show(callback, text, order_detail_kb(lang))

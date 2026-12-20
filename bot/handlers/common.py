"""Start, persistent menu, language switching and global cancel handling."""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.handlers.helpers import label_set, main_menu_text
from bot.i18n import t
from bot.keyboards.common import reply_menu_kb
from bot.keyboards.customer import language_kb, main_menu_kb, start_kb
from bot.models import User
from bot.services import catalog as catalog_service
from bot.services.settings import get_settings_map
from bot.texts import buyer_notice
from bot.ui import answer, send_inline_with_persistent, show
from bot.utils import esc

logger = logging.getLogger(__name__)
router = Router(name="common")

MENU_TEXTS = label_set("reply.menu")
CART_TEXTS = label_set("reply.cart")
CANCEL_TEXTS = label_set("reply.cancel")


async def show_main_menu_callback(callback, session: AsyncSession, user: User, lang: str, state: FSMContext | None = None, *, notice: str | None = None) -> None:
    if state is not None:
        await state.clear()
    settings_map = await get_settings_map(session)
    categories = await catalog_service.list_top_categories(session)
    text = main_menu_text(lang, user, settings_map)
    if notice:
        text = notice + "\n\n" + text
    await show(callback, text, main_menu_kb(lang, categories, show_bulk=user.buyer_type == "trader"))


def start_text(lang: str, settings_map: dict) -> str:
    text = t(lang, "start.welcome") + "\n\n" + t(lang, "start.explain")
    custom = str(settings_map.get("welcome_message") or "").strip()
    if custom:
        text += "\n\n" + esc(custom)
    return text


async def cart_text_and_markup(session: AsyncSession, user: User, lang: str):
    from bot.handlers.cart import build_cart_screen

    return await build_cart_screen(session, user, lang)


async def send_main_menu_new(bot, chat_id: int, session: AsyncSession, user: User, lang: str) -> None:
    settings_map = await get_settings_map(session)
    categories = await catalog_service.list_top_categories(session)
    markup = main_menu_kb(lang, categories, show_bulk=user.buyer_type == "trader")
    await send_inline_with_persistent(bot, chat_id, main_menu_text(lang, user, settings_map), lang, markup)


@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    settings_map = await get_settings_map(session)
    if user.buyer_type is None:
        markup = start_kb(lang)
        text = start_text(lang, settings_map)
    else:
        categories = await catalog_service.list_top_categories(session)
        markup = main_menu_kb(lang, categories, show_bulk=user.buyer_type == "trader")
        text = main_menu_text(lang, user, settings_map)
    await send_inline_with_persistent(message.bot, message.chat.id, text, lang, markup, set_reply_keyboard=True)


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    await send_main_menu_new(message.bot, message.chat.id, session, user, lang)


@router.message(F.text.in_(MENU_TEXTS))
async def reply_menu(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    await send_main_menu_new(message.bot, message.chat.id, session, user, lang)


@router.message(F.text.in_(CART_TEXTS))
async def reply_cart(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    text, markup = await cart_text_and_markup(session, user, lang)
    await send_inline_with_persistent(message.bot, message.chat.id, text, lang, markup, set_reply_keyboard=True)


@router.message(F.text.in_(CANCEL_TEXTS))
async def reply_cancel(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    await send_main_menu_new(message.bot, message.chat.id, session, user, lang)


@router.callback_query(F.data == "menu:home")
async def cb_home(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    await state.clear()
    await answer(callback)
    settings_map = await get_settings_map(session)
    categories = await catalog_service.list_top_categories(session)
    markup = main_menu_kb(lang, categories, show_bulk=user.buyer_type == "trader")
    await show(callback, main_menu_text(lang, user, settings_map), markup)


@router.callback_query(F.data.startswith("lang:set:"))
async def cb_lang_set(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    parts = callback.data.split(":")
    if len(parts) != 4 or parts[2] not in {"am", "en"}:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    new_lang = parts[2]
    src = parts[3]
    user.language = new_lang
    await answer(callback)
    chat_id = callback.message.chat.id
    bot = callback.bot
    if src == "start":
        settings_map = await get_settings_map(session)
        if user.buyer_type is None:
            await show(callback, start_text(new_lang, settings_map), start_kb(new_lang))
        else:
            categories = await catalog_service.list_top_categories(session)
            await show(
                callback,
                main_menu_text(new_lang, user, settings_map),
                main_menu_kb(new_lang, categories, show_bulk=user.buyer_type == "trader"),
            )
    elif src == "settings":
        await show(callback, t(new_lang, "settings.language_title"), language_kb(new_lang, "menu:settings"))
    else:
        await answer(callback, t(new_lang, "err.expired"), alert=True)
        return
    try:
        await bot.send_message(chat_id, t(new_lang, "reply.language_changed"), reply_markup=reply_menu_kb(new_lang))
    except Exception:  # noqa: BLE001 - keyboard refresh is best-effort
        logger.debug("Could not refresh reply keyboard", exc_info=True)


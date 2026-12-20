"""Last-resort handlers: random text, unknown commands and expired/unknown buttons."""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.i18n import t
from bot.keyboards.common import btn, kb
from bot.ui import answer

logger = logging.getLogger(__name__)
router = Router(name="fallback")


def _fallback_kb(lang: str):
    return kb([[btn(t(lang, "common.home"), "menu:home"), btn(t(lang, "menu.help"), "menu:help")]])


@router.callback_query()
async def unknown_callback(callback: CallbackQuery, lang: str, state: FSMContext) -> None:
    """Expired buttons, duplicate taps on finished flows or forged callbacks."""
    await answer(callback, t(lang, "err.expired"), alert=True)
    try:
        await callback.bot.send_message(
            callback.message.chat.id,
            t(lang, "fallback.text"),
            parse_mode="HTML",
            reply_markup=_fallback_kb(lang),
            disable_web_page_preview=True,
        )
    except Exception:  # noqa: BLE001
        logger.debug("Could not send fallback message", exc_info=True)


@router.message(F.text.startswith("/"))
async def unknown_command(message: Message, state: FSMContext, lang: str) -> None:
    await state.clear()
    await message.answer(t(lang, "fallback.text"), parse_mode="HTML", reply_markup=_fallback_kb(lang))


@router.message()
async def random_input(message: Message, state: FSMContext, lang: str) -> None:
    await state.clear()
    await message.answer(t(lang, "fallback.text"), parse_mode="HTML", reply_markup=_fallback_kb(lang))

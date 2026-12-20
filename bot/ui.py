"""Telegram rendering helpers: edit-in-place, media cards, reply keyboards."""

from __future__ import annotations

import logging
from typing import Any

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputMediaVideo,
    Message,
    ReplyKeyboardMarkup,
)

from bot.i18n import t
from bot.keyboards.common import kb, btn, reply_menu_kb

logger = logging.getLogger(__name__)


async def answer(callback: CallbackQuery, text: str | None = None, *, alert: bool = False) -> None:
    try:
        await callback.answer(text=text, show_alert=alert)
    except TelegramBadRequest:
        pass


async def edit_markup(callback: CallbackQuery, markup: InlineKeyboardMarkup | None) -> None:
    try:
        await callback.bot.edit_message_reply_markup(
            chat_id=callback.message.chat.id,
            message_id=callback.message.message_id,
            reply_markup=markup,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            logger.debug("edit_markup skipped: %s", exc)
    except TelegramAPIError as exc:
        logger.debug("edit_markup failed: %s", exc)


async def _delete_message(bot, chat_id: int, message_id: int) -> None:
    try:
        await bot.delete_message(chat_id, message_id)
    except TelegramAPIError:
        logger.debug("Could not delete message %s in %s", message_id, chat_id)


async def show(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    *,
    media_type: str | None = None,
    file_id: str | None = None,
    disable_preview: bool = True,
) -> Message | None:
    """Edit the callback message into the next screen, switching text <-> media safely."""
    bot = callback.bot
    message = callback.message
    chat_id = message.chat.id
    message_id = message.message_id

    if media_type in {"photo", "video"} and file_id:
        if message.text is None and (message.photo or message.video):
            try:
                media = (
                    InputMediaPhoto(media=file_id, caption=text, parse_mode="HTML")
                    if media_type == "photo"
                    else InputMediaVideo(media=file_id, caption=text, parse_mode="HTML")
                )
                await bot.edit_message_media(chat_id=chat_id, message_id=message_id, media=media, reply_markup=reply_markup)
                return message
            except TelegramBadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    return message
                logger.info("edit_message_media failed, replacing message: %s", exc)
        await _delete_message(bot, chat_id, message_id)
        try:
            if media_type == "photo":
                return await bot.send_photo(chat_id, file_id, caption=text, parse_mode="HTML", reply_markup=reply_markup)
            return await bot.send_video(chat_id, file_id, caption=text, parse_mode="HTML", reply_markup=reply_markup)
        except TelegramBadRequest as exc:
            logger.warning("Sending media card failed (%s); falling back to text card", exc)
            return await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=reply_markup, disable_web_page_preview=True)

    # Text screen
    if message.text is not None:
        try:
            await bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                reply_markup=reply_markup,
                disable_web_page_preview=disable_preview,
            )
            return message
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return message
            logger.info("edit_message_text failed, replacing message: %s", exc)
    await _delete_message(bot, chat_id, message_id)
    try:
        return await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=reply_markup, disable_web_page_preview=disable_preview)
    except TelegramBadRequest as exc:
        logger.warning("Could not render screen: %s", exc)
        return None


async def ensure_reply_keyboard(bot, chat_id: int, lang: str) -> None:
    """Set/refresh the persistent bottom reply keyboard without leaving extra clutter."""
    try:
        msg = await bot.send_message(chat_id, "\u200b", reply_markup=reply_menu_kb(lang), disable_notification=True)
        await bot.delete_message(chat_id, msg.message_id)
    except TelegramAPIError:
        logger.debug("Could not refresh reply keyboard for %s", chat_id, exc_info=True)


async def send_inline_with_persistent(
    bot,
    chat_id: int,
    text: str,
    lang: str,
    inline_markup: InlineKeyboardMarkup,
    *,
    disable_preview: bool = True,
    set_reply_keyboard: bool = False,
) -> Message:
    """Send a bot message with inline buttons. Optionally refresh the bottom reply keyboard."""
    if set_reply_keyboard:
        await ensure_reply_keyboard(bot, chat_id, lang)
    return await bot.send_message(
        chat_id, text, parse_mode="HTML", reply_markup=inline_markup, disable_web_page_preview=disable_preview
    )


async def send_with_reply_keyboard(
    bot,
    chat_id: int,
    text: str,
    reply_markup: ReplyKeyboardMarkup,
    *,
    old_message_id: int | None = None,
) -> Message:
    """Replace a bot prompt (optionally deleting the previous one) with a reply-keyboard prompt."""
    if old_message_id is not None:
        await _delete_message(bot, chat_id, old_message_id)
    return await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=reply_markup, disable_web_page_preview=True)


async def send_home(bot, chat_id: int, lang: str, *, text_key: str = "menu.title", reply_keyboard: bool = False) -> Message:
    """Send the persistent main-menu style entry message (reply keyboard set, inline Home button)."""
    home_kb = kb([[btn(t(lang, "menu.cart"), "cart:view"), btn(t(lang, "menu.search"), "menu:search")]])
    if reply_keyboard:
        return await send_inline_with_persistent(bot, chat_id, t(lang, text_key), lang, home_kb)
    return await bot.send_message(chat_id, t(lang, text_key), parse_mode="HTML", reply_markup=home_kb)


def main_menu_button_kb(lang: str) -> InlineKeyboardMarkup:
    return kb([[btn(t(lang, "common.home"), "menu:home")]])

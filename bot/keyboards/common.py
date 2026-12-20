"""Reply keyboards and small inline helpers shared by all handlers."""

from __future__ import annotations

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from bot.i18n import t


def btn(text: str, data: str) -> InlineKeyboardButton:
    if len(data.encode("utf-8")) > 64:
        raise ValueError(f"callback_data exceeds 64 bytes: {data!r}")
    return InlineKeyboardButton(text=text, callback_data=data)


def url_btn(text: str, url: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, url=url)


def kb(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def reply_menu_kb(lang: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text=t(lang, "reply.menu")),
                KeyboardButton(text=t(lang, "reply.cart")),
            ]
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def reply_phone_kb(lang: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t(lang, "reply.share_phone"), request_contact=True)],
            [
                KeyboardButton(text=t(lang, "reply.type_instead")),
                KeyboardButton(text=t(lang, "reply.cancel")),
            ],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def reply_location_kb(lang: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t(lang, "reply.share_location"), request_location=True)],
            [
                KeyboardButton(text=t(lang, "reply.type_instead")),
                KeyboardButton(text=t(lang, "reply.cancel")),
            ],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )




def back_home_rows(lang: str, back_cb: str | None = None) -> list[list[InlineKeyboardButton]]:
    rows: list[list[InlineKeyboardButton]] = []
    if back_cb:
        rows.append([btn(t(lang, "common.back"), back_cb), btn(t(lang, "common.home"), "menu:home")])
    else:
        rows.append([btn(t(lang, "common.home"), "menu:home")])
    return rows


def cancel_row(lang: str, cancel_cb: str) -> list[InlineKeyboardButton]:
    return [btn(t(lang, "common.cancel"), cancel_cb)]

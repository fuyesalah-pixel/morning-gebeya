"""Inline keyboards for checkout and trader-only forms."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.constants import ADDIS_SUBCITIES, OTHER_REGION
from bot.i18n import t
from bot.keyboards.common import btn, kb


def use_saved_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "co.btn.use_saved"), "co:use_saved")],
            [btn(t(lang, "co.btn.new_details"), "co:new_details"), btn(t(lang, "common.cancel"), "co:cancel")],
        ]
    )


def name_kb(lang: str, name: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "co.btn.use_name", name=name), "co:use_name")],
            [btn(t(lang, "common.cancel"), "co:cancel")],
        ]
    )


def delivery_method_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "co.btn.delivery"), "co:delivery"), btn(t(lang, "co.btn.pickup"), "co:pickup")],
            [btn(t(lang, "common.cancel"), "co:cancel")],
        ]
    )


def city_kb(lang: str) -> InlineKeyboardMarkup:
    buttons = [btn(city, f"co:city:{city}") for city in ADDIS_SUBCITIES]
    buttons.append(btn(t(lang, "co.btn.other_region"), f"co:city:{OTHER_REGION}"))
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([btn(t(lang, "common.back"), "co:delivery"), btn(t(lang, "common.cancel"), "co:cancel")])
    return kb(rows)


def payment_kb(lang: str, enabled: list[str]) -> InlineKeyboardMarkup:
    keys = {
        "cod": "co.pay.cod",
        "telebirr": "co.pay.telebirr",
        "cbe_birr": "co.pay.cbe_birr",
        "bank_transfer": "co.pay.bank_transfer",
    }
    buttons = [btn(t(lang, keys[m]), f"co:pay:{m}") for m in enabled if m in keys]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([btn(t(lang, "common.cancel"), "co:cancel")])
    return kb(rows)


def payment_instructions_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "co.btn.paid"), "co:paid"), btn(t(lang, "co.btn.choose_other_pay"), "co:paymenu")],
            [btn(t(lang, "common.cancel"), "co:cancel")],
        ]
    )


def proof_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "co.btn.choose_other_pay"), "co:paymenu"), btn(t(lang, "common.cancel"), "co:cancel")],
        ]
    )


def summary_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "co.btn.confirm"), "co:confirm")],
            [btn(t(lang, "co.btn.edit"), "co:edit"), btn(t(lang, "co.btn.cancel"), "co:cancel")],
            [btn(t(lang, "common.home"), "menu:home")],
        ]
    )


def edit_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "co.btn.edit_phone"), "co:edit_phone"), btn(t(lang, "co.btn.edit_name"), "co:edit_name")],
            [btn(t(lang, "co.btn.edit_delivery"), "co:edit_delivery"), btn(t(lang, "co.btn.edit_payment"), "co:edit_payment")],
            [btn(t(lang, "common.back"), "co:summary"), btn(t(lang, "common.cancel"), "co:cancel")],
        ]
    )


def order_complete_kb(lang: str, order_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "order.btn.track"), f"order:view:{order_id}"), btn(t(lang, "order.btn.my_orders"), "orders:list")],
            [btn(t(lang, "order.btn.shop_more"), "ct:home"), btn(t(lang, "common.home"), "menu:home")],
        ]
    )


def redirect_order_kb(lang: str, url: str | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if url:
        from bot.keyboards.common import url_btn

        rows.append([url_btn(t(lang, "co.btn.open_agent"), url)])
    rows.append([btn(t(lang, "common.home"), "menu:home")])
    return kb(rows)


# ---------------------------------------------------------------- trader registration / bulk / orders


def trader_reg_cancel_kb(lang: str) -> InlineKeyboardMarkup:
    return kb([[btn(t(lang, "common.cancel"), "reg:cancel")]])


def bulk_text_kb(lang: str, back: bool = True) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if back:
        rows.append([btn(t(lang, "common.back"), "bulk:prev"), btn(t(lang, "common.cancel"), "bulk:cancel")])
    else:
        rows.append([btn(t(lang, "common.cancel"), "bulk:cancel")])
    return kb(rows)


def bulk_notes_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "bulk.btn.skip_notes"), "bulk:skip_notes")],
            [btn(t(lang, "common.back"), "bulk:prev"), btn(t(lang, "common.cancel"), "bulk:cancel")],
        ]
    )


def bulk_confirm_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "bulk.btn.send"), "bulk:send")],
            [btn(t(lang, "common.back"), "bulk:prev"), btn(t(lang, "common.cancel"), "bulk:cancel")],
        ]
    )


def bulk_done_kb(lang: str) -> InlineKeyboardMarkup:
    return kb([[btn(t(lang, "common.home"), "menu:home")]])

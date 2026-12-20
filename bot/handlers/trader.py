"""Trader registration (with admin approval) and bulk quote requests."""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.handlers.common import show_main_menu_callback
from bot.handlers.helpers import approval_required, label_set, main_menu_text
from bot.i18n import t
from bot.keyboards.checkout import bulk_confirm_kb, bulk_done_kb, bulk_notes_kb, bulk_text_kb, trader_reg_cancel_kb
from bot.keyboards.common import btn, kb, reply_phone_kb
from bot.keyboards.customer import main_menu_kb
from bot.models import User
from bot.notifications import notify_admins_simple, notify_bulk_request
from bot.services import catalog as catalog_service
from bot.services.orders import create_bulk_request, get_bulk_request
from bot.services.settings import get_settings_map
from bot.states import BulkStates, TraderRegStates
from bot.ui import answer, send_inline_with_persistent, send_with_reply_keyboard, show
from bot.utils import clean_text, esc, normalize_phone, parse_int

logger = logging.getLogger(__name__)
router = Router(name="trader")

TYPE_TEXTS = label_set("reply.type_instead")
BACK_TEXTS = label_set("reply.back")

REG_TOTAL = 3
BULK_TOTAL = 3


def _step(lang: str, step: int, total: int = REG_TOTAL) -> str:
    return t(lang, "co.progress", step=step, total=total)


# ---------------------------------------------------------------- registration


async def start_trader_registration(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    await state.set_state(TraderRegStates.shop_name)
    text = t(lang, "reg.shop_title", progress=_step(lang, 1))
    sent = await show(callback, text, trader_reg_cancel_kb(lang))
    await state.update_data(reg_prompt_id=sent.message_id if sent else None)


async def _ask_reg_shop(bot, chat_id: int, lang: str, state: FSMContext, old_prompt_id: int | None) -> None:
    await state.set_state(TraderRegStates.shop_name)
    if old_prompt_id:
        try:
            await bot.delete_message(chat_id, int(old_prompt_id))
        except Exception:  # noqa: BLE001
            pass
    sent = await send_inline_with_persistent(
        bot, chat_id, t(lang, "reg.shop_title", progress=_step(lang, 1)), lang, trader_reg_cancel_kb(lang)
    )
    await state.update_data(reg_prompt_id=sent.message_id)


async def _ask_reg_phone(bot, chat_id: int, lang: str, state: FSMContext, old_prompt_id: int | None) -> None:
    await state.set_state(TraderRegStates.phone)
    prompt = t(lang, "reg.phone_title", progress=_step(lang, 2))
    sent = await send_with_reply_keyboard(bot, chat_id, prompt, reply_phone_kb(lang), old_message_id=old_prompt_id)
    await state.update_data(reg_prompt_id=sent.message_id)


async def _ask_reg_location(bot, chat_id: int, lang: str, state: FSMContext, old_prompt_id: int | None) -> None:
    await state.set_state(TraderRegStates.location)
    if old_prompt_id:
        try:
            await bot.delete_message(chat_id, int(old_prompt_id))
        except Exception:  # noqa: BLE001
            pass
    sent = await send_inline_with_persistent(
        bot, chat_id, t(lang, "reg.location_title", progress=_step(lang, 3)), lang, trader_reg_cancel_kb(lang)
    )
    await state.update_data(reg_prompt_id=sent.message_id)


@router.callback_query(F.data == "reg:cancel")
async def reg_cancel(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    await answer(callback)
    await show_main_menu_callback(callback, session, user, lang, state, notice=t(lang, "reg.cancelled"))


@router.message(TraderRegStates.shop_name, F.text, ~F.text.startswith("/"))
async def reg_shop_input(message: Message, state: FSMContext, lang: str) -> None:
    shop = clean_text(message.text, 120)
    if len(shop) < 2:
        await message.answer(t(lang, "reg.invalid_shop"))
        return
    data = await state.get_data()
    await state.update_data(reg_shop=shop)
    await _ask_reg_phone(message.bot, message.chat.id, lang, state, data.get("reg_prompt_id"))


async def _accept_reg_phone(message: Message, state: FSMContext, lang: str, phone: str) -> None:
    data = await state.get_data()
    await state.update_data(reg_phone=phone)
    await _ask_reg_location(message.bot, message.chat.id, lang, state, data.get("reg_prompt_id"))


@router.message(TraderRegStates.phone, F.contact)
async def reg_phone_contact(message: Message, state: FSMContext, lang: str) -> None:
    contact = message.contact
    if contact is None:
        return
    if contact.user_id is not None and contact.user_id != message.from_user.id:
        await message.answer(t(lang, "co.phone_contact_other"))
        return
    phone = normalize_phone(contact.phone_number)
    if phone is None:
        await message.answer(t(lang, "co.phone_invalid"))
        return
    await _accept_reg_phone(message, state, lang, phone)


@router.message(TraderRegStates.phone, F.text, ~F.text.startswith("/"))
async def reg_phone_text(message: Message, state: FSMContext, lang: str) -> None:
    text = (message.text or "").strip()
    data = await state.get_data()
    if text in TYPE_TEXTS:
        await _ask_reg_phone(message.bot, message.chat.id, lang, state, data.get("reg_prompt_id"))
        return
    if text in BACK_TEXTS:
        await _ask_reg_shop(message.bot, message.chat.id, lang, state, data.get("reg_prompt_id"))
        return
    phone = normalize_phone(text)
    if phone is None:
        await message.answer(t(lang, "co.phone_invalid"))
        return
    await _accept_reg_phone(message, state, lang, phone)


@router.message(TraderRegStates.location, F.text, ~F.text.startswith("/"))
async def reg_location_input(
    message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str, app_settings=None
) -> None:
    text = (message.text or "").strip()
    data = await state.get_data()
    if text in BACK_TEXTS:
        await _ask_reg_phone(message.bot, message.chat.id, lang, state, data.get("reg_prompt_id"))
        return
    location = clean_text(text, 200)
    if len(location) < 2:
        await message.answer(t(lang, "reg.invalid_location"))
        return
    shop = data.get("reg_shop")
    phone = data.get("reg_phone")
    if not shop or not phone:
        await state.clear()
        await message.answer(t(lang, "err.expired"))
        return
    settings_map = await get_settings_map(session)
    approval = approval_required(settings_map)
    old_prompt = data.get("reg_prompt_id")
    user.buyer_type = "trader"
    user.trader_status = "pending" if approval else "approved"
    user.shop_name = shop
    user.phone = phone
    user.trader_location = location
    await state.clear()
    await session.flush()
    await session.commit()

    bot = message.bot
    chat_id = message.chat.id
    if old_prompt:
        try:
            await bot.delete_message(chat_id, int(old_prompt))
        except Exception:  # noqa: BLE001
            pass
    key = "reg.success_pending" if approval else "reg.success_instant"
    text_out = t(lang, key, shop=esc(shop), phone=esc(phone), location=esc(location))
    await send_inline_with_persistent(
        bot, chat_id, text_out, lang,
        kb([[btn(t(lang, "menu.bulk"), "bulk:start"), btn(t(lang, "common.home"), "menu:home")]]),
    )

    if approval:
        fallback_admins = list(getattr(app_settings, "admin_id_list", []) or [])
        default_lang = getattr(app_settings, "default_language", "am")
        try:
            await notify_admins_simple(
                bot, session, "admin.notify.trader_new", settings_map,
                fallback_admin_ids=fallback_admins, default_lang=default_lang,
                markup_builder=lambda admin_lang: kb([[btn(t(admin_lang, "admin.notify.trader_new_btn"), "adm:traders:1")]]),
                name=esc(user.name or "â€”"), shop=esc(shop), phone=esc(phone),
                location=esc(location), tg_id=user.telegram_id,
            )
        except Exception:  # noqa: BLE001 - application is saved even if admins cannot be reached now
            logger.exception("Could not notify admins about trader application")


@router.message(StateFilter(TraderRegStates), ~F.text.startswith("/"))
async def reg_wrong_input(message: Message, lang: str) -> None:
    await message.answer(
        t(lang, "co.use_buttons"),
        reply_markup=kb([[btn(t(lang, "common.cancel"), "reg:cancel")]]),
    )


# ---------------------------------------------------------------- bulk quote request


def _bulk_product_text(lang: str) -> str:
    return t(lang, "bulk.product_title", progress=_step(lang, 1, BULK_TOTAL))


def _bulk_quantity_text(lang: str) -> str:
    return t(lang, "bulk.quantity_title", progress=_step(lang, 2, BULK_TOTAL))


def _bulk_notes_text(lang: str) -> str:
    return t(lang, "bulk.notes_title", progress=_step(lang, 3, BULK_TOTAL))


def _bulk_confirm_text(lang: str, data: dict) -> str:
    return t(
        lang,
        "bulk.confirm",
        product=esc(str(data.get("bulk_product") or "â€”")),
        quantity=data.get("bulk_quantity", "â€”"),
        notes=esc(data.get("bulk_notes") or t(lang, "bulk.no_notes")),
    )


async def _send_bulk_prompt(bot, chat_id: int, lang: str, state: FSMContext, text: str, markup, old_prompt_id) -> None:
    if old_prompt_id:
        try:
            await bot.delete_message(chat_id, int(old_prompt_id))
        except Exception:  # noqa: BLE001
            pass
    sent = await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=markup, disable_web_page_preview=True)
    await state.update_data(bulk_prompt_id=sent.message_id)


@router.callback_query(F.data == "bulk:start")
async def bulk_start(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    if user.buyer_type != "trader":
        await answer(callback, t(lang, "bulk.traders_only"), alert=True)
        return
    await answer(callback)
    await state.clear()
    await state.set_state(BulkStates.product)
    sent = await show(callback, _bulk_product_text(lang), bulk_text_kb(lang, back=False))
    await state.update_data(bulk_prompt_id=sent.message_id if sent else None)


@router.callback_query(F.data == "bulk:cancel")
async def bulk_cancel(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    await answer(callback)
    await show_main_menu_callback(callback, session, user, lang, state, notice=t(lang, "bulk.cancelled"))


@router.callback_query(F.data == "bulk:prev")
async def bulk_prev(callback: CallbackQuery, state: FSMContext, lang: str, session: AsyncSession, user: User) -> None:
    current = await state.get_state()
    data = await state.get_data()
    if current == BulkStates.quantity.state:
        await state.set_state(BulkStates.product)
        await state.update_data(bulk_product=None, bulk_prompt_id=callback.message.message_id)
        await answer(callback)
        await show(callback, _bulk_product_text(lang), bulk_text_kb(lang, back=False))
    elif current == BulkStates.notes.state:
        await state.set_state(BulkStates.quantity)
        await state.update_data(bulk_quantity=None, bulk_prompt_id=callback.message.message_id)
        await answer(callback)
        await show(callback, _bulk_quantity_text(lang), bulk_text_kb(lang, back=True))
    elif current == BulkStates.confirm.state:
        await state.set_state(BulkStates.notes)
        await state.update_data(bulk_prompt_id=callback.message.message_id)
        await answer(callback)
        await show(callback, _bulk_notes_text(lang), bulk_notes_kb(lang))
    elif current == BulkStates.product.state:
        await answer(callback)
        await show_main_menu_callback(callback, session, user, lang, state, notice=t(lang, "bulk.cancelled"))
    else:
        await state.clear()
        await answer(callback, t(lang, "err.expired"), alert=True)
        await show_main_menu_callback(callback, session, user, lang, None)


@router.callback_query(F.data == "bulk:skip_notes")
async def bulk_skip_notes(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    current = await state.get_state()
    data = await state.get_data()
    if current != BulkStates.notes.state or not data.get("bulk_product") or not data.get("bulk_quantity"):
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    await state.update_data(bulk_notes="", bulk_prompt_id=callback.message.message_id)
    await state.set_state(BulkStates.confirm)
    await answer(callback)
    await show(callback, _bulk_confirm_text(lang, {**data, "bulk_notes": ""}), bulk_confirm_kb(lang))


@router.callback_query(F.data == "bulk:send")
async def bulk_send(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str, app_settings=None
) -> None:
    data = await state.get_data()
    product = data.get("bulk_product")
    quantity = data.get("bulk_quantity")
    if not product or not quantity:
        await state.clear()
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    await answer(callback)
    try:
        await callback.bot.send_chat_action(callback.message.chat.id, "typing")
    except Exception:  # noqa: BLE001
        pass
    request = await create_bulk_request(session, user, str(product), int(quantity), data.get("bulk_notes") or None)
    request = await get_bulk_request(session, request.id)
    await state.clear()
    await session.commit()
    await show(callback, t(lang, "bulk.sent"), bulk_done_kb(lang))
    settings_map = await get_settings_map(session)
    fallback_admins = list(getattr(app_settings, "admin_id_list", []) or [])
    default_lang = getattr(app_settings, "default_language", "am")
    tz_name = getattr(app_settings, "timezone", "Africa/Addis_Ababa")
    if request is not None:
        try:
            await notify_bulk_request(
                callback.bot, session, request, settings_map,
                fallback_admin_ids=fallback_admins, default_lang=default_lang, tz_name=tz_name,
            )
        except Exception:  # noqa: BLE001
            logger.exception("Could not notify admins about bulk request %s", request.id)


@router.message(BulkStates.product, F.text, ~F.text.startswith("/"))
async def bulk_product_input(message: Message, state: FSMContext, lang: str) -> None:
    product = clean_text(message.text, 120)
    if len(product) < 2:
        await message.answer(t(lang, "bulk.invalid_product"))
        return
    data = await state.get_data()
    await state.update_data(bulk_product=product, bulk_quantity=None, bulk_notes=None)
    await state.set_state(BulkStates.quantity)
    await _send_bulk_prompt(
        message.bot, message.chat.id, lang, state, _bulk_quantity_text(lang), bulk_text_kb(lang, back=True), data.get("bulk_prompt_id")
    )


@router.message(BulkStates.quantity, F.text, ~F.text.startswith("/"))
async def bulk_quantity_input(message: Message, state: FSMContext, lang: str) -> None:
    quantity = parse_int(message.text, minimum=1, maximum=100_000)
    if quantity is None:
        await message.answer(t(lang, "bulk.invalid_quantity"))
        return
    data = await state.get_data()
    await state.update_data(bulk_quantity=quantity, bulk_notes=None)
    await state.set_state(BulkStates.notes)
    await _send_bulk_prompt(
        message.bot, message.chat.id, lang, state, _bulk_notes_text(lang), bulk_notes_kb(lang), data.get("bulk_prompt_id")
    )


@router.message(BulkStates.notes, F.text, ~F.text.startswith("/"))
async def bulk_notes_input(message: Message, state: FSMContext, lang: str) -> None:
    notes = clean_text(message.text, 400)
    if len(notes) > 300:
        await message.answer(t(lang, "bulk.invalid_notes"))
        return
    data = await state.get_data()
    if not data.get("bulk_product") or not data.get("bulk_quantity"):
        await state.clear()
        await message.answer(t(lang, "err.expired"))
        return
    await state.update_data(bulk_notes=notes)
    await state.set_state(BulkStates.confirm)
    await _send_bulk_prompt(
        message.bot, message.chat.id, lang, state, _bulk_confirm_text(lang, {**data, "bulk_notes": notes}), bulk_confirm_kb(lang), data.get("bulk_prompt_id")
    )


@router.message(StateFilter(BulkStates), ~F.text.startswith("/"))
async def bulk_wrong_input(message: Message, lang: str) -> None:
    await message.answer(
        t(lang, "co.use_buttons"),
        reply_markup=kb([[btn(t(lang, "common.back"), "bulk:prev"), btn(t(lang, "common.cancel"), "bulk:cancel")]]),
    )



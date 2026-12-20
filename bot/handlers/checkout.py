"""Checkout FSM: phone, name, delivery, payment, summary and order creation."""

from __future__ import annotations

import logging
from decimal import Decimal

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.constants import ADDIS_SUBCITIES, OTHER_REGION
from bot.handlers.helpers import label_set
from bot.i18n import t
from bot.keyboards.checkout import (
    city_kb,
    delivery_method_kb,
    edit_kb,
    name_kb,
    order_complete_kb,
    payment_instructions_kb,
    payment_kb,
    proof_kb,
    summary_kb,
    use_saved_kb,
)
from bot.keyboards.common import btn, kb, reply_location_kb, reply_phone_kb
from bot.keyboards.customer import cart_kb, cart_problem_kb
from bot.models import User
from bot.notifications import notify_admins_order
from bot.services import cart as cart_service
from bot.services.orders import CheckoutData, OrderError, create_order, delivery_fee_for
from bot.services.settings import enabled_payment_methods, get_settings_map
from bot.states import CheckoutStates
from bot.texts import (
    buyer_type_label,
    cart_notices_text,
    cart_problems_text,
    cart_text,
    order_body_text,
    payment_label,
    product_name,
    variant_display,
)
from bot.ui import answer, send_inline_with_persistent, send_with_reply_keyboard, show
from bot.utils import clean_text, esc, money, normalize_phone, utcnow_naive

logger = logging.getLogger(__name__)
router = Router(name="checkout")

TYPE_TEXTS = label_set("reply.type_instead")
BACK_TEXTS = label_set("reply.back")


def _progress(lang: str, step: int) -> str:
    return t(lang, "co.progress", step=step, total=4)


def _empty_cart_screen(lang: str) -> tuple[str, object]:
    return (
        t(lang, "cart.empty_title") + "\n\n" + t(lang, "cart.empty_hint"),
        kb([[btn(t(lang, "cart.btn.keep"), "ct:home"), btn(t(lang, "common.home"), "menu:home")]]),
    )


def _expired_screen(lang: str) -> tuple[str, object]:
    return t(lang, "err.expired"), kb([[btn(t(lang, "common.home"), "menu:home")]])


def _complete(data: dict) -> bool:
    required = ("co_phone", "co_name", "co_delivery_type", "co_payment")
    if any(not data.get(key) for key in required):
        return False
    if data.get("co_delivery_type") == "delivery" and (not data.get("co_city") or not data.get("co_address")):
        return False
    if data.get("co_payment") != "cod" and not data.get("co_proof"):
        return False
    return True


async def _summary_text(session: AsyncSession, user: User, lang: str, data: dict) -> str | None:
    """Summary built from live cart prices and FSM data (no order exists yet)."""
    view = await cart_service.get_cart_view(
        session, user, bool((await get_settings_map(session)).get("trader_approval_required", True))
    )
    if view.is_empty or not _complete(data):
        return None
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    wholesale = cart_service.is_wholesale(user, approval)
    fee = delivery_fee_for(settings_map, data["co_delivery_type"], data.get("co_city"))
    total = (view.subtotal + fee).quantize(Decimal("0.01"))
    lines: list[str] = [t(lang, "co.summary_title"), ""]
    lines.append(t(lang, "summary.buyer_type", buyer_type=purchase_type(lang, wholesale)))
    lines.append(t(lang, "summary.items"))
    for line in view.lines:
        lines.append(
            t(
                lang,
                "summary.item",
                name=esc(product_name(line.product, lang)),
                variant=esc(variant_display(line.variant, lang)),
                qty=line.quantity,
                line_total=money(line.line_total),
            )
        )
    lines.append("")
    lines.append(t(lang, "summary.subtotal", subtotal=money(view.subtotal)))
    if data["co_delivery_type"] == "pickup":
        lines.append(t(lang, "summary.pickup_fee", fee=money(Decimal("0.00"))))
    else:
        lines.append(t(lang, "summary.delivery_fee", fee=money(fee)))
    lines.append(t(lang, "summary.total", total=money(total)))
    lines.append("")
    lines.append(t(lang, "summary.contact", name=esc(data["co_name"]), phone=esc(data["co_phone"])))
    if data["co_delivery_type"] == "pickup":
        lines.append(t(lang, "summary.pickup"))
    else:
        city = t(lang, "checkout.other_region") if data.get("co_city") == OTHER_REGION else data.get("co_city", "â€”")
        lines.append(t(lang, "summary.delivery", city=esc(city), address=esc(data.get("co_address") or "â€”")))
    lines.append(t(lang, "summary.payment", method=esc(payment_label(data["co_payment"], lang))))
    return "\n".join(lines)


def purchase_type(lang: str, wholesale: bool) -> str:
    return t(lang, "summary.trader" if wholesale else "summary.individual")


# ---------------------------------------------------------------- checkout entry


async def begin_checkout(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext
) -> None:
    """Entry point used by Cart -> Checkout and Buy Now. The callback must already be answered."""
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    view, notices = await cart_service.validate_and_fix_cart(session, user, approval)
    if notices:
        await state.clear()
        text = t(lang, "cart.changed_title") + "\n\n" + cart_notices_text(notices, lang)
        if view.is_empty:
            empty_text, empty_kb = _empty_cart_screen(lang)
            await show(callback, text + "\n\n" + empty_text, empty_kb)
        else:
            await show(callback, text + "\n\n" + cart_text(view, lang), cart_kb(lang, view))
        return
    if view.is_empty:
        await state.clear()
        empty_text, empty_kb = _empty_cart_screen(lang)
        await show(callback, empty_text, empty_kb)
        return
    if view.blocking_issues:
        await state.clear()
        text = (
            t(lang, "cart.problem_title")
            + "\n"
            + cart_problems_text(
                [
                    {
                        "name_am": line.product.name_am,
                        "name_en": line.product.name_en,
                        "min_qty": line.min_qty,
                        "quantity": line.quantity,
                    }
                    for line in view.blocking_issues
                ],
                lang,
            )
            + "\n\n"
            + t(lang, "cart.problem.checkout_blocked")
        )
        await show(callback, text, cart_problem_kb(lang))
        return

    await state.clear()
    has_saved = bool(user.phone and user.name and user.saved_city and user.saved_address)
    if has_saved:
        await state.set_state(CheckoutStates.saved)
        await state.update_data(
            co_phone=user.phone,
            co_name=user.name,
            co_delivery_type="delivery",
            co_city=user.saved_city,
            co_address=user.saved_address,
            co_payment=None,
            co_proof=None,
            co_edit=None,
            co_prompt_id=callback.message.message_id,
        )
        saved_addr = f"{user.saved_city} â€” {user.saved_address}"
        text = t(lang, "co.use_saved_title") + "\n\n" + t(
            lang, "co.saved_summary", name=esc(user.name or ""), phone=esc(user.phone or ""), address=esc(saved_addr)
        )
        await show(callback, text, use_saved_kb(lang))
        return
    await _ask_phone(callback.bot, callback.message.chat.id, lang, state, old_message_id=callback.message.message_id)


async def _ask_phone(
    bot, chat_id: int, lang: str, state: FSMContext, *, old_message_id: int | None, preserve: bool = False
) -> None:
    await state.set_state(CheckoutStates.phone)
    if not preserve:
        await state.update_data(
            co_phone=None, co_name=None, co_delivery_type=None, co_city=None, co_address=None,
            co_payment=None, co_proof=None, co_edit=None,
        )
    text = t(lang, "co.phone_title", progress=_progress(lang, 1))
    sent = await send_with_reply_keyboard(bot, chat_id, text, reply_phone_kb(lang), old_message_id=old_message_id)
    await state.update_data(co_prompt_id=sent.message_id)


async def _ask_name(
    bot, chat_id: int, lang: str, state: FSMContext, *, tg_name: str, old_message_id: int | None, edit_mode: str | None = None
) -> None:
    await state.set_state(CheckoutStates.name)
    await state.update_data(co_tg_name=clean_text(tg_name, 60), co_edit=edit_mode)
    if old_message_id:
        try:
            await bot.delete_message(chat_id, old_message_id)
        except Exception:  # noqa: BLE001
            pass
    text = t(lang, "co.name_title", progress=_progress(lang, 2))
    sent = await send_inline_with_persistent(bot, chat_id, text, lang, name_kb(lang, clean_text(tg_name, 24)))
    await state.update_data(co_prompt_id=sent.message_id)


async def _send_delivery(
    bot, chat_id: int, lang: str, state: FSMContext, *, old_message_id: int | None, summary_on_edit: bool = False,
    session: AsyncSession | None = None, user: User | None = None,
) -> None:
    await state.set_state(CheckoutStates.delivery)
    if old_message_id:
        try:
            await bot.delete_message(chat_id, old_message_id)
        except Exception:  # noqa: BLE001
            pass
    text = t(lang, "co.delivery_title", progress=_progress(lang, 3))
    sent = await send_inline_with_persistent(bot, chat_id, text, lang, delivery_method_kb(lang))
    await state.update_data(co_prompt_id=sent.message_id)


async def _send_summary_message(bot, chat_id: int, lang: str, state: FSMContext, text: str, *, old_message_id: int | None = None) -> None:
    await state.set_state(CheckoutStates.confirm)
    if old_message_id:
        try:
            await bot.delete_message(chat_id, old_message_id)
        except Exception:  # noqa: BLE001
            pass
    sent = await send_inline_with_persistent(bot, chat_id, text, lang, summary_kb(lang))
    await state.update_data(co_prompt_id=sent.message_id)


async def _send_payment(bot, chat_id: int, lang: str, state: FSMContext, session: AsyncSession, *, old_message_id: int | None = None) -> None:
    settings_map = await get_settings_map(session)
    enabled = enabled_payment_methods(settings_map)
    await state.set_state(CheckoutStates.payment)
    await state.update_data(co_payment=None, co_proof=None, co_edit=None)
    if old_message_id:
        try:
            await bot.delete_message(chat_id, old_message_id)
        except Exception:  # noqa: BLE001
            pass
    text = t(lang, "co.payment_title", progress=_progress(lang, 4))
    sent = await send_inline_with_persistent(bot, chat_id, text, lang, payment_kb(lang, enabled))
    await state.update_data(co_prompt_id=sent.message_id)


# ---------------------------------------------------------------- phone step


async def _accept_phone(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str, phone: str) -> None:
    data = await state.get_data()
    was_edit = data.get("co_edit") == "phone"
    await state.update_data(co_phone=phone, co_edit=None)
    old_prompt = data.get("co_prompt_id")
    if was_edit and data.get("co_name") and data.get("co_delivery_type") and data.get("co_payment"):
        text = await _summary_text(session, user, lang, {**data, "co_phone": phone})
        if text:
            await _send_summary_message(message.bot, message.chat.id, lang, state, text, old_message_id=old_prompt)
            return
    tg_name = message.from_user.full_name or user.name or ""
    await _ask_name(message.bot, message.chat.id, lang, state, tg_name=tg_name, old_message_id=old_prompt)


@router.message(CheckoutStates.phone, F.contact)
async def checkout_contact(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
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
    await _accept_phone(message, state, session, user, lang, phone)


@router.message(CheckoutStates.phone, F.text, ~F.text.startswith("/"))
async def checkout_phone_text(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    text = (message.text or "").strip()
    if text in TYPE_TEXTS:
        data = await state.get_data()
        prompt = t(lang, "co.phone_title", progress=_progress(lang, 1))
        sent = await send_with_reply_keyboard(message.bot, message.chat.id, prompt, reply_phone_kb(lang), old_message_id=data.get("co_prompt_id"))
        await state.update_data(co_prompt_id=sent.message_id)
        return
    if text in BACK_TEXTS:
        data = await state.get_data()
        prompt_id = data.get("co_prompt_id")
        await state.clear()
        from bot.handlers.cart import build_cart_screen

        cart_text_now, cart_markup = await build_cart_screen(session, user, lang)
        if prompt_id:
            try:
                await message.bot.delete_message(message.chat.id, int(prompt_id))
            except Exception:  # noqa: BLE001
                pass
        await send_inline_with_persistent(message.bot, message.chat.id, cart_text_now, lang, cart_markup)
        return
    phone = normalize_phone(text)
    if phone is None:
        await message.answer(t(lang, "co.phone_invalid"))
        return
    await _accept_phone(message, state, session, user, lang, phone)


# ---------------------------------------------------------------- name step


async def _accept_name(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str, name: str) -> None:
    data = await state.get_data()
    old_prompt = data.get("co_prompt_id")
    await state.update_data(co_name=name, co_edit=None)
    if data.get("co_edit") == "name" and data.get("co_phone") and data.get("co_delivery_type") and data.get("co_payment"):
        text = await _summary_text(session, user, lang, {**data, "co_name": name})
        if text:
            await _send_summary_message(message.bot, message.chat.id, lang, state, text, old_message_id=old_prompt)
            return
    await _send_delivery(message.bot, message.chat.id, lang, state, old_message_id=old_prompt)


@router.message(CheckoutStates.name, F.text, ~F.text.startswith("/"))
async def checkout_name_text(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    name = clean_text(message.text, 120)
    if len(name) < 2:
        await message.answer(t(lang, "co.name_invalid"))
        return
    await _accept_name(message, state, session, user, lang, name)


# ---------------------------------------------------------------- address step


async def _accept_address(bot, message: Message, state: FSMContext, lang: str, session: AsyncSession, address: str) -> None:
    data = await state.get_data()
    if not data.get("co_city"):
        await message.answer(t(lang, "err.expired"))
        return
    old_prompt = data.get("co_prompt_id")
    await state.update_data(co_address=address)
    await _send_payment(bot, message.chat.id, lang, state, session, old_message_id=old_prompt)


def _address_text(lang: str, city: str) -> str:
    hint_key = "co.address_other_hint" if city == OTHER_REGION else "co.address_hint"
    return t(lang, "co.address_title", progress=_progress(lang, 3), extra=t(lang, hint_key))


@router.message(CheckoutStates.address, F.location)
async def checkout_location(message: Message, state: FSMContext, session: AsyncSession, lang: str) -> None:
    location = message.location
    if location is None:
        return
    address = f"https://maps.google.com/?q={location.latitude},{location.longitude}"
    await _accept_address(message.bot, message, state, lang, session, address)


@router.message(CheckoutStates.address, F.text, ~F.text.startswith("/"))
async def checkout_address_text(message: Message, state: FSMContext, session: AsyncSession, lang: str) -> None:
    text = (message.text or "").strip()
    data = await state.get_data()
    if text in TYPE_TEXTS:
        await message.answer(t(lang, "co.address_type_now"))
        return
    if text in BACK_TEXTS:
        old_prompt = data.get("co_prompt_id")
        await state.update_data(co_delivery_type=None, co_city=None, co_address=None, co_edit=None)
        await state.set_state(CheckoutStates.delivery)
        if old_prompt:
            try:
                await message.bot.delete_message(message.chat.id, int(old_prompt))
            except Exception:  # noqa: BLE001
                pass
        sent = await send_inline_with_persistent(
            message.bot, message.chat.id, t(lang, "co.delivery_title", progress=_progress(lang, 3)), lang, delivery_method_kb(lang)
        )
        await state.update_data(co_prompt_id=sent.message_id)
        return
    address = clean_text(text, 500)
    if len(address) < 3:
        await message.answer(t(lang, "co.address_invalid"))
        return
    await _accept_address(message.bot, message, state, lang, session, address)


# ---------------------------------------------------------------- proof step


async def _accept_proof(message: Message, state: FSMContext, lang: str, session: AsyncSession, user: User, file_id: str) -> None:
    data = await state.get_data()
    old_prompt = data.get("co_prompt_id")
    await state.update_data(co_proof=file_id)
    text = await _summary_text(session, user, lang, {**data, "co_proof": file_id})
    if not text:
        await state.clear()
        expired_text, expired_kb = _expired_screen(lang)
        await message.answer(expired_text, reply_markup=expired_kb)
        return
    await _send_summary_message(message.bot, message.chat.id, lang, state, text, old_message_id=old_prompt)


@router.message(CheckoutStates.payment_proof, F.photo)
async def checkout_proof_photo(message: Message, state: FSMContext, lang: str, session: AsyncSession, user: User) -> None:
    await _accept_proof(message, state, lang, session, user, message.photo[-1].file_id)


@router.message(CheckoutStates.payment_proof, F.document)
async def checkout_proof_document(message: Message, state: FSMContext, lang: str, session: AsyncSession, user: User) -> None:
    await _accept_proof(message, state, lang, session, user, message.document.file_id)


@router.message(CheckoutStates.payment_proof, ~F.text.startswith("/"))
async def checkout_proof_wrong(message: Message, state: FSMContext, lang: str) -> None:
    await message.answer(t(lang, "co.proof_invalid"))


@router.message(StateFilter(CheckoutStates), ~F.text.startswith("/"))
async def checkout_wrong_input(message: Message, state: FSMContext, lang: str) -> None:
    await message.answer(
        t(lang, "co.use_buttons"),
        reply_markup=kb([[btn(t(lang, "common.cancel"), "co:cancel")]]),
    )


# ---------------------------------------------------------------- callbacks


@router.callback_query(F.data == "co:cancel")
async def co_cancel(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    await answer(callback, t(lang, "co.cancelled"))
    await show(
        callback,
        t(lang, "co.cancelled"),
        kb([[btn(t(lang, "cart.btn.view"), "cart:view"), btn(t(lang, "common.home"), "menu:home")]]),
    )


@router.callback_query(F.data == "co:use_saved")
async def co_use_saved(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    data = await state.get_data()
    if not (data.get("co_phone") and data.get("co_name") and data.get("co_city") and data.get("co_address")):
        await state.clear()
        await answer(callback, t(lang, "err.expired"), alert=True)
        await show(callback, *_expired_screen(lang))
        return
    settings_map = await get_settings_map(session)
    await state.set_state(CheckoutStates.payment)
    await state.update_data(co_delivery_type="delivery", co_payment=None, co_proof=None, co_edit=None, co_prompt_id=callback.message.message_id)
    await answer(callback)
    await show(
        callback,
        t(lang, "co.payment_title", progress=_progress(lang, 4)),
        payment_kb(lang, enabled_payment_methods(settings_map)),
    )


@router.callback_query(F.data == "co:new_details")
async def co_new_details(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await answer(callback)
    await _ask_phone(callback.bot, callback.message.chat.id, lang, state, old_message_id=callback.message.message_id)


@router.callback_query(F.data == "co:use_name")
async def co_use_name(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    data = await state.get_data()
    name = clean_text(data.get("co_tg_name") or user.name or "", 120)
    if len(name) < 2:
        await answer(callback, t(lang, "co.name_invalid"), alert=True)
        return
    await state.update_data(co_name=name, co_edit=None, co_prompt_id=callback.message.message_id)
    if data.get("co_edit") == "name" and data.get("co_phone") and data.get("co_delivery_type") and data.get("co_payment"):
        text = await _summary_text(session, user, lang, {**data, "co_name": name})
        await answer(callback)
        if text:
            await state.set_state(CheckoutStates.confirm)
            await show(callback, text, summary_kb(lang))
        else:
            await show(callback, *_expired_screen(lang))
        return
    await state.set_state(CheckoutStates.delivery)
    await answer(callback)
    await show(callback, t(lang, "co.delivery_title", progress=_progress(lang, 3)), delivery_method_kb(lang))


@router.callback_query(F.data == "co:delivery")
async def co_delivery(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    data = await state.get_data()
    if not data.get("co_name") or not data.get("co_phone"):
        await answer(callback, t(lang, "err.expired"), alert=True)
        await state.clear()
        await show(callback, *_expired_screen(lang))
        return
    await state.set_state(CheckoutStates.city)
    await state.update_data(co_delivery_type="delivery", co_city=None, co_address=None, co_edit=None, co_prompt_id=callback.message.message_id)
    await answer(callback)
    await show(callback, t(lang, "co.city_title", progress=_progress(lang, 3)), city_kb(lang))


@router.callback_query(F.data == "co:pickup")
async def co_pickup(callback: CallbackQuery, state: FSMContext, session: AsyncSession, lang: str) -> None:
    data = await state.get_data()
    if not data.get("co_name") or not data.get("co_phone"):
        await answer(callback, t(lang, "err.expired"), alert=True)
        await state.clear()
        await show(callback, *_expired_screen(lang))
        return
    settings_map = await get_settings_map(session)
    await state.set_state(CheckoutStates.payment)
    await state.update_data(
        co_delivery_type="pickup", co_city=None, co_address=None, co_payment=None, co_proof=None, co_edit=None,
        co_prompt_id=callback.message.message_id,
    )
    await answer(callback)
    await show(
        callback,
        t(lang, "co.payment_title", progress=_progress(lang, 4)),
        payment_kb(lang, enabled_payment_methods(settings_map)),
    )


@router.callback_query(F.data.startswith("co:city:"))
async def co_city(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    city = callback.data[len("co:city:"):]
    if city not in ADDIS_SUBCITIES and city != OTHER_REGION:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    data = await state.get_data()
    if not data.get("co_phone") or not data.get("co_name"):
        await answer(callback, t(lang, "err.expired"), alert=True)
        await state.clear()
        await show(callback, *_expired_screen(lang))
        return
    await state.set_state(CheckoutStates.address)
    await state.update_data(co_city=city, co_delivery_type="delivery", co_address=None, co_prompt_id=callback.message.message_id)
    await answer(callback)
    sent = await send_with_reply_keyboard(
        callback.bot, callback.message.chat.id, _address_text(lang, city), reply_location_kb(lang),
        old_message_id=callback.message.message_id,
    )
    await state.update_data(co_prompt_id=sent.message_id)


@router.callback_query(F.data == "co:paymenu")
async def co_paymenu(callback: CallbackQuery, state: FSMContext, session: AsyncSession, lang: str) -> None:
    data = await state.get_data()
    if not data.get("co_name") or not data.get("co_phone") or not data.get("co_delivery_type"):
        await answer(callback, t(lang, "err.expired"), alert=True)
        await state.clear()
        await show(callback, *_expired_screen(lang))
        return
    settings_map = await get_settings_map(session)
    await state.set_state(CheckoutStates.payment)
    await state.update_data(co_payment=None, co_proof=None, co_edit=None, co_prompt_id=callback.message.message_id)
    await answer(callback)
    await show(
        callback,
        t(lang, "co.payment_title", progress=_progress(lang, 4)),
        payment_kb(lang, enabled_payment_methods(settings_map)),
    )


@router.callback_query(F.data.startswith("co:pay:"))
async def co_pay(callback: CallbackQuery, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    method = callback.data[len("co:pay:"):]
    settings_map = await get_settings_map(session)
    enabled = enabled_payment_methods(settings_map)
    if method not in enabled:
        await answer(callback, t(lang, "co.pay_unavailable"), alert=True)
        return
    data = await state.get_data()
    if not data.get("co_name") or not data.get("co_phone") or not data.get("co_delivery_type"):
        await answer(callback, t(lang, "err.expired"), alert=True)
        await state.clear()
        await show(callback, *_expired_screen(lang))
        return
    if data.get("co_delivery_type") == "delivery" and (not data.get("co_city") or not data.get("co_address")):
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    await state.update_data(co_payment=method, co_proof=None, co_edit=None, co_prompt_id=callback.message.message_id)
    if method == "cod":
        await answer(callback)
        text = await _summary_text(session, user, lang, {**data, "co_payment": method, "co_proof": None})
        if not text:
            await state.clear()
            await show(callback, *_expired_screen(lang))
            return
        await state.set_state(CheckoutStates.confirm)
        await show(callback, text, summary_kb(lang))
        return

    view = await cart_service.get_cart_view(session, user, bool(settings_map.get("trader_approval_required", True)))
    if view.is_empty:
        await state.clear()
        await answer(callback, t(lang, "err.expired"), alert=True)
        await show(callback, *_expired_screen(lang))
        return
    fee = delivery_fee_for(settings_map, data["co_delivery_type"], data.get("co_city"))
    total = (view.subtotal + fee).quantize(Decimal("0.01"))
    if method == "telebirr":
        detail = str(settings_map.get("telebirr_number") or "").strip()
        text = t(lang, "co.pay_instructions.telebirr", total=money(total), number=esc(detail))
    elif method == "cbe_birr":
        detail = str(settings_map.get("cbe_birr_number") or "").strip()
        text = t(lang, "co.pay_instructions.cbe_birr", total=money(total), number=esc(detail))
    else:
        detail = str(settings_map.get("bank_details") or "").strip()
        text = t(lang, "co.pay_instructions.bank_transfer", total=money(total), details=esc(detail))
    await state.set_state(CheckoutStates.payment)
    await answer(callback)
    if not detail:
        await show(
            callback,
            t(lang, "co.pay_no_details"),
            kb([[btn(t(lang, "co.btn.choose_other_pay"), "co:paymenu"), btn(t(lang, "common.cancel"), "co:cancel")]]),
        )
        await state.update_data(co_payment=None)
        return
    await show(callback, text, payment_instructions_kb(lang))


@router.callback_query(F.data == "co:paid")
async def co_paid(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    data = await state.get_data()
    if not data.get("co_payment") or data.get("co_payment") == "cod":
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    await state.set_state(CheckoutStates.payment_proof)
    await state.update_data(co_prompt_id=callback.message.message_id, co_proof=None)
    await answer(callback)
    await show(
        callback,
        t(lang, "co.proof_title", progress=_progress(lang, 4)),
        proof_kb(lang),
    )


@router.callback_query(F.data == "co:edit")
async def co_edit(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await answer(callback)
    await state.update_data(co_prompt_id=callback.message.message_id)
    await show(callback, t(lang, "co.edit_title"), edit_kb(lang))


async def _show_summary_callback(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    data = await state.get_data()
    if not _complete(data):
        await state.clear()
        await show(callback, *_expired_screen(lang))
        return
    text = await _summary_text(session, user, lang, data)
    if not text:
        await state.clear()
        await show(callback, *_expired_screen(lang))
        return
    await state.set_state(CheckoutStates.confirm)
    await state.update_data(co_prompt_id=callback.message.message_id)
    await show(callback, text, summary_kb(lang))


@router.callback_query(F.data == "co:summary")
async def co_summary(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    await answer(callback)
    await _show_summary_callback(callback, session, user, lang, state)


@router.callback_query(F.data == "co:edit_phone")
async def co_edit_phone(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await answer(callback)
    await state.update_data(co_edit="phone")
    await _ask_phone(
        callback.bot, callback.message.chat.id, lang, state,
        old_message_id=callback.message.message_id, preserve=True,
    )


@router.callback_query(F.data == "co:edit_name")
async def co_edit_name(callback: CallbackQuery, state: FSMContext, user: User, lang: str) -> None:
    await answer(callback)
    data = await state.get_data()
    await state.set_state(CheckoutStates.name)
    await state.update_data(co_edit="name", co_tg_name=clean_text(data.get("co_tg_name") or user.name or "", 60), co_prompt_id=callback.message.message_id)
    await show(callback, t(lang, "co.name_title", progress=_progress(lang, 2)), name_kb(lang, clean_text(data.get("co_tg_name") or user.name or "", 24)))


@router.callback_query(F.data == "co:edit_delivery")
async def co_edit_delivery(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    data = await state.get_data()
    if not data.get("co_phone") or not data.get("co_name"):
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    await state.set_state(CheckoutStates.delivery)
    await state.update_data(co_delivery_type=None, co_city=None, co_address=None, co_payment=None, co_proof=None, co_edit=None, co_prompt_id=callback.message.message_id)
    await answer(callback)
    await show(callback, t(lang, "co.delivery_title", progress=_progress(lang, 3)), delivery_method_kb(lang))


@router.callback_query(F.data == "co:edit_payment")
async def co_edit_payment(callback: CallbackQuery, state: FSMContext, session: AsyncSession, lang: str) -> None:
    data = await state.get_data()
    if not data.get("co_delivery_type") or (data["co_delivery_type"] == "delivery" and not data.get("co_city")):
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    settings_map = await get_settings_map(session)
    await state.set_state(CheckoutStates.payment)
    await state.update_data(co_payment=None, co_proof=None, co_edit=None, co_prompt_id=callback.message.message_id)
    await answer(callback)
    await show(callback, t(lang, "co.payment_title", progress=_progress(lang, 4)), payment_kb(lang, enabled_payment_methods(settings_map)))


@router.callback_query(F.data == "co:confirm")
async def co_confirm(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    lang: str,
    app_settings=None,
) -> None:
    data = await state.get_data()
    if not _complete(data):
        await state.clear()
        await answer(callback, t(lang, "err.expired"), alert=True)
        await show(callback, *_expired_screen(lang))
        return
    await answer(callback)
    bot = callback.bot
    chat_id = callback.message.chat.id
    try:
        await bot.send_chat_action(chat_id, "typing")
    except Exception:  # noqa: BLE001
        pass
    settings_map = await get_settings_map(session)
    checkout = CheckoutData(
        name=data["co_name"],
        phone=data["co_phone"],
        delivery_type=data["co_delivery_type"],
        city=data.get("co_city"),
        address=data.get("co_address"),
        payment_method=data["co_payment"],
        payment_proof=data.get("co_proof"),
    )
    try:
        order = await create_order(session, user, checkout, settings_map)
    except OrderError as exc:
        await state.clear()
        if exc.code == "cart_changed":
            notices = list(exc.context.get("notices") or [])
            view = await cart_service.get_cart_view(
                session, user, bool(settings_map.get("trader_approval_required", True))
            )
            text = t(lang, "cart.changed_title") + "\n\n" + cart_notices_text(notices, lang)
            if view.is_empty:
                empty_text, empty_kb = _empty_cart_screen(lang)
                await show(callback, text + "\n\n" + empty_text, empty_kb)
            else:
                await show(callback, text + "\n\n" + cart_text(view, lang), cart_kb(lang, view))
            return
        if exc.code == "cart_problems":
            problems = list(exc.context.get("problems") or [])
            text = t(lang, "cart.problem_title") + "\n" + cart_problems_text(problems, lang) + "\n\n" + t(lang, "cart.problem.checkout_blocked")
            await show(callback, text, cart_problem_kb(lang))
            return
        if exc.code == "empty_cart":
            empty_text, empty_kb = _empty_cart_screen(lang)
            await show(callback, empty_text, empty_kb)
            return
        logger.warning("Checkout failed with %s for user %s", exc.code, user.telegram_id)
        fallback = {**data}
        text = await _summary_text(session, user, lang, fallback)
        if text:
            await state.set_state(CheckoutStates.confirm)
            await state.update_data(co_prompt_id=callback.message.message_id)
            await show(callback, t(lang, "co.error_fix_details") + "\n\n" + text, summary_kb(lang))
        else:
            await show(callback, *_expired_screen(lang))
        return

    await state.clear()
    await session.commit()
    text = t(lang, "order.received", order_no=esc(order.order_no)) + "\n\n" + order_body_text(order, lang)
    await show(callback, text, order_complete_kb(lang, order.id))
    fallback_admins = list(getattr(app_settings, "admin_id_list", []) or [])
    default_lang = getattr(app_settings, "default_language", "am")
    tz_name = getattr(app_settings, "timezone", "Africa/Addis_Ababa")
    try:
        sent = await notify_admins_order(
            bot, session, order, settings_map,
            fallback_admin_ids=fallback_admins, default_lang=default_lang, tz_name=tz_name,
        )
        if sent == 0:
            logger.warning("Order %s created but no admin notification was delivered", order.order_no)
    except Exception:  # noqa: BLE001 - notification failure must not fail the customer's order
        logger.exception("Admin notification failed for order %s", order.order_no)



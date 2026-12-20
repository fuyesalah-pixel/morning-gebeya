"""Admin order queue, status transitions, internal notes and alert quick actions."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.constants import ORDER_STATUSES
from bot.handlers.admin.common import IsAdmin
from bot.i18n import t
from bot.keyboards.admin import (
    admin_alert_kb,
    admin_order_detail_kb,
    admin_order_prompt_kb,
    admin_orders_kb,
)
from bot.keyboards.common import btn, kb
from bot.notifications import notify_customer_order_status
from bot.services.orders import (
    OrderError,
    change_order_status,
    get_order,
    list_orders_admin,
)
from bot.states import OrderAdminStates
from bot.texts import admin_order_alert_text, admin_order_detail_text, status_label
from bot.ui import answer, edit_markup, show
from bot.utils import clean_text, esc

logger = logging.getLogger(__name__)
router = Router(name="admin_orders")

ORDER_DETAIL_RE = re.compile(r"^adm:order:(\d+)$")


def _detail_payload(callback: CallbackQuery) -> int | None:
    match = ORDER_DETAIL_RE.fullmatch(callback.data or "")
    return int(match.group(1)) if match else None


def _customer_lang(order) -> str:
    return order.user.language if order.user is not None else "am"


def _status_error_text(lang: str, exc: OrderError) -> str:
    if exc.code == "same_status":
        current = str(exc.context.get("current") or "")
        return ""
    if exc.code == "invalid_transition":
        return t(lang, "admin.order.invalid_transition", current=status_label(str(exc.context.get("current")), lang), new=status_label(str(exc.context.get("new")), lang))
    if exc.code == "reason_required":
        return t(lang, "admin.order.cancel_invalid")
    return t(lang, "err.generic")


async def _send_proof(callback: CallbackQuery, order, lang: str) -> None:
    proof = order.payment_proof
    if not proof:
        return
    chat_id = callback.message.chat.id
    caption = t(lang, "admin.order.proof_caption", order_no=esc(order.order_no))
    try:
        await callback.bot.send_photo(chat_id, proof, caption=caption, parse_mode="HTML")
    except TelegramBadRequest:
        try:
            await callback.bot.send_document(chat_id, proof, caption=caption, parse_mode="HTML")
        except Exception:  # noqa: BLE001
            logger.info("Could not resend payment proof for order %s", order.order_no)


@router.callback_query(F.data.startswith("adm:orders:"), IsAdmin())
async def admin_orders_list(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin
) -> None:
    parts = callback.data.split(":")
    if len(parts) != 4:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    status_raw = parts[2]
    status = None if status_raw == "all" else status_raw
    if status is not None and status not in ORDER_STATUSES:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    page = int(parts[3]) if parts[3].isdigit() else 1
    page_data = await list_orders_admin(session, status, page)
    await state.clear()
    await answer(callback)
    filter_label = t(lang, f"admin.orders.filter.{status or 'all'}")
    text = t(
        lang,
        "admin.orders.title",
        filter_label=filter_label,
        page_line=t(lang, "common.page", page=page_data.page, pages=page_data.pages),
        total=page_data.total,
    )
    if not page_data.orders:
        text += "\n\n" + t(lang, "admin.orders.empty")
    await show(callback, text, admin_orders_kb(lang, page_data))


@router.callback_query(F.data.startswith("adm:order:status:"), IsAdmin())
async def admin_order_status(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin
) -> None:
    parts = callback.data.split(":")
    if len(parts) != 5 or not parts[3].isdigit() or parts[4] not in ORDER_STATUSES:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    order_id, new_status = int(parts[3]), parts[4]
    order = await get_order(session, order_id)
    if order is None:
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    try:
        await change_order_status(session, order, new_status)
    except OrderError as exc:
        if exc.code == "same_status":
            await answer(callback, t(lang, "admin.order.already", status=status_label(new_status, lang)), alert=True)
        else:
            text = _status_error_text(lang, exc)
            await answer(callback, text or t(lang, "err.generic"), alert=True)
        return
    await state.clear()
    await session.commit()
    await answer(callback)
    await show(callback, admin_order_detail_text(order, lang), admin_order_detail_kb(lang, order))
    try:
        notified = await notify_customer_order_status(callback.bot, order, _customer_lang(order))
    except Exception:  # noqa: BLE001
        logger.exception("Customer notification failed for order %s", order.order_no)
        notified = False
    if not notified:
        try:
            await callback.bot.send_message(callback.message.chat.id, t(lang, "admin.order.notify_failed"), parse_mode="HTML")
        except Exception:  # noqa: BLE001
            pass


@router.callback_query(F.data.startswith("adm:order:cancel:"), IsAdmin())
async def admin_order_cancel_prompt(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin
) -> None:
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit():
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    order = await get_order(session, int(raw))
    if order is None:
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    if order.status == "cancelled":
        await answer(callback, t(lang, "admin.order.already", status=status_label("cancelled", lang)), alert=True)
        return
    if order.status == "delivered":
        await answer(callback, t(lang, "admin.order.invalid_transition", current=status_label("delivered", lang), new=status_label("cancelled", lang)), alert=True)
        return
    await state.clear()
    await state.set_state(OrderAdminStates.cancel_reason)
    await state.update_data(oa_order_id=order.id, oa_prompt_id=callback.message.message_id)
    await answer(callback)
    await show(
        callback,
        t(lang, "admin.order.cancel_prompt", order_no=esc(order.order_no)),
        admin_order_prompt_kb(lang, order.id),
    )


@router.callback_query(F.data.startswith("adm:order:note:"), IsAdmin())
async def admin_order_note_prompt(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin
) -> None:
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit():
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    order = await get_order(session, int(raw))
    if order is None:
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    await state.clear()
    await state.set_state(OrderAdminStates.note)
    await state.update_data(oa_order_id=order.id, oa_prompt_id=callback.message.message_id)
    await answer(callback)
    await show(
        callback,
        t(lang, "admin.order.note_prompt", order_no=esc(order.order_no)),
        admin_order_prompt_kb(lang, order.id),
    )


def _order_detail_filter(callback: CallbackQuery) -> bool:
    return _detail_payload(callback) is not None


@router.callback_query(_order_detail_filter, IsAdmin())
async def admin_order_detail(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin
) -> None:
    order_id = _detail_payload(callback)
    if order_id is None:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    order = await get_order(session, order_id)
    if order is None:
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    await state.clear()
    await answer(callback)
    await show(callback, admin_order_detail_text(order, lang), admin_order_detail_kb(lang, order))
    await _send_proof(callback, order, lang)


# ---------------------------------------------------------------- admin order text input


@router.message(StateFilter(OrderAdminStates), ~F.text.startswith("/"))
async def admin_order_input(
    message: Message, state: FSMContext, session: AsyncSession, lang: str, admin
) -> None:
    current = await state.get_state()
    data = await state.get_data()
    order_id = data.get("oa_order_id")
    if not order_id:
        await state.clear()
        await message.answer(t(lang, "err.expired"))
        return
    order = await get_order(session, int(order_id))
    if order is None:
        await state.clear()
        await message.answer(t(lang, "err.not_found"))
        return
    bot = message.bot
    chat_id = message.chat.id
    if message.text is None:
        await message.answer(t(lang, "ap.need_text"), parse_mode="HTML", reply_markup=admin_order_prompt_kb(lang, order.id))
        return
    text = message.text.strip()
    if current == OrderAdminStates.note.state:
        value = clean_text(text, 500)
        if len(value) < 2:
            await message.answer(t(lang, "admin.order.note_invalid"), parse_mode="HTML", reply_markup=admin_order_prompt_kb(lang, order.id))
            return
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        line = f"[{stamp}] {value}"
        order.notes = (order.notes + "\n" + line) if order.notes else line
        await state.clear()
        await session.flush()
        await bot.send_message(
            chat_id,
            t(lang, "admin.order.note_added") + "\n\n" + admin_order_detail_text(order, lang),
            parse_mode="HTML",
            reply_markup=admin_order_detail_kb(lang, order),
            disable_web_page_preview=True,
        )
        return
    if current == OrderAdminStates.cancel_reason.state:
        value = clean_text(text, 300)
        if len(value) < 2:
            await message.answer(t(lang, "admin.order.cancel_invalid"), parse_mode="HTML", reply_markup=admin_order_prompt_kb(lang, order.id))
            return
        try:
            await change_order_status(session, order, "cancelled", reason=value)
        except OrderError as exc:
            err = _status_error_text(lang, exc) or t(lang, "err.generic")
            await message.answer(err, parse_mode="HTML", reply_markup=admin_order_prompt_kb(lang, order.id))
            if exc.code in {"same_status", "invalid_transition"}:
                await state.clear()
            return
        await state.clear()
        await session.commit()
        await bot.send_message(
            chat_id,
            t(lang, "admin.order.cancelled") + "\n\n" + admin_order_detail_text(order, lang),
            parse_mode="HTML",
            reply_markup=admin_order_detail_kb(lang, order),
            disable_web_page_preview=True,
        )
        try:
            notified = await notify_customer_order_status(bot, order, _customer_lang(order))
            if not notified:
                await bot.send_message(chat_id, t(lang, "admin.order.notify_failed"), parse_mode="HTML")
        except Exception:  # noqa: BLE001
            logger.exception("Customer notification failed for cancelled order %s", order.order_no)
        return
    await state.clear()
    await message.answer(t(lang, "err.expired"))


# ---------------------------------------------------------------- notification quick actions


async def _quick_action(
    callback: CallbackQuery, session: AsyncSession, lang: str, new_status: str
) -> None:
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit():
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    order = await get_order(session, int(raw))
    if order is None:
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    customer_lang = _customer_lang(order)
    reason = t(customer_lang, "order.cancel.default_reason") if new_status == "cancelled" else None
    try:
        await change_order_status(session, order, new_status, reason=reason)
    except OrderError as exc:
        if exc.code == "same_status":
            await answer(callback, t(lang, "admin.order.already", status=status_label(new_status, lang)), alert=True)
            try:
                await edit_markup(callback, admin_alert_kb(lang, order))
            except Exception:  # noqa: BLE001
                pass
        else:
            await answer(callback, _status_error_text(lang, exc) or t(lang, "err.generic"), alert=True)
        return
    await session.commit()
    await answer(callback, t(lang, "admin.order.status_changed", status=status_label(new_status, lang)))
    try:
        await edit_markup(callback, admin_alert_kb(lang, order))
    except Exception:  # noqa: BLE001
        pass
    try:
        await callback.bot.send_message(
            callback.message.chat.id,
            t(lang, "admin.alert.action_done", order_no=esc(order.order_no), status=status_label(new_status, lang)),
            parse_mode="HTML",
        )
    except Exception:  # noqa: BLE001
        pass
    try:
        await notify_customer_order_status(callback.bot, order, customer_lang)
    except Exception:  # noqa: BLE001
        logger.exception("Customer notification failed after quick action for order %s", order.order_no)


@router.callback_query(F.data.startswith("adm:alert:confirm:"), IsAdmin())
async def admin_alert_confirm(callback: CallbackQuery, session: AsyncSession, lang: str, admin) -> None:
    await _quick_action(callback, session, lang, "confirmed")


@router.callback_query(F.data.startswith("adm:alert:cancel:"), IsAdmin())
async def admin_alert_cancel(callback: CallbackQuery, session: AsyncSession, lang: str, admin) -> None:
    await _quick_action(callback, session, lang, "cancelled")

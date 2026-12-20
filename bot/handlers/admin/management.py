"""Owner-only admin tools: traders, categories, broadcast, reports, settings, bulk requests."""

from __future__ import annotations

import asyncio
import logging
import re
from decimal import Decimal

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import PAYMENT_METHOD_IDS
from bot.constants import ADMIN_PAGE_SIZE, BULK_STATUSES
from bot.handlers.admin.common import IsAdmin, ensure_owner, show_admin_home
from bot.i18n import t
from bot.keyboards.admin import (
    admin_bc_audience_kb,
    admin_bc_preview_kb,
    admin_bc_prompt_kb,
    admin_bulk_alert_kb,
    admin_bulk_detail_kb,
    admin_bulk_list_kb,
    admin_cat_detail_kb,
    admin_cat_parent_kb,
    admin_cats_kb,
    admin_delivery_menu_kb,
    admin_payments_kb,
    admin_reports_kb,
    admin_settings_kb,
    admin_settings_prompt_kb,
    admin_trader_detail_kb,
    admin_traders_kb,
)
from bot.keyboards.common import btn, kb
from bot.models import BulkRequest, User
from bot.notifications import notify_customer_simple, safe_send
from bot.services import broadcast as broadcast_service
from bot.services import catalog as catalog_service
from bot.services.orders import get_bulk_request, list_bulk_requests
from bot.services.reports import build_report
from bot.services.settings import get_settings_map, set_setting
from bot.services.users import broadcast_recipients, list_pending_traders, set_trader_status
from bot.states import AdminSettingStates, BroadcastStates, CategoryStates
from bot.texts import category_name, payment_label, product_name
from bot.ui import answer, edit_markup, send_inline_with_persistent, show
from bot.utils import (
    USERNAME_RE,
    clean_text,
    esc,
    format_local,
    money,
    parse_callback_ints,
    parse_int,
    parse_money,
    truncate,
)

logger = logging.getLogger(__name__)
router = Router(name="admin_management")

_bg_tasks: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)


def _noop_kb(lang: str):
    return kb([[btn(t(lang, "admin.btn.home"), "adm:home")]])


# ================================================================ TRADERS


async def _render_traders(callback: CallbackQuery, session: AsyncSession, lang: str, page: int = 1) -> None:
    traders = await list_pending_traders(session)
    total = len(traders)
    pages = max(1, (total + ADMIN_PAGE_SIZE - 1) // ADMIN_PAGE_SIZE) if total else 1
    page = max(1, min(page, pages))
    start = (page - 1) * ADMIN_PAGE_SIZE
    page_items = traders[start:start + ADMIN_PAGE_SIZE]
    text = t(lang, "admin.traders.title", page_line=t(lang, "common.page", page=page, pages=pages), total=total)
    if not page_items:
        text += "\n\n" + t(lang, "admin.traders.empty")
    await show(callback, text, admin_traders_kb(lang, page_items, page, pages))


@router.callback_query(F.data.startswith("adm:traders:"), IsAdmin())
async def admin_traders(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin
) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    raw = callback.data.rsplit(":", 1)[-1]
    await state.clear()
    await answer(callback)
    await _render_traders(callback, session, lang, int(raw) if raw.isdigit() else 1)


def _trader_detail_text(user, lang: str, tz_name: str, notice: str | None = None) -> str:
    status = user.trader_status if user.trader_status in {"pending", "approved", "rejected"} else "none"
    text = t(
        lang, "admin.trader.detail",
        shop=esc(user.shop_name or "—"), name=esc(user.name or "—"), phone=esc(user.phone or "—"),
        location=esc(user.trader_location or "—"), tg_id=user.telegram_id,
        date=format_local(user.created_at, tz_name), status=t(lang, f"admin.trader_status.{status}"),
    )
    return (notice + "\n\n" + text) if notice else text


@router.callback_query(F.data.startswith("adm:trader:set:"), IsAdmin())
async def admin_trader_set(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin, app_settings=None
) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    parts = callback.data.split(":")
    if len(parts) != 5 or not parts[3].lstrip("-").isdigit() or parts[4] not in {"approved", "rejected"}:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    tg_id, action = int(parts[3]), parts[4]
    user = await session.get(User, tg_id)
    if user is None or user.buyer_type != "trader":
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    await state.clear()
    if user.trader_status != "pending":
        await answer(callback, t(lang, "admin.trader.already"), alert=True)
        return
    await set_trader_status(session, user, action)
    await session.commit()
    await answer(callback, t(lang, "admin.trader.approved" if action == "approved" else "admin.trader.rejected"))
    tz_name = getattr(app_settings, "timezone", "Africa/Addis_Ababa")
    await show(
        callback,
        _trader_detail_text(user, lang, tz_name, t(lang, "admin.trader.approved" if action == "approved" else "admin.trader.rejected")),
        admin_trader_detail_kb(lang, user),
    )
    key = "trader.approved_notify" if action == "approved" else "trader.rejected_notify"
    try:
        ok = await notify_customer_simple(callback.bot, user.telegram_id, user.language, key)
        if not ok:
            await callback.bot.send_message(callback.message.chat.id, t(lang, "admin.trader.notify_failed"))
    except Exception:  # noqa: BLE001
        logger.exception("Could not notify trader %s", tg_id)


def _trader_detail_filter(callback: CallbackQuery) -> bool:
    parts = (callback.data or "").split(":")
    return len(parts) == 3 and parts[1] == "trader" and parts[2].lstrip("-").isdigit()


@router.callback_query(_trader_detail_filter, IsAdmin())
async def admin_trader_detail(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin, app_settings=None
) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    tg_id = int(callback.data.rsplit(":", 1)[-1])
    user = await session.get(User, tg_id)
    if user is None or user.buyer_type != "trader":
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    await state.clear()
    await answer(callback)
    await show(
        callback,
        _trader_detail_text(user, lang, getattr(app_settings, "timezone", "Africa/Addis_Ababa")),
        admin_trader_detail_kb(lang, user),
    )


# ================================================================ CATEGORIES


async def _show_cats(callback: CallbackQuery, session: AsyncSession, lang: str, notice: str | None = None) -> None:
    cats = await catalog_service.list_top_categories(session, include_inactive=True)
    text = t(lang, "admin.cats.title")
    if not cats:
        text += "\n\n" + t(lang, "admin.cats.empty")
    if notice:
        text = notice + "\n\n" + text
    await show(callback, text, admin_cats_kb(lang, cats))


def _cat_detail_text(category, subs: list, lang: str, notice: str | None = None) -> str:
    parent = category.parent
    parent_label = category_name(parent, lang) if parent is not None else t(lang, "admin.cats.parent_none")
    if category.parent_id is None:
        if subs:
            subs_block = "\n".join(
                f"• {esc(category_name(sub, lang))} — {t(lang, 'admin.cats.sub_active' if sub.active else 'admin.cats.sub_hidden')}"
                for sub in subs
            )
        else:
            subs_block = t(lang, "admin.cats.no_subs")
    else:
        subs_block = ""
    text = t(
        lang, "admin.cats.detail",
        name=esc(category_name(category, lang)), parent=esc(parent_label),
        status=t(lang, "admin.cats.status.active" if category.active else "admin.cats.status.hidden"),
        position=category.position, subs=subs_block,
    )
    return (notice + "\n\n" + text) if notice else text


async def _show_cat_detail(callback: CallbackQuery, session: AsyncSession, lang: str, category, notice: str | None = None) -> None:
    subs = await catalog_service.list_subcategories(session, category.id, include_inactive=True) if category.parent_id is None else []
    await show(callback, _cat_detail_text(category, subs, lang, notice), admin_cat_detail_kb(lang, category, subs))


@router.callback_query(F.data.startswith("ac:"), IsAdmin())
async def admin_categories_dispatch(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin
) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else ""

    if action == "home":
        await state.clear()
        await answer(callback)
        await _show_cats(callback, session, lang)
        return
    if action == "cancel":
        await state.clear()
        await answer(callback)
        await _show_cats(callback, session, lang)
        return
    if action == "add":
        await state.clear()
        await answer(callback)
        top = await catalog_service.list_top_categories(session, include_inactive=True)
        await show(callback, t(lang, "admin.cats.add_choose_parent"), admin_cat_parent_kb(lang, top))
        return
    if action == "new" and len(parts) == 3 and parts[2].isdigit():
        parent_id = int(parts[2])
        parent = None
        if parent_id:
            parent = await catalog_service.get_category(session, parent_id)
            if parent is None or parent.parent_id is not None:
                await answer(callback, t(lang, "err.expired"), alert=True)
                return
        await state.clear()
        await state.set_state(CategoryStates.name_am)
        await state.update_data(cat_parent_id=parent.id if parent else None, cat_edit_id=None)
        await answer(callback)
        await show(callback, t(lang, "admin.cats.prompt_add_am", progress=t(lang, "co.progress", step=1, total=2)), kb([[btn(t(lang, "common.cancel"), "ac:cancel")]]))
        return
    if action == "view" and len(parts) == 3 and parts[2].isdigit():
        category = await catalog_service.get_category(session, int(parts[2]))
        if category is None:
            await answer(callback, t(lang, "err.not_found"), alert=True)
            return
        await state.clear()
        await answer(callback)
        await _show_cat_detail(callback, session, lang, category)
        return
    if action in {"rename_am", "rename_en"} and len(parts) == 3 and parts[2].isdigit():
        category = await catalog_service.get_category(session, int(parts[2]))
        if category is None:
            await answer(callback, t(lang, "err.not_found"), alert=True)
            return
        await state.clear()
        target_state = CategoryStates.name_am if action == "rename_am" else CategoryStates.name_en
        await state.set_state(target_state)
        await state.update_data(cat_edit_id=category.id, cat_parent_id=category.parent_id)
        await answer(callback)
        key = "admin.cats.prompt_rename_am" if action == "rename_am" else "admin.cats.prompt_rename_en"
        current = category.name_am if action == "rename_am" else category.name_en
        await show(callback, t(lang, key, current=esc(current)), kb([[btn(t(lang, "common.cancel"), "ac:cancel")]]))
        return
    if action == "move" and len(parts) == 4 and parts[2].isdigit() and parts[3] in {"-1", "1"}:
        category = await catalog_service.get_category(session, int(parts[2]))
        if category is None:
            await answer(callback, t(lang, "err.not_found"), alert=True)
            return
        moved = await catalog_service.move_category(session, category, int(parts[3]))
        await state.clear()
        await answer(callback, t(lang, "admin.cats.moved" if moved else "admin.cats.move_edge"))
        await _show_cat_detail(callback, session, lang, category)
        return
    if action == "toggle" and len(parts) == 3 and parts[2].isdigit():
        category = await catalog_service.get_category(session, int(parts[2]))
        if category is None:
            await answer(callback, t(lang, "err.not_found"), alert=True)
            return
        category.active = not category.active
        await session.flush()
        await state.clear()
        await answer(callback, t(lang, "admin.cats.toggled"))
        await _show_cat_detail(callback, session, lang, category)
        return
    await answer(callback, t(lang, "err.expired"), alert=True)


@router.message(StateFilter(CategoryStates), IsAdmin(), ~F.text.startswith("/"))
async def category_input(message: Message, state: FSMContext, session: AsyncSession, lang: str, admin) -> None:
    if admin.role != "owner":
        await state.clear()
        await message.answer(t(lang, "admin.owner_only"))
        return
    current = await state.get_state()
    data = await state.get_data()
    cancel_kb = kb([[btn(t(lang, "common.cancel"), "ac:cancel")]])
    if message.text is None:
        await message.answer(t(lang, "ap.need_text"), parse_mode="HTML", reply_markup=cancel_kb)
        return
    value = clean_text(message.text, 120)
    if len(value) < 2:
        await message.answer(t(lang, "admin.cats.invalid_name"), parse_mode="HTML", reply_markup=cancel_kb)
        return
    bot, chat_id = message.bot, message.chat.id
    edit_id = data.get("cat_edit_id")
    parent_id = data.get("cat_parent_id")
    if current == CategoryStates.name_am.state:
        if edit_id:
            category = await catalog_service.get_category(session, int(edit_id))
            if category is None:
                await state.clear()
                await message.answer(t(lang, "err.not_found"))
                return
            category.name_am = value
            await session.flush()
            await state.clear()
            subs = await catalog_service.list_subcategories(session, category.id, include_inactive=True) if category.parent_id is None else []
            await bot.send_message(chat_id, _cat_detail_text(category, subs, lang, t(lang, "admin.cats.renamed")), parse_mode="HTML", reply_markup=admin_cat_detail_kb(lang, category, subs))
            return
        await state.update_data(cat_name_am=value)
        await state.set_state(CategoryStates.name_en)
        await bot.send_message(chat_id, t(lang, "admin.cats.prompt_add_en", progress=t(lang, "co.progress", step=2, total=2)), parse_mode="HTML", reply_markup=cancel_kb)
        return
    if current == CategoryStates.name_en.state:
        if edit_id:
            category = await catalog_service.get_category(session, int(edit_id))
            if category is None:
                await state.clear()
                await message.answer(t(lang, "err.not_found"))
                return
            category.name_en = value
            await session.flush()
            await state.clear()
            subs = await catalog_service.list_subcategories(session, category.id, include_inactive=True) if category.parent_id is None else []
            await bot.send_message(chat_id, _cat_detail_text(category, subs, lang, t(lang, "admin.cats.renamed")), parse_mode="HTML", reply_markup=admin_cat_detail_kb(lang, category, subs))
            return
        name_am = data.get("cat_name_am")
        if not name_am:
            await state.clear()
            await message.answer(t(lang, "err.expired"))
            return
        category = await catalog_service.create_category(session, parent_id, name_am, value)
        await session.flush()
        await state.clear()
        category = await catalog_service.get_category(session, category.id)
        subs = await catalog_service.list_subcategories(session, category.id, include_inactive=True) if category.parent_id is None else []
        await bot.send_message(chat_id, _cat_detail_text(category, subs, lang, t(lang, "admin.cats.added")), parse_mode="HTML", reply_markup=admin_cat_detail_kb(lang, category, subs))
        return
    await state.clear()
    await message.answer(t(lang, "err.expired"))


# ================================================================ BROADCAST


def _audience_label(lang: str, audience: str) -> str:
    return t(lang, f"admin.bc.audience.{audience}")


async def _render_bc_audience(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, notice: str | None = None) -> None:
    await state.clear()
    text = t(lang, "admin.bc.title")
    if notice:
        text = notice + "\n\n" + text
    await show(callback, text, admin_bc_audience_kb(lang))


@router.callback_query(F.data == "adm:bc", IsAdmin())
async def admin_bc(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    await answer(callback)
    await _render_bc_audience(callback, session, lang, state)


@router.callback_query(F.data.startswith("bc:aud:"), IsAdmin())
async def admin_bc_audience(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin
) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    audience = callback.data.rsplit(":", 1)[-1]
    if audience not in {"all", "traders", "individuals"}:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    recipients = await broadcast_recipients(session, audience)
    if not recipients:
        await answer(callback, t(lang, "admin.bc.no_recipients"), alert=True)
        return
    await state.clear()
    await state.set_state(BroadcastStates.message)
    await state.update_data(bc_audience=audience, bc_count=len(recipients), bc_text=None, bc_file_id=None, bc_type=None)
    await answer(callback)
    await show(
        callback,
        t(lang, "admin.bc.prompt", audience=_audience_label(lang, audience), count=len(recipients)),
        admin_bc_prompt_kb(lang),
    )


@router.callback_query(F.data == "bc:edit", IsAdmin())
async def admin_bc_edit(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    data = await state.get_data()
    audience = data.get("bc_audience")
    if audience not in {"all", "traders", "individuals"}:
        await answer(callback, t(lang, "err.expired"), alert=True)
        await _render_bc_audience(callback, session, lang, state)
        return
    recipients = await broadcast_recipients(session, audience)
    if not recipients:
        await answer(callback, t(lang, "admin.bc.no_recipients"), alert=True)
        await _render_bc_audience(callback, session, lang, state)
        return
    await state.set_state(BroadcastStates.message)
    await state.update_data(bc_count=len(recipients), bc_text=None, bc_file_id=None, bc_type=None, bc_preview_id=None)
    await answer(callback)
    await show(
        callback,
        t(lang, "admin.bc.prompt", audience=_audience_label(lang, audience), count=len(recipients)),
        admin_bc_prompt_kb(lang),
    )


@router.callback_query(F.data == "bc:cancel", IsAdmin())
async def admin_bc_cancel(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    await answer(callback)
    await _render_bc_audience(callback, session, lang, state, notice=t(lang, "admin.bc.cancelled"))


@router.message(BroadcastStates.message, IsAdmin(), ~F.text.startswith("/"))
async def admin_bc_input(message: Message, state: FSMContext, session: AsyncSession, lang: str, admin) -> None:
    if admin.role != "owner":
        await state.clear()
        await message.answer(t(lang, "admin.owner_only"))
        return
    data = await state.get_data()
    audience = data.get("bc_audience")
    if audience not in {"all", "traders", "individuals"}:
        await state.clear()
        await message.answer(t(lang, "err.expired"))
        return
    file_id = None
    media_type = None
    raw_text = ""
    if message.photo:
        file_id, media_type, raw_text = message.photo[-1].file_id, "photo", message.caption or ""
    elif message.video:
        file_id, media_type, raw_text = message.video.file_id, "video", message.caption or ""
    elif message.text:
        raw_text = message.text
    else:
        await message.answer(t(lang, "admin.bc.invalid"), parse_mode="HTML", reply_markup=admin_bc_prompt_kb(lang))
        return
    raw_text = clean_text(raw_text, 801)
    if len(raw_text) < 1 or len(raw_text) > 800:
        await message.answer(t(lang, "admin.bc.invalid"), parse_mode="HTML", reply_markup=admin_bc_prompt_kb(lang))
        return
    safe_text = esc(raw_text)
    await state.update_data(bc_text=safe_text, bc_file_id=file_id, bc_type=media_type)
    recipients = await broadcast_recipients(session, audience)
    await state.update_data(bc_count=len(recipients))
    note = ("\n\n" + t(lang, "admin.bc.media_note")) if file_id else ""
    preview = t(
        lang, "admin.bc.preview",
        audience=_audience_label(lang, audience), count=len(recipients), preview=safe_text + note,
    )
    bot = message.bot
    chat_id = message.chat.id
    old_preview = data.get("bc_preview_id")
    if old_preview:
        try:
            await bot.delete_message(chat_id, int(old_preview))
        except Exception:  # noqa: BLE001
            pass
    sent = await bot.send_message(chat_id, preview, parse_mode="HTML", reply_markup=admin_bc_preview_kb(lang), disable_web_page_preview=True)
    await state.update_data(bc_preview_id=sent.message_id)


@router.callback_query(F.data == "bc:send", IsAdmin())
async def admin_bc_send(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    data = await state.get_data()
    audience = data.get("bc_audience") or "all"
    text = data.get("bc_text")
    if not text:
        await state.clear()
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    recipients = await broadcast_recipients(session, audience)
    if not recipients:
        await answer(callback, t(lang, "admin.bc.no_recipients"), alert=True)
        await _render_bc_audience(callback, session, lang, state)
        return
    await state.clear()
    await answer(callback)
    bot = callback.bot
    chat_id = callback.message.chat.id
    status_id = callback.message.message_id
    file_id = data.get("bc_file_id")
    media_type = data.get("bc_type")
    await show(callback, t(lang, "admin.bc.started", count=len(recipients)), _noop_kb(lang))

    async def progress(done: int, total: int) -> None:
        try:
            await bot.edit_message_text(
                t(lang, "admin.bc.progress", done=done, total=total, sent=done, blocked=0, failed=0),
                chat_id=chat_id, message_id=status_id, reply_markup=_noop_kb(lang), parse_mode="HTML",
            )
        except Exception:  # noqa: BLE001
            pass

    async def runner() -> None:
        try:
            result = await broadcast_service.run_broadcast(
                bot, recipients, text,
                photo_file_id=file_id if media_type == "photo" else None,
                video_file_id=file_id if media_type == "video" else None,
                progress=progress,
            )
            summary = t(lang, "admin.bc.done", sent=result.sent, blocked=result.blocked, failed=result.failed)
        except Exception:  # noqa: BLE001
            logger.exception("Broadcast task failed")
            summary = t(lang, "err.generic")
        try:
            await bot.edit_message_text(summary, chat_id=chat_id, message_id=status_id, reply_markup=_noop_kb(lang), parse_mode="HTML")
        except Exception:  # noqa: BLE001
            await safe_send(bot, chat_id, summary, reply_markup=_noop_kb(lang))

    _spawn(runner())


# ================================================================ BULK REQUESTS (ADMIN)


async def _render_bulk_list(callback: CallbackQuery, session: AsyncSession, lang: str, page: int) -> None:
    requests, page, pages, total = await list_bulk_requests(session, page, ADMIN_PAGE_SIZE)
    text = t(lang, "admin.bulk.title", page_line=t(lang, "common.page", page=page, pages=pages), total=total)
    if not requests:
        text += "\n\n" + t(lang, "admin.bulk.empty")
    await show(callback, text, admin_bulk_list_kb(lang, requests, page, pages))


def _bulk_detail_text(request: BulkRequest, lang: str, tz_name: str, notice: str | None = None) -> str:
    user = request.user
    text = t(
        lang, "admin.bulk.detail", id=request.id, status=t(lang, f"admin.bulk.status.{request.status}"),
        date=format_local(request.created_at, tz_name),
        name=esc(user.name if user and user.name else "—"), tg_id=request.user_id,
        phone=esc(user.phone if user and user.phone else "—"), shop=esc(user.shop_name if user and user.shop_name else "—"),
        details=esc(request.details),
    )
    return (notice + "\n\n" + text) if notice else text


@router.callback_query(F.data.startswith("adm:bulk:status:"), IsAdmin())
async def admin_bulk_status(
    callback: CallbackQuery, session: AsyncSession, lang: str, admin, app_settings=None
) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    parts = callback.data.split(":")
    if len(parts) != 5 or not parts[3].isdigit() or parts[4] not in BULK_STATUSES:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    request = await get_bulk_request(session, int(parts[3]))
    new_status = parts[4]
    if request is None:
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    if request.status == new_status or (new_status == "contacted" and request.status == "closed"):
        await answer(callback, t(lang, "admin.bulk.already"), alert=True)
        return
    request.status = new_status
    await session.flush()
    await answer(callback, t(lang, "admin.bulk.updated"))
    await show(callback, _bulk_detail_text(request, lang, getattr(app_settings, "timezone", "Africa/Addis_Ababa")), admin_bulk_detail_kb(lang, request))


@router.callback_query(F.data.startswith("adm:bulk:view:"), IsAdmin())
async def admin_bulk_view(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin, app_settings=None
) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit():
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    request = await get_bulk_request(session, int(raw))
    if request is None:
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    await state.clear()
    await answer(callback)
    await show(callback, _bulk_detail_text(request, lang, getattr(app_settings, "timezone", "Africa/Addis_Ababa")), admin_bulk_detail_kb(lang, request))


@router.callback_query(F.data.startswith("adm:bulk:done:"), IsAdmin())
async def admin_bulk_done(callback: CallbackQuery, session: AsyncSession, lang: str, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit():
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    request = await get_bulk_request(session, int(raw))
    if request is None:
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    if request.status != "new":
        await answer(callback, t(lang, "admin.bulk.already"), alert=True)
        try:
            await edit_markup(callback, admin_bulk_alert_kb(lang, request))
        except Exception:  # noqa: BLE001
            pass
        return
    request.status = "contacted"
    await session.flush()
    await answer(callback, t(lang, "admin.bulk.updated"))
    try:
        await edit_markup(callback, admin_bulk_alert_kb(lang, request))
    except Exception:  # noqa: BLE001
        pass


def _bulk_page_filter(callback: CallbackQuery) -> bool:
    parts = (callback.data or "").split(":")
    return len(parts) == 3 and parts[0] == "adm" and parts[1] == "bulk" and parts[2].isdigit()


@router.callback_query(_bulk_page_filter, IsAdmin())
async def admin_bulk_list(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    page = int(callback.data.rsplit(":", 1)[-1])
    await state.clear()
    await answer(callback)
    await _render_bulk_list(callback, session, lang, page)


# ================================================================ REPORTS


@router.callback_query(F.data == "adm:reports", IsAdmin())
async def admin_reports(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin, app_settings=None) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    await state.clear()
    await answer(callback)
    tz_name = getattr(app_settings, "timezone", "Africa/Addis_Ababa")
    threshold = getattr(app_settings, "low_stock_threshold", 5)
    report = await build_report(session, tz_name, threshold)
    generated = format_local(report.generated_at_utc, tz_name) if report.generated_at_utc else "—"
    if report.top_products:
        top_lines = []
        for idx, item in enumerate(report.top_products, start=1):
            name = item.name_am if lang == "am" else item.name_en
            if not name:
                name = item.name_en or item.name_am or "—"
            top_lines.append(t(lang, "report.top.line", index=idx, name=esc(name), qty=item.quantity, revenue=money(item.revenue)))
        top_text = "\n".join(top_lines)
    else:
        top_text = t(lang, "report.top.empty")
    split_text = "\n".join(
        t(lang, f"report.split.{split.buyer_type}", orders=split.orders, revenue=money(split.revenue))
        for split in report.buyer_split
    )
    if report.low_stock:
        low_lines = []
        for item in report.low_stock:
            name = item.product_name_am if lang == "am" else item.product_name_en
            if not name:
                name = item.product_name_en or item.product_name_am or "—"
            variant_parts = [p for p in (item.size, item.color) if p]
            variant = f" · {' / '.join(variant_parts)}" if variant_parts else ""
            stock_text = t(lang, "report.low.zero") if item.stock <= 0 else t(lang, "report.low.count", stock=item.stock)
            low_lines.append(t(lang, "report.low.item", name=esc(name), code=esc(item.code), variant=esc(variant), stock_text=stock_text))
        low_text = "\n".join(low_lines)
    else:
        low_text = t(lang, "report.low.empty")
    text = t(
        lang, "admin.reports.title", generated=generated,
        today_orders=report.today.orders, today_revenue=money(report.today.revenue),
        week_orders=report.week.orders, week_revenue=money(report.week.revenue),
        month_orders=report.month.orders, month_revenue=money(report.month.revenue),
        top_products=top_text, buyer_split=split_text, threshold=threshold, low_stock=low_text,
    )
    await show(callback, text, admin_reports_kb(lang))


# ================================================================ SETTINGS


PAYMENT_SHORT_KEYS = {
    "cod": "admin.pay.short.cod",
    "telebirr": "admin.pay.short.telebirr",
    "cbe_birr": "admin.pay.short.cbe",
    "bank_transfer": "admin.pay.short.bank",
}

PROMPT_KEYS = {
    "telebirr_number": "admin.settings.prompt.telebirr_number",
    "cbe_birr_number": "admin.settings.prompt.cbe_birr_number",
    "bank_details": "admin.settings.prompt.bank_details",
    "delivery_fee": "admin.settings.prompt.delivery_fee",
    "other_region_delivery_fee": "admin.settings.prompt.other_region_delivery_fee",
    "sales_agent_username": "admin.settings.prompt.sales_agent_username",
    "welcome_message": "admin.settings.prompt.welcome_message",
    "admin_group_id": "admin.settings.prompt.admin_group_id",
}
SETTING_TARGETS = {
    "telebirr_number": "payments",
    "cbe_birr_number": "payments",
    "bank_details": "payments",
    "delivery_fee": "delivery",
    "other_region_delivery_fee": "delivery",
    "sales_agent_username": "settings",
    "welcome_message": "settings",
    "admin_group_id": "settings",
}


def _enabled(settings_map: dict) -> list[str]:
    raw = settings_map.get("payment_methods") or []
    enabled = [m for m in PAYMENT_METHOD_IDS if m in raw] if isinstance(raw, list) else []
    return enabled or ["cod"]


def _payments_text(settings_map: dict, lang: str) -> str:
    return t(lang, "admin.settings.payments_title") + "\n\n" + t(lang, "admin.settings.payments_note")


def _settings_text(settings_map: dict, lang: str) -> str:
    mode = settings_map.get("order_mode", "in_bot")
    if mode not in {"in_bot", "redirect_to_agent"}:
        mode = "in_bot"
    approval = bool(settings_map.get("trader_approval_required", True))
    enabled = _enabled(settings_map)
    payments = ", ".join(t(lang, PAYMENT_SHORT_KEYS[m]) for m in enabled)
    agent = str(settings_map.get("sales_agent_username") or "").strip()
    welcome = str(settings_map.get("welcome_message") or "").strip()
    group = settings_map.get("admin_group_id")
    return t(
        lang, "admin.settings.title",
        order_mode=t(lang, f"admin.settings.mode.{mode}"),
        trader_approval=t(lang, "admin.common.on" if approval else "admin.common.off"),
        delivery_fee=money(Decimal(str(settings_map.get("delivery_fee", "150")))),
        other_fee=money(Decimal(str(settings_map.get("other_region_delivery_fee", "300")))),
        payments=payments,
        agent=("@" + agent) if agent else t(lang, "admin.common.none"),
        welcome=esc(truncate(welcome, 80)) if welcome else t(lang, "admin.settings.welcome_default"),
        admin_group=str(group) if group else t(lang, "admin.common.none"),
    )


def _screen(session_map: dict, lang: str, target: str, notice: str | None = None) -> tuple[str, object]:
    if target == "payments":
        text, markup = _payments_text(session_map, lang), admin_payments_kb(lang, _enabled(session_map))
    elif target == "delivery":
        text = t(
            lang, "admin.settings.delivery_title",
            addis=money(Decimal(str(session_map.get("delivery_fee", "150")))),
            other=money(Decimal(str(session_map.get("other_region_delivery_fee", "300")))),
        )
        markup = admin_delivery_menu_kb(lang)
    else:
        text, markup = _settings_text(session_map, lang), admin_settings_kb(lang)
    if notice:
        text = notice + "\n\n" + text
    return text, markup


@router.callback_query(F.data == "adm:settings", IsAdmin())
async def admin_settings(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    await state.clear()
    await answer(callback)
    settings_map = await get_settings_map(session)
    text, markup = _screen(settings_map, lang, "settings")
    await show(callback, text, markup)


@router.callback_query(F.data == "aset:mode", IsAdmin())
async def aset_mode(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    settings_map = await get_settings_map(session)
    new_mode = "redirect_to_agent" if settings_map.get("order_mode") == "in_bot" else "in_bot"
    await set_setting(session, "order_mode", new_mode)
    await session.flush()
    settings_map["order_mode"] = new_mode
    await answer(callback, t(lang, "admin.settings.mode_switched", mode=t(lang, f"admin.settings.mode.{new_mode}")))
    notice = None
    if new_mode == "redirect_to_agent" and not str(settings_map.get("sales_agent_username") or "").strip():
        notice = t(lang, "admin.settings.mode_warning")
    text, markup = _screen(settings_map, lang, "settings", notice)
    await show(callback, text, markup)


@router.callback_query(F.data == "aset:approval", IsAdmin())
async def aset_approval(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    settings_map = await get_settings_map(session)
    new_value = not bool(settings_map.get("trader_approval_required", True))
    await set_setting(session, "trader_approval_required", new_value)
    await session.flush()
    settings_map["trader_approval_required"] = new_value
    status = t(lang, "admin.common.on" if new_value else "admin.common.off")
    note = t(lang, "admin.settings.approval_note_on" if new_value else "admin.settings.approval_note_off")
    await answer(callback, t(lang, "admin.settings.approval_switched", status=status, note=note))
    text, markup = _screen(settings_map, lang, "settings")
    await show(callback, text, markup)


@router.callback_query(F.data == "aset:delivery_menu", IsAdmin())
async def aset_delivery_menu(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    await state.clear()
    await answer(callback)
    settings_map = await get_settings_map(session)
    text, markup = _screen(settings_map, lang, "delivery")
    await show(callback, text, markup)


@router.callback_query(F.data == "aset:payments", IsAdmin())
async def aset_payments(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    await state.clear()
    await answer(callback)
    settings_map = await get_settings_map(session)
    text, markup = _screen(settings_map, lang, "payments")
    await show(callback, text, markup)


@router.callback_query(F.data.startswith("aset:pay_toggle:"), IsAdmin())
async def aset_pay_toggle(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    method = callback.data.rsplit(":", 1)[-1]
    if method not in PAYMENT_METHOD_IDS:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    settings_map = await get_settings_map(session)
    enabled = _enabled(settings_map)
    if method in enabled:
        if len(enabled) <= 1:
            await answer(callback, t(lang, "admin.pay.at_least_one"), alert=True)
            return
        enabled.remove(method)
    else:
        enabled.append(method)
    new_enabled = [m for m in PAYMENT_METHOD_IDS if m in enabled]
    await set_setting(session, "payment_methods", new_enabled)
    await session.flush()
    settings_map["payment_methods"] = new_enabled
    await state.clear()
    await answer(callback, t(lang, "admin.pay.toggled"))
    await show(callback, _payments_text(settings_map, lang), admin_payments_kb(lang, new_enabled))


@router.callback_query(F.data.startswith("aset:edit:"), IsAdmin())
async def aset_edit(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    key = callback.data.rsplit(":", 1)[-1]
    if key not in PROMPT_KEYS:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    target = SETTING_TARGETS[key]
    await state.clear()
    await state.set_state(AdminSettingStates.value)
    await state.update_data(aset_key=key)
    await answer(callback)
    await show(callback, t(lang, PROMPT_KEYS[key]), admin_settings_prompt_kb(lang, f"aset:back:{target}"))


@router.callback_query(F.data.startswith("aset:back:"), IsAdmin())
async def aset_back(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    if not await ensure_owner(callback, session, lang):
        return
    target = callback.data.rsplit(":", 1)[-1]
    if target not in {"settings", "payments", "delivery"}:
        target = "settings"
    await state.clear()
    await answer(callback)
    settings_map = await get_settings_map(session)
    text, markup = _screen(settings_map, lang, target)
    await show(callback, text, markup)


@router.message(AdminSettingStates.value, IsAdmin(), ~F.text.startswith("/"))
async def aset_input(message: Message, state: FSMContext, session: AsyncSession, lang: str, admin) -> None:
    if admin.role != "owner":
        await state.clear()
        await message.answer(t(lang, "admin.owner_only"))
        return
    data = await state.get_data()
    key = data.get("aset_key")
    target = SETTING_TARGETS.get(key or "", "settings")
    cancel_kb = admin_settings_prompt_kb(lang, f"aset:back:{target}")
    if message.text is None:
        await message.answer(t(lang, "ap.need_text"), parse_mode="HTML", reply_markup=cancel_kb)
        return
    raw = message.text.strip()
    lower = raw.lower()
    error: str | None = None
    value: object = None
    if key in {"delivery_fee", "other_region_delivery_fee"}:
        parsed = parse_money(raw, allow_zero=True)
        if parsed is None:
            error = t(lang, "admin.settings.invalid.money")
        else:
            value = str(parsed)
    elif key == "sales_agent_username":
        if lower == "none":
            value = ""
        else:
            candidate = raw.lstrip("@").strip()
            if not USERNAME_RE.match(candidate):
                error = t(lang, "admin.settings.invalid.username")
            else:
                value = candidate
    elif key == "welcome_message":
        if lower == "none":
            value = ""
        else:
            candidate = clean_text(raw, 501)
            if len(candidate) < 1 or len(candidate) > 500:
                error = t(lang, "admin.settings.invalid.welcome")
            else:
                value = candidate
    elif key == "admin_group_id":
        if lower == "none":
            value = None
        elif re.fullmatch(r"-\d{5,20}", raw):
            value = int(raw)
        else:
            error = t(lang, "admin.settings.invalid.group")
    elif key in {"telebirr_number", "cbe_birr_number", "bank_details"}:
        if lower == "none":
            value = ""
        else:
            candidate = clean_text(raw, 500)
            if len(candidate) < 2:
                error = t(lang, "admin.settings.invalid.details")
            else:
                value = candidate
    else:
        await state.clear()
        await message.answer(t(lang, "err.expired"))
        return
    if error:
        await message.answer(error, parse_mode="HTML", reply_markup=cancel_kb)
        return
    await set_setting(session, key, value)
    await session.flush()
    await state.clear()
    settings_map = await get_settings_map(session)
    text, markup = _screen(settings_map, lang, target, t(lang, "admin.settings.saved"))
    await message.bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=markup, disable_web_page_preview=True)

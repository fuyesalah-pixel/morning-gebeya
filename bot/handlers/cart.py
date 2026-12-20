"""Cart screen and persistent cart mutations."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup
from sqlalchemy.ext.asyncio import AsyncSession

from bot.i18n import t
from bot.keyboards.checkout import redirect_order_kb
from bot.keyboards.common import btn, kb
from bot.keyboards.customer import cart_clear_kb, cart_kb, cart_problem_kb
from bot.models import User
from bot.services import cart as cart_service
from bot.services.cart import CartError, CartView
from bot.services.orders import delivery_fee_for
from bot.services.settings import get_settings_map
from bot.texts import cart_notices_text, cart_problems_text, cart_text, product_name, variant_display
from bot.ui import answer, show
from bot.utils import esc, money, parse_callback_ints

router = Router(name="cart")

EMPTY_TEXT_KEY = "cart.empty_title"
EMPTY_HINT_KEY = "cart.empty_hint"


def empty_cart_markup(lang: str) -> InlineKeyboardMarkup:
    return kb([[btn(t(lang, "cart.btn.keep"), "ct:home"), btn(t(lang, "common.home"), "menu:home")]])


def empty_cart_text(lang: str, prefix: str | None = None) -> str:
    body = t(lang, EMPTY_TEXT_KEY) + "\n\n" + t(lang, EMPTY_HINT_KEY)
    return f"{prefix}\n\n{body}" if prefix else body


async def build_cart_screen(
    session: AsyncSession, user: User, lang: str, *, prefix: str | None = None
) -> tuple[str, InlineKeyboardMarkup]:
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    view = await cart_service.get_cart_view(session, user, approval)
    if view.is_empty:
        return empty_cart_text(lang, prefix), empty_cart_markup(lang)
    text = cart_text(view, lang)
    if prefix:
        text = f"{prefix}\n\n{text}"
    return text, cart_kb(lang, view)


def cart_error_text(lang: str, exc: CartError) -> str:
    if exc.code == "moq":
        return t(lang, "opt.limit.moq", moq=exc.context.get("min_qty", 1))
    if exc.code == "stock":
        return t(lang, "opt.limit.stock", available=exc.context.get("available", 0))
    if exc.code == "cart_full":
        return t(lang, "cart.cart_full", limit=exc.context.get("limit", 20))
    if exc.code == "item_missing":
        return t(lang, "err.expired")
    if exc.code == "invalid_quantity":
        return t(lang, "opt.limit.max", max=cart_service.MAX_QUANTITY)
    if exc.code in {"unavailable", "sold_out"}:
        return t(lang, f"product.error.{exc.code}")
    return t(lang, "err.generic")


async def render_cart_callback(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str, *, prefix: str | None = None
) -> None:
    text, markup = await build_cart_screen(session, user, lang, prefix=prefix)
    await show(callback, text, markup)


async def show_cart_problems(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, lines, *, prefix: str | None = None) -> None:
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    view = await cart_service.get_cart_view(session, user, approval)
    problems = [
        {
            "name_am": line.product.name_am,
            "name_en": line.product.name_en,
            "min_qty": line.min_qty,
            "quantity": line.quantity,
        }
        for line in lines
    ]
    text = ""
    if prefix:
        text = prefix + "\n\n"
    text += t(lang, "cart.problem_title") + "\n" + cart_problems_text(problems, lang) + "\n\n" + t(lang, "cart.problem.checkout_blocked")
    if not view.is_empty:
        text += "\n\n" + cart_text(view, lang)
    await show(callback, text, cart_problem_kb(lang))


@router.callback_query(F.data == "cart:view")
async def cart_view(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    await answer(callback)
    await render_cart_callback(callback, session, user, lang)


@router.callback_query(F.data.startswith("cart:inc:"))
async def cart_inc(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    values = parse_callback_ints(callback.data, "cart:inc:", 1)
    if values is None:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    item_id = values[0]
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    view = await cart_service.get_cart_view(session, user, approval)
    line = next((ln for ln in view.lines if ln.item_id == item_id), None)
    if line is None:
        await answer(callback, t(lang, "err.expired"), alert=True)
        await render_cart_callback(callback, session, user, lang)
        return
    target = line.quantity + 1
    if target < line.min_qty:
        target = line.min_qty
    try:
        await cart_service.update_cart_quantity(session, user, item_id, target, approval)
    except CartError as exc:
        await answer(callback, cart_error_text(lang, exc), alert=True)
        return
    await answer(callback)
    await render_cart_callback(callback, session, user, lang)


@router.callback_query(F.data.startswith("cart:dec:"))
async def cart_dec(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    values = parse_callback_ints(callback.data, "cart:dec:", 1)
    if values is None:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    item_id = values[0]
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    view = await cart_service.get_cart_view(session, user, approval)
    line = next((ln for ln in view.lines if ln.item_id == item_id), None)
    if line is None:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    target = line.quantity - 1
    if target < line.min_qty:
        if line.min_qty > 1:
            await answer(callback, t(lang, "opt.limit.moq", moq=line.min_qty), alert=True)
        else:
            await answer(callback, t(lang, "cart.min_one"), alert=True)
        return
    try:
        await cart_service.update_cart_quantity(session, user, item_id, target, approval)
    except CartError as exc:
        await answer(callback, cart_error_text(lang, exc), alert=True)
        return
    await answer(callback)
    await render_cart_callback(callback, session, user, lang)


@router.callback_query(F.data.startswith("cart:rem:"))
async def cart_remove(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    values = parse_callback_ints(callback.data, "cart:rem:", 1)
    if values is None:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    removed = await cart_service.remove_cart_item(session, user.telegram_id, values[0])
    await answer(callback, t(lang, "cart.removed") if removed else t(lang, "err.expired"))
    await render_cart_callback(callback, session, user, lang)


@router.callback_query(F.data == "cart:clear")
async def cart_clear(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    view = await cart_service.get_cart_view(session, user, approval)
    if view.is_empty:
        await answer(callback, t(lang, "cart.empty_title"))
        await render_cart_callback(callback, session, user, lang)
        return
    await answer(callback)
    await show(callback, t(lang, "cart.clear_confirm"), cart_clear_kb(lang))


@router.callback_query(F.data == "cart:clear:yes")
async def cart_clear_yes(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    await cart_service.clear_cart(session, user.telegram_id)
    await state.clear()
    await answer(callback)
    await render_cart_callback(callback, session, user, lang, prefix=t(lang, "cart.clear.done"))


@router.callback_query(F.data == "cart:checkout")
async def cart_checkout(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    await answer(callback)
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    view, notices = await cart_service.validate_and_fix_cart(session, user, approval)
    if notices:
        await state.clear()
        text = t(lang, "cart.changed_title") + "\n\n" + cart_notices_text(notices, lang)
        if view.is_empty:
            await show(callback, text + "\n\n" + empty_cart_text(lang), empty_cart_markup(lang))
        else:
            await show(callback, text + "\n\n" + cart_text(view, lang), cart_kb(lang, view))
        return
    if view.is_empty:
        await state.clear()
        await show(callback, empty_cart_text(lang), empty_cart_markup(lang))
        return
    if view.blocking_issues:
        await state.clear()
        await show_cart_problems(callback, session, user, lang, view.blocking_issues)
        return
    if settings_map.get("order_mode") == "redirect_to_agent":
        await state.clear()
        lines: list[str] = []
        for line in view.lines:
            lines.append(
                f"• {product_name(line.product, lang)} ({variant_display(line.variant, lang)}) × {line.quantity} — ETB {money(line.line_total)}"
            )
        address = "—"
        if user.saved_city and user.saved_address:
            address = f"{user.saved_city} — {user.saved_address}"
        prefill = t(
            lang,
            "co.cart_prefill",
            items="\n".join(lines),
            subtotal=money(view.subtotal),
            name=user.name or "—",
            phone=user.phone or "—",
            address=address,
        )
        from bot.handlers.helpers import agent_username, show_redirect

        if not agent_username(settings_map):
            await show_redirect(callback, lang, prefill, settings_map)
            return
        await show_redirect(callback, lang, prefill, settings_map)
        return
    from bot.handlers.checkout import begin_checkout

    await begin_checkout(callback, session, user, lang, state)

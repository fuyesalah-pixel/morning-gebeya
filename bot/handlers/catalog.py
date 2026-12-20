"""Customer catalog: categories, product lists, product cards, options, search."""

from __future__ import annotations

import logging
from decimal import Decimal

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, InputMediaPhoto, InputMediaVideo, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.i18n import t
from bot.keyboards.checkout import redirect_order_kb
from bot.keyboards.common import btn, kb, url_btn
from bot.keyboards.customer import (
    added_to_cart_kb,
    ask_agent_url,
    catalog_list_kb,
    categories_kb,
    empty_catalog_kb,
    filter_menu_kb,
    more_media_kb,
    option_values_kb,
    product_card_kb,
    quantity_kb,
    search_results_kb,
    subcategories_kb,
)
from bot.models import Product, User
from bot.services import catalog as catalog_service
from bot.services import cart as cart_service
from bot.services.pricing import (
    in_stock_variants,
    is_wholesale,
    min_quantity,
    product_has_choices,
    public_product_available,
    tier_texts,
    unit_price,
    variant_plain_label,
)
from bot.services.settings import get_settings_map
from bot.states import OptionsStates, SearchStates
from bot.texts import (
    buyer_notice,
    category_name,
    product_card_text,
    product_name,
    variant_display,
)
from bot.ui import answer, show
from bot.utils import clean_text, esc, money, parse_callback_ints, tier_price, truncate

logger = logging.getLogger(__name__)
router = Router(name="catalog")

SORT_CODES = {"newest": 0, "price_asc": 1}


def _sort_name(idx: int) -> str:
    return "price_asc" if idx == 1 else "newest"


def _filter_summary(lang: str, page_data, wholesale: bool) -> list[str]:
    lines: list[str] = []
    lines.append(t(lang, "catalog.filter.summary.stock_on" if page_data.in_stock else "catalog.filter.summary.stock_off"))
    lines.append(t(lang, f"catalog.filter.price_{page_data.price_bucket}"))
    if page_data.size_idx and page_data.sizes:
        lines.append(t(lang, "catalog.filter.summary.size", value=esc(page_data.sizes[page_data.size_idx - 1])))
    else:
        lines.append(t(lang, "catalog.filter.summary.size_any"))
    if page_data.color_idx and page_data.colors:
        lines.append(t(lang, "catalog.filter.summary.color", value=esc(page_data.colors[page_data.color_idx - 1])))
    else:
        lines.append(t(lang, "catalog.filter.summary.color_any"))
    return lines


# ---------------------------------------------------------------- render helpers


async def _show_categories(callback: CallbackQuery, session: AsyncSession, lang: str) -> None:
    categories = await catalog_service.list_top_categories(session)
    if not categories:
        await show(
            callback,
            t(lang, "catalog.no_categories"),
            kb([[btn(t(lang, "common.home"), "menu:home")]]),
        )
        return
    await show(callback, t(lang, "catalog.choose_category"), categories_kb(lang, categories))


async def _render_catalog(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    lang: str,
    cat_id: int,
    page: int,
    sort_idx: int,
    stock: int,
    price: int,
    size_idx: int,
    color_idx: int,
) -> None:
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    wholesale = is_wholesale(user, approval)
    page_data = await catalog_service.list_catalog_products(
        session,
        cat_id,
        page=page,
        sort=_sort_name(sort_idx),
        in_stock=bool(stock),
        price_bucket=price,
        size_idx=size_idx,
        color_idx=color_idx,
        wholesale=wholesale,
    )
    category = page_data.category
    if category is None or category.parent_id is None or not category.active or category.parent is None or not category.parent.active:
        await show(callback, t(lang, "catalog.unavailable"), kb([[btn(t(lang, "common.home"), "menu:home")], [btn(t(lang, "ct.browse"), "ct:home")]]))
        return

    title = t(
        lang,
        "catalog.title",
        category=esc(category_name(category, lang)),
        page_line=t(lang, "common.page", page=page_data.page, pages=page_data.pages),
        total=page_data.total,
    )
    notice = buyer_notice(user, approval, lang)
    if notice:
        title += "\n" + notice
    back_to_parent = f"ct:{category.parent_id}"
    if page_data.total == 0:
        await show(callback, title + "\n\n" + t(lang, "catalog.empty"), empty_catalog_kb(lang, back_to_parent))
        return
    await show(callback, title, catalog_list_kb(lang, page_data, wholesale, back_cb=back_to_parent))


async def _render_filter_menu(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    lang: str,
    cat_id: int,
    sort_idx: int,
    stock: int,
    price: int,
    size_idx: int,
    color_idx: int,
) -> None:
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    wholesale = is_wholesale(user, approval)
    page_data = await catalog_service.list_catalog_products(
        session, cat_id, page=1, sort=_sort_name(sort_idx), in_stock=bool(stock),
        price_bucket=price, size_idx=size_idx, color_idx=color_idx, wholesale=wholesale,
    )
    category = page_data.category
    if category is None or category.parent_id is None or not category.active:
        await show(callback, t(lang, "catalog.unavailable"), kb([[btn(t(lang, "common.home"), "menu:home")]]))
        return
    text = t(lang, "catalog.filter_title", category=esc(category_name(category, lang)))
    text += "\n\n" + "\n".join(_filter_summary(lang, page_data, wholesale))
    text += "\n\n" + t(lang, "catalog.filter.hint")
    await show(callback, text, filter_menu_kb(lang, page_data, wholesale=wholesale))


async def _render_product(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    lang: str,
    product_id: int,
    src: str,
) -> None:
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    wholesale = is_wholesale(user, approval)
    product = await catalog_service.get_product(session, product_id)
    if product is None or not public_product_available(product):
        await show(
            callback,
            t(lang, "catalog.unavailable"),
            kb([[btn(t(lang, "ct.browse"), "ct:home"), btn(t(lang, "common.home"), "menu:home")]]),
        )
        return
    media = product.media[0] if product.media else None
    can_order = (not product.sold_out_override) and bool(in_stock_variants(product))
    text = product_card_text(
        product, lang, wholesale=wholesale, approval_required=approval, user=user, compact=media is not None
    )
    markup = product_card_kb(
        lang,
        product,
        src=src,
        can_order=can_order,
        has_more_media=len(product.media) > 1,
    )
    if media is not None and media.type in {"photo", "video"}:
        await show(callback, text, markup, media_type=media.type, file_id=media.telegram_file_id)
    else:
        await show(callback, text, markup)


async def _render_search(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    lang: str,
    state: FSMContext,
    page: int,
    query: str | None = None,
) -> None:
    data = await state.get_data()
    q = query if query is not None else data.get("search_query")
    if not q:
        await answer(callback, t(lang, "search.expired"), alert=True)
        await state.set_state(SearchStates.waiting)
        await state.update_data(search_prompt_id=None, search_results_id=None)
        await show(callback, t(lang, "search.prompt"), kb([[btn(t(lang, "common.cancel"), "menu:home")]]))
        return
    settings_map = await get_settings_map(session)
    wholesale = is_wholesale(user, bool(settings_map.get("trader_approval_required", True)))
    result = await catalog_service.search_products(session, q, page=page, wholesale=wholesale)
    if result.total == 0:
        text = t(lang, "search.none", query=esc(truncate(q, 60)))
    else:
        text = t(
            lang,
            "search.results",
            query=esc(truncate(q, 40)),
            page_line=t(lang, "common.page", page=result.page, pages=result.pages),
            total=result.total,
        )
    await state.update_data(search_results_id=callback.message.message_id)
    await show(callback, text, search_results_kb(lang, result, result.products))


async def _added_text(lang: str, product: Product, variant, quantity: int, line_total: Decimal, cart_count: int) -> str:
    option_line = ""
    if variant is not None and (variant.size or variant.color):
        option_line = variant_display(variant, lang) + " · "
    return t(
        lang,
        "cart.added_title",
        name=esc(product_name(product, lang)),
        option_line=esc(option_line),
        qty=quantity,
        line_total=money(line_total),
        cart_count=cart_count,
    )


async def _finish_add(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    lang: str,
    state: FSMContext,
    product: Product,
    variant,
    quantity: int,
    *,
    buy_now: bool,
) -> None:
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    wholesale = is_wholesale(user, approval)
    try:
        await cart_service.add_to_cart(session, user, product.id, variant.id, quantity, approval)
    except cart_service.CartError as exc:
        await answer(callback, _cart_error_text(lang, exc), alert=True)
        return
    await answer(callback)
    price = unit_price(product, wholesale, quantity)
    line_total = (price * quantity).quantize(Decimal("0.01"))
    view = await cart_service.get_cart_view(session, user, approval)
    await state.clear()
    if buy_now:
        from bot.handlers.checkout import begin_checkout

        await begin_checkout(callback, session, user, lang, state)
        return
    await show(
        callback,
        _added_text(lang, product, variant, quantity, line_total, view.item_count),
        added_to_cart_kb(lang),
    )


def _cart_error_text(lang: str, exc: cart_service.CartError) -> str:
    if exc.code == "moq":
        return t(lang, "opt.limit.moq", moq=exc.context.get("min_qty", 1))
    if exc.code == "stock":
        return t(lang, "opt.limit.stock", available=exc.context.get("available", 0))
    if exc.code == "cart_full":
        return t(lang, "cart.cart_full", limit=exc.context.get("limit", 20))
    if exc.code == "invalid_quantity":
        return t(lang, "opt.limit.max", max=cart_service.MAX_QUANTITY)
    return t(lang, f"product.error.{exc.code}") if exc.code in {"unavailable", "sold_out"} else t(lang, "opt.unavailable")


# ---------------------------------------------------------------- options flow


async def _open_options(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    lang: str,
    state: FSMContext,
    product: Product,
    src: str,
    *,
    buy_now: bool,
) -> None:
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    wholesale = is_wholesale(user, approval)
    variants = in_stock_variants(product)
    if not variants:
        await answer(callback, t(lang, "product.unavailable"), alert=True)
        return
    sizes = sorted({v.size for v in variants if v.size})
    colors = sorted({v.color for v in variants if v.color})
    await state.set_state(OptionsStates.choosing)
    await state.update_data(
        opt_product_id=product.id,
        opt_src=src,
        opt_buy_now=buy_now,
        opt_size=None,
        opt_color=None,
        opt_variant_id=None,
        opt_qty=None,
        opt_sizes=sizes,
        opt_colors=colors,
        opt_wholesale=wholesale,
    )
    progress = t(lang, "opt.progress_options")
    if sizes:
        title = t(lang, "opt.size_title", name=esc(product_name(product, lang)), progress=progress)
        await show(callback, title, option_values_kb(lang, "size", sizes, f"pback:{src}"))
    elif colors:
        title = t(lang, "opt.color_title", name=esc(product_name(product, lang)), progress=progress)
        await show(callback, title, option_values_kb(lang, "color", colors, f"pback:{src}"))
    else:
        await state.update_data(opt_variant_id=variants[0].id)
        await _show_quantity(callback, session, user, lang, state, product)


def _option_line(lang: str, data: dict) -> str:
    parts: list[str] = []
    if data.get("opt_size"):
        parts.append(f"{t(lang, 'common.size')}: {data['opt_size']}")
    if data.get("opt_color"):
        parts.append(f"{t(lang, 'common.color')}: {data['opt_color']}")
    return " · ".join(parts) if parts else t(lang, "common.default_variant")


async def _show_quantity(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    lang: str,
    state: FSMContext,
    product: Product | None = None,
) -> None:
    data = await state.get_data()
    product_id = data.get("opt_product_id")
    variant_id = data.get("opt_variant_id")
    src = data.get("opt_src") or ""
    if not product_id or not variant_id:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    if product is None:
        product = await catalog_service.get_product(session, int(product_id))
    if product is None or not public_product_available(product) or product.sold_out_override:
        await state.clear()
        await show(callback, t(lang, "product.unavailable"), kb([[btn(t(lang, "common.home"), "menu:home")]]))
        return
    variant = next((v for v in product.variants if v.id == int(variant_id)), None)
    if variant is None or variant.stock <= 0:
        await answer(callback, t(lang, "opt.unavailable"), alert=True)
        return
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    wholesale = is_wholesale(user, approval)
    min_qty = min_quantity(product, wholesale)
    stock = variant.stock
    if stock < min_qty:
        text = t(lang, "opt.below_moq_stock", name=esc(product_name(product, lang)), available=stock, moq=min_qty)
        await show(callback, text, kb([[btn(t(lang, "common.back"), f"pback:{src}")]]))
        return

    qty = data.get("opt_qty")
    if not isinstance(qty, int) or qty < min_qty:
        qty = min_qty
    qty = min(qty, stock)
    await state.update_data(opt_qty=qty)

    price = unit_price(product, wholesale, qty)
    total = (price * qty).quantize(Decimal("0.01"))
    text = t(
        lang,
        "opt.qty_title",
        name=esc(product_name(product, lang)),
        options_line=esc(_option_line(lang, data)),
        price_line=t(lang, "opt.price_line", price=money(price)),
        moq_line=t(lang, "opt.moq_line", moq=min_qty) if min_qty > 1 else "",
        qty_line=t(lang, "opt.qty_line", qty=qty, total=money(total)),
    )
    quick: list[int] = []
    if min_qty > 1:
        quick.append(min_qty)
    quick.append(12)
    for tier_min, _tier_price in tier_texts(product):
        if tier_min > 1:
            quick.append(tier_min)
    quick = sorted({v for v in quick if v <= stock})
    markup = quantity_kb(
        lang, quantity=qty, stock=stock, min_qty=min_qty, quick_values=quick,
        moq_value=min_qty if wholesale and min_qty > 1 else None,
    )
    await show(callback, text, markup)


# ---------------------------------------------------------------- message handlers


@router.message(SearchStates.waiting, F.text, ~F.text.startswith("/"))
async def search_input(message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str) -> None:
    query = clean_text(message.text, 400)
    if not query:
        await message.answer(t(lang, "search.empty_query"))
        return
    if len(query) > 100:
        await message.answer(t(lang, "search.too_long"))
        return
    data = await state.get_data()
    bot = message.bot
    for key in ("search_prompt_id", "search_results_id"):
        old_id = data.get(key)
        if old_id:
            try:
                await bot.delete_message(message.chat.id, int(old_id))
            except Exception:  # noqa: BLE001 - deleting stale prompts is best-effort
                pass
    settings_map = await get_settings_map(session)
    wholesale = is_wholesale(user, bool(settings_map.get("trader_approval_required", True)))
    result = await catalog_service.search_products(session, query, page=1, wholesale=wholesale)
    if result.total == 0:
        text = t(lang, "search.none", query=esc(truncate(query, 60)))
    else:
        text = t(
            lang,
            "search.results",
            query=esc(truncate(query, 40)),
            page_line=t(lang, "common.page", page=result.page, pages=result.pages),
            total=result.total,
        )
    sent = await bot.send_message(
        message.chat.id, text, parse_mode="HTML", reply_markup=search_results_kb(lang, result, result.products),
        disable_web_page_preview=True,
    )
    await state.set_state(None)
    await state.update_data(search_query=query, search_prompt_id=None, search_results_id=sent.message_id)


@router.message(OptionsStates.choosing, F.text, ~F.text.startswith("/"))
async def options_text(message: Message, state: FSMContext, lang: str) -> None:
    await message.answer(t(lang, "co.use_buttons"))


# ---------------------------------------------------------------- callback handlers


@router.callback_query(F.data == "ct:home")
async def categories_home(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext) -> None:
    await answer(callback)
    await state.set_state(None)
    await _show_categories(callback, session, lang)


@router.callback_query(F.data.startswith("ct:"))
async def category_open(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    raw = callback.data[len("ct:"):]
    if not raw.isdigit():
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    category = await catalog_service.get_category(session, int(raw))
    if category is None or not category.active:
        await answer(callback, t(lang, "catalog.unavailable"), alert=True)
        return
    await answer(callback)
    if category.parent_id is None:
        subs = await catalog_service.list_subcategories(session, category.id)
        text = t(lang, "catalog.choose_subcategory", category=esc(category_name(category, lang)))
        if not subs:
            text += "\n\n" + t(lang, "catalog.empty")
            await show(callback, text, kb([[btn(t(lang, "ct.browse"), "ct:home"), btn(t(lang, "common.home"), "menu:home")]]))
            return
        await show(callback, text, subcategories_kb(lang, subs))
        return
    if category.parent is None or not category.parent.active:
        await show(callback, t(lang, "catalog.unavailable"), kb([[btn(t(lang, "ct.browse"), "ct:home"), btn(t(lang, "common.home"), "menu:home")]]))
        return
    await _render_catalog(callback, session, user, lang, category.id, 1, 0, 0, 0, 0, 0)


@router.callback_query(F.data.startswith("cl:"))
async def catalog_list(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    values = parse_callback_ints(callback.data, "cl:", 7)
    if values is None:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    await answer(callback)
    await _render_catalog(callback, session, user, lang, *values)


@router.callback_query(F.data.startswith("fm:"))
async def filter_menu(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    values = parse_callback_ints(callback.data, "fm:", 6)
    if values is None:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    await answer(callback)
    await _render_filter_menu(callback, session, user, lang, *values)


@router.callback_query(F.data.startswith("fs:"))
async def filter_set(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    parts = callback.data.split(":")
    # fs : field : value : cat : sort : stock : price : size : color
    if len(parts) != 9:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    field = parts[1]
    try:
        value = int(parts[2])
        cat_id, sort_idx, stock, price, size_idx, color_idx = (int(p) for p in parts[3:])
    except ValueError:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    sort_idx = 1 if sort_idx == 1 else 0
    if field == "clear":
        stock, price, size_idx, color_idx = 0, 0, 0, 0
    elif field == "stock":
        stock = 1 if value else 0
    elif field == "price":
        price = value % 4
    elif field == "size":
        size_idx = max(0, value)
    elif field == "color":
        color_idx = max(0, value)
    await answer(callback)
    await _render_filter_menu(callback, session, user, lang, cat_id, sort_idx, stock, price, size_idx, color_idx)


@router.callback_query(F.data.startswith("pback:"))
async def product_back(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    src = callback.data[len("pback:"):]
    await answer(callback)
    if src.startswith("cl:"):
        await state.clear()
        values = parse_callback_ints(src, "cl:", 7)
        if values is None:
            await _show_categories(callback, session, lang)
            return
        await _render_catalog(callback, session, user, lang, *values)
    elif src.startswith("sr:"):
        raw = src[len("sr:"):]
        if raw.isdigit():
            await _render_search(callback, session, user, lang, state, int(raw))
        else:
            await state.clear()
            await _show_categories(callback, session, lang)
    else:
        await state.clear()
        await _show_categories(callback, session, lang)


@router.callback_query(F.data == "menu:search")
async def search_start(callback: CallbackQuery, lang: str, state: FSMContext) -> None:
    await answer(callback)
    await state.clear()
    await state.set_state(SearchStates.waiting)
    await state.update_data(search_query=None, search_prompt_id=callback.message.message_id, search_results_id=None)
    await show(callback, t(lang, "search.prompt"), kb([[btn(t(lang, "common.cancel"), "menu:home")]]))


@router.callback_query(F.data.startswith("sres:"))
async def search_page(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    raw = callback.data[len("sres:"):]
    if not raw.isdigit():
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    await answer(callback)
    await _render_search(callback, session, user, lang, state, int(raw))


@router.callback_query(F.data.startswith("pview:"))
async def product_view(callback: CallbackQuery, session: AsyncSession, user: User, lang: str) -> None:
    _prefix, sep, rest = callback.data.partition(":")
    if not sep:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    pid_raw, sep2, src = rest.partition(":")
    if not sep2 or not pid_raw.isdigit():
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    await answer(callback)
    await _render_product(callback, session, user, lang, int(pid_raw), src)


@router.callback_query(F.data.startswith("padd:") | F.data.startswith("pnow:"))
async def product_add_or_buy(callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    is_now = callback.data.startswith("pnow:")
    prefix = "pnow:" if is_now else "padd:"
    rest = callback.data[len(prefix):]
    pid_raw, sep, src = rest.partition(":")
    if not sep or not pid_raw.isdigit():
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    product = await catalog_service.get_product(session, int(pid_raw))
    if product is None or not public_product_available(product) or product.sold_out_override:
        await answer(callback, t(lang, "product.unavailable"), alert=True)
        return
    variants = in_stock_variants(product)
    if not variants:
        await answer(callback, t(lang, "product.unavailable"), alert=True)
        return
    settings_map = await get_settings_map(session)
    approval = bool(settings_map.get("trader_approval_required", True))
    wholesale = is_wholesale(user, approval)
    order_mode = settings_map.get("order_mode", "in_bot")

    if is_now and order_mode == "redirect_to_agent" and not product_has_choices(product):
        variant = variants[0]
        qty = min_quantity(product, wholesale)
        price = unit_price(product, wholesale, qty)
        from bot.handlers.helpers import agent_username, show_redirect

        prefill = t(
            lang, "co.order_now_prefill", name=product_name(product, lang), code=product.code,
            options=variant_display(variant, lang), qty=qty, price=money(price * qty),
        )
        await answer(callback)
        if not agent_username(settings_map):
            await show_redirect(callback, lang, prefill, settings_map)
            return
        await state.clear()
        await show_redirect(callback, lang, prefill, settings_map)
        return

    if product_has_choices(product) or (is_now and order_mode == "redirect_to_agent"):
        await answer(callback)
        await _open_options(callback, session, user, lang, state, product, src, buy_now=is_now)
        return

    variant = variants[0]
    qty = min_quantity(product, wholesale)
    await _finish_add(callback, session, user, lang, state, product, variant, qty, buy_now=is_now)


@router.callback_query(F.data.startswith("ask:"))
async def ask_question(callback: CallbackQuery, session: AsyncSession, lang: str) -> None:
    code = callback.data[len("ask:"):]
    product = (await session.scalars(select(Product).where(Product.code == code))).first()
    if product is None:
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    settings_map = await get_settings_map(session)
    username = str(settings_map.get("sales_agent_username") or "").strip().lstrip("@")
    name = product_name(product, lang)
    await answer(callback)
    markup: InlineKeyboardMarkup | None
    if username:
        prefill = t(lang, "product.prefill_message", name=name, code=product.code)
        markup = kb([[url_btn(t(lang, "ask.btn.agent"), ask_agent_url(username, prefill))]])
        text = t(lang, "ask.message", name=esc(name), code=esc(product.code))
    else:
        markup = None
        text = t(lang, "ask.no_agent", code=esc(product.code))
    try:
        await callback.bot.send_message(callback.message.chat.id, text, parse_mode="HTML", reply_markup=markup, disable_web_page_preview=True)
    except Exception:  # noqa: BLE001
        logger.exception("Could not send ask-agent message")


@router.callback_query(F.data.startswith("pm:"))
async def product_more_media(callback: CallbackQuery, session: AsyncSession, lang: str) -> None:
    rest = callback.data[len("pm:"):]
    pid_raw, sep, src = rest.partition(":")
    if not sep or not pid_raw.isdigit():
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    product = await catalog_service.get_product(session, int(pid_raw))
    if product is None or len(product.media) <= 1:
        await answer(callback, t(lang, "product.no_more_media"), alert=True)
        return
    await answer(callback)
    remaining = [m for m in product.media[1:] if m.type in {"photo", "video"}][:10]
    if not remaining:
        return
    bot = callback.bot
    chat_id = callback.message.chat.id
    try:
        if len(remaining) == 1:
            only = remaining[0]
            if only.type == "photo":
                await bot.send_photo(chat_id, only.telegram_file_id)
            else:
                await bot.send_video(chat_id, only.telegram_file_id)
        else:
            media_group = [
                InputMediaPhoto(media=m.telegram_file_id) if m.type == "photo" else InputMediaVideo(media=m.telegram_file_id)
                for m in remaining
            ]
            await bot.send_media_group(chat_id, media_group)
    except Exception:  # noqa: BLE001 - bad/old file_id should not crash the bot
        logger.exception("Could not send extra product media")
        await bot.send_message(chat_id, t(lang, "product.media_failed"))
        return
    await bot.send_message(
        chat_id,
        t(lang, "product.more_media_caption", name=esc(product_name(product, lang)), code=esc(product.code)),
        parse_mode="HTML",
        reply_markup=more_media_kb(lang, product.id, src),
    )


async def _opt_context(session: AsyncSession, user: User, state: FSMContext):
    data = await state.get_data()
    pid = data.get("opt_product_id")
    vid = data.get("opt_variant_id")
    if not pid or not vid:
        return data, None, None, 1, False
    product = await catalog_service.get_product(session, int(pid))
    if product is None:
        return data, None, None, 1, False
    variant = next((v for v in product.variants if v.id == int(vid)), None)
    settings_map = await get_settings_map(session)
    wholesale = is_wholesale(user, bool(settings_map.get("trader_approval_required", True)))
    min_qty = min_quantity(product, wholesale) if variant is not None else 1
    return data, product, variant, min_qty, wholesale


@router.callback_query(F.data.startswith("opt:size:"))
async def option_size(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext
) -> None:
    parts = callback.data.split(":")
    data = await state.get_data()
    sizes = data.get("opt_sizes") or []
    src = data.get("opt_src") or ""
    if len(parts) < 3 or not parts[2].isdigit() or not data.get("opt_product_id"):
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    idx = int(parts[2])
    if idx >= len(sizes):
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    size = sizes[idx]
    product = await catalog_service.get_product(session, int(data["opt_product_id"]))
    if product is None or not public_product_available(product) or product.sold_out_override:
        await state.clear()
        await answer(callback, t(lang, "product.unavailable"), alert=True)
        return
    matching = [v for v in in_stock_variants(product) if v.size == size]
    if not matching:
        await answer(callback, t(lang, "opt.unavailable"), alert=True)
        return
    await state.update_data(opt_size=size, opt_color=None, opt_variant_id=None, opt_qty=None)
    colors = sorted({v.color for v in matching if v.color})
    if colors:
        await state.update_data(opt_colors=colors)
        await answer(callback)
        title = t(
            lang, "opt.color_title", name=esc(product_name(product, lang)), progress=t(lang, "opt.progress_options")
        )
        await show(callback, title, option_values_kb(lang, "color", colors, f"pback:{src}"))
        return
    await state.update_data(opt_variant_id=matching[0].id)
    await answer(callback)
    await _show_quantity(callback, session, user, lang, state, product)


@router.callback_query(F.data.startswith("opt:color:"))
async def option_color(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext
) -> None:
    parts = callback.data.split(":")
    data = await state.get_data()
    colors = data.get("opt_colors") or []
    if len(parts) < 3 or not parts[2].isdigit() or not data.get("opt_product_id"):
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    idx = int(parts[2])
    if idx >= len(colors):
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    color = colors[idx]
    product = await catalog_service.get_product(session, int(data["opt_product_id"]))
    if product is None or not public_product_available(product) or product.sold_out_override:
        await state.clear()
        await answer(callback, t(lang, "product.unavailable"), alert=True)
        return
    selected_size = data.get("opt_size")
    variants = in_stock_variants(product)
    matching = [
        v for v in variants
        if v.color == color and (selected_size is None or v.size == selected_size)
    ]
    if not matching:
        await answer(callback, t(lang, "opt.unavailable"), alert=True)
        return
    await state.update_data(opt_color=color, opt_variant_id=matching[0].id, opt_qty=None)
    await answer(callback)
    await _show_quantity(callback, session, user, lang, state, product)


@router.callback_query(F.data.startswith("opt:qty:"))
async def option_qty(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext
) -> None:
    parts = callback.data.split(":")
    if len(parts) < 4:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    action = parts[2]
    if action in {"add", "buy"}:
        await state.update_data(opt_buy_now=(action == "buy"))
        await _confirm_add(callback, session, user, lang, state)
        return
    data, product, variant, min_qty, wholesale = await _opt_context(session, user, state)
    if product is None or variant is None:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    current = data.get("opt_qty")
    if not isinstance(current, int) or current < min_qty:
        current = min_qty
    stock = max(0, int(variant.stock))
    if action == "minus":
        target = current - 1
        if target < min_qty:
            if min_qty > 1:
                await answer(callback, t(lang, "opt.limit.moq", moq=min_qty), alert=True)
            else:
                await answer(callback)
            return
    elif action == "plus":
        target = current + 1
        if target > stock:
            await answer(callback, t(lang, "opt.limit.stock", available=stock), alert=True)
            return
        if target > cart_service.MAX_QUANTITY:
            await answer(callback, t(lang, "opt.limit.max", max=cart_service.MAX_QUANTITY), alert=True)
            return
    elif action == "set":
        if not parts[3].isdigit():
            await answer(callback, t(lang, "err.expired"), alert=True)
            return
        target = int(parts[3])
        if target < min_qty:
            await answer(callback, t(lang, "opt.limit.moq", moq=min_qty), alert=True)
            return
        if target > stock:
            await answer(callback, t(lang, "opt.limit.stock", available=stock), alert=True)
            return
        if target > cart_service.MAX_QUANTITY:
            await answer(callback, t(lang, "opt.limit.max", max=cart_service.MAX_QUANTITY), alert=True)
            return
    else:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    await state.update_data(opt_qty=target)
    await answer(callback)
    await _show_quantity(callback, session, user, lang, state, product)


async def _confirm_add(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext
) -> None:
    data, product, variant, min_qty, wholesale = await _opt_context(session, user, state)
    if product is None or variant is None:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    qty = data.get("opt_qty")
    if not isinstance(qty, int) or qty < min_qty:
        qty = min_qty
    if product.sold_out_override or not public_product_available(product) or variant.stock <= 0:
        await answer(callback, t(lang, "product.unavailable"), alert=True)
        return
    if qty > variant.stock:
        await answer(callback, t(lang, "opt.limit.stock", available=variant.stock), alert=True)
        return
    settings_map = await get_settings_map(session)
    if settings_map.get("order_mode") == "redirect_to_agent":
        price = unit_price(product, wholesale, qty)
        prefill = t(
            lang, "co.order_now_prefill", name=product_name(product, lang), code=product.code,
            options=_option_line(lang, data), qty=qty, price=money(price * qty),
        )
        await answer(callback)
        await state.clear()
        from bot.handlers.helpers import show_redirect

        await show_redirect(callback, lang, prefill, settings_map)
        return
    await _finish_add(
        callback, session, user, lang, state, product, variant, qty, buy_now=bool(data.get("opt_buy_now"))
    )


@router.callback_query(F.data.startswith("opt:back"))
async def option_back(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str, state: FSMContext
) -> None:
    data = await state.get_data()
    pid = data.get("opt_product_id")
    src = data.get("opt_src") or ""
    await state.clear()
    await answer(callback)
    if pid:
        await _render_product(callback, session, user, lang, int(pid), src)
    else:
        await _show_categories(callback, session, lang)

"""Admin product management: paginated list, add-product wizard and edit/delete."""

from __future__ import annotations

import logging
from decimal import Decimal

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.constants import (
    ADMIN_PAGE_SIZE,
    MAX_MEDIA_PER_PRODUCT,
    MAX_VARIANTS_PER_PRODUCT,
)
from bot.handlers.admin.common import IsAdmin, ensure_owner, show_admin_home
from bot.i18n import t
from bot.keyboards.admin import (
    admin_delete_confirm_kb,
    admin_media_clear_confirm_kb,
    admin_media_kb,
    admin_media_prompt_kb,
    admin_product_detail_kb,
    admin_products_kb,
    admin_stock_kb,
    ap_category_kb,
    ap_media_kb,
    ap_preview_kb,
    ap_published_kb,
    ap_skip_kb,
    ap_subcategory_kb,
    product_status_summary,
)
from bot.keyboards.common import btn, kb
from bot.models import Product
from bot.services import catalog as catalog_service
from bot.services.catalog import ProductInput
from bot.services.pricing import total_stock, variant_plain_label
from bot.states import AddProductStates, EditProductStates
from bot.texts import category_name, product_name
from bot.ui import answer, show
from bot.utils import clean_text, esc, money, parse_int, parse_money, truncate

logger = logging.getLogger(__name__)
router = Router(name="admin_products")

ADD_TOTAL = 9
LOW_STOCK_DEFAULT = 5


def _threshold(app_settings) -> int:
    return int(getattr(app_settings, "low_stock_threshold", LOW_STOCK_DEFAULT) or LOW_STOCK_DEFAULT)


def _progress(lang: str, step: int, total: int = ADD_TOTAL) -> str:
    return t(lang, "co.progress", step=step, total=total)


def _add_text(lang: str, step: int, body: str) -> str:
    return t(lang, "ap.title", progress=_progress(lang, step), body=body)


def _cancel_only_kb(lang: str) -> object:
    return kb([[btn(t(lang, "common.cancel"), "ap:cancel")]])


def _ep_cancel_kb(lang: str, product_id: int) -> object:
    return kb([[btn(t(lang, "common.cancel"), f"ep:cancel:{product_id}")]])


# ---------------------------------------------------------------- list & detail helpers


def _panel_text(product: Product, lang: str, low_stock_threshold: int = LOW_STOCK_DEFAULT, notice: str | None = None) -> str:
    category = product.category
    cat_label = category_name(category, lang) if category is not None else "â€”"
    text = t(
        lang,
        "admin.product.detail",
        name=esc(product_name(product, lang)),
        code=esc(product.code),
        category=esc(cat_label),
        retail=money(product.retail_price),
        wholesale=money(product.wholesale_price),
        moq=product.moq,
        stock=total_stock(product),
        stock_status=product_status_summary(product, lang, low_stock_threshold),
        visibility=t(lang, "admin.product.visible" if product.active else "admin.product.hidden"),
        sold_out=t(lang, "admin.product.yes" if product.sold_out_override else "admin.product.no"),
        brand=esc(product.brand or "â€”"),
        media_count=len(product.media),
        description=esc(truncate(product.description or "â€”", 300)),
    )
    return (notice + "\n\n" + text) if notice else text


async def _send_panel_message(bot, chat_id: int, product: Product, lang: str, threshold: int, notice: str | None = None) -> None:
    await bot.send_message(
        chat_id, _panel_text(product, lang, threshold, notice), parse_mode="HTML",
        reply_markup=admin_product_detail_kb(lang, product), disable_web_page_preview=True,
    )


@router.callback_query(F.data.startswith("adm:products:"), IsAdmin())
async def products_list(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin, app_settings=None
) -> None:
    raw = callback.data.rsplit(":", 1)[-1]
    page = int(raw) if raw.isdigit() else 1
    products, page, pages, total = await catalog_service.list_products_admin(session, page, ADMIN_PAGE_SIZE)
    await state.clear()
    await answer(callback)
    if not products:
        await show(
            callback,
            t(lang, "admin.products.empty"),
            kb([[btn(t(lang, "admin.products.btn.add"), "ap:start"), btn(t(lang, "admin.btn.home"), "adm:home")]]),
        )
        return
    text = t(
        lang,
        "admin.products.title",
        page_line=t(lang, "common.page", page=page, pages=pages),
        total=total,
    )
    await show(callback, text, admin_products_kb(lang, products, page, pages))


@router.callback_query(F.data.startswith("adm:prod:"), IsAdmin())
async def product_detail_callback(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin, app_settings=None
) -> None:
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit():
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    product = await catalog_service.get_product(session, int(raw))
    if product is None:
        await answer(callback, t(lang, "err.not_found"), alert=True)
        return
    await state.clear()
    await answer(callback)
    await show(callback, _panel_text(product, lang, _threshold(app_settings)), admin_product_detail_kb(lang, product))


# ---------------------------------------------------------------- add-product wizard: callbacks


async def _delete_quietly(bot, chat_id: int, message_id: int | None) -> None:
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id, int(message_id))
    except Exception:  # noqa: BLE001 - stale prompt cleanup is best effort
        pass


def _optional(value: str) -> str | None:
    stripped = value.strip()
    return None if stripped in {"-", "â€”", "none", "N/A"} else stripped


def _split_fields(raw: str, expected: int, limits: list[int]) -> list[str] | None:
    normalized = (raw or "").replace("｜", "|").strip()
    if "|" in normalized:
        parts = normalized.split("|")
    else:
        parts = [line for line in normalized.splitlines() if line.strip()]
        if len(parts) != expected:
            comma_parts = [p for p in normalized.split(",") if p.strip()]
            space_parts = normalized.split()
            if len(comma_parts) == expected:
                parts = comma_parts
            elif len(space_parts) == expected:
                parts = space_parts
    if len(parts) != expected:
        return None
    result: list[str] = []
    for part, limit in zip(parts, limits):
        value = clean_text(part, limit)
        if not value:
            return None
        result.append(value)
    return result


def _current_line(lang: str, data: dict, keys: tuple[str, ...]) -> str:
    values = [str(data[key]) for key in keys if data.get(key) not in (None, "")]
    return t(lang, "ap.current", values=esc(" | ".join(values))) if values else ""


def _prompt_text(
    lang: str, step: int, key: str, data: dict, *, current: tuple[str, ...] = (), **kwargs
) -> str:
    body = t(lang, key, **kwargs)
    line = _current_line(lang, data, current)
    if line:
        body += "\n\n" + line
    return _add_text(lang, step, body)


def _step_kb(lang: str) -> object:
    return kb([[btn(t(lang, "common.back"), "ap:back"), btn(t(lang, "common.cancel"), "ap:cancel")]])


async def _show_step(callback: CallbackQuery, state: FSMContext, text: str, markup: object) -> None:
    sent = await show(callback, text, markup)
    if sent is not None:
        await state.update_data(ap_prompt_id=sent.message_id)


async def _send_prompt(bot, chat_id: int, state: FSMContext, text: str, markup: object) -> None:
    data = await state.get_data()
    await _delete_quietly(bot, chat_id, data.get("ap_prompt_id"))
    sent = await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=markup)
    await state.update_data(ap_prompt_id=sent.message_id)


async def _show_category_step(callback: CallbackQuery, session: AsyncSession, state: FSMContext, lang: str) -> None:
    categories = await catalog_service.list_top_categories(session, include_inactive=True)
    await state.set_state(AddProductStates.category)
    if not categories:
        await _show_step(
            callback,
            state,
            _add_text(lang, 1, t(lang, "admin.ap.no_categories")),
            kb([[btn(t(lang, "admin.btn.categories"), "ac:home"), btn(t(lang, "common.cancel"), "ap:cancel")]]),
        )
        return
    await _show_step(callback, state, _add_text(lang, 1, t(lang, "ap.choose_category")), ap_category_kb(lang, categories))


async def _show_subcategory_step(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext, lang: str, parent_id: int | None = None
) -> None:
    data = await state.get_data()
    parent_id = parent_id or int(data.get("ap_category_id") or 0)
    subs = await catalog_service.list_subcategories(session, parent_id, include_inactive=True)
    await state.set_state(AddProductStates.subcategory)
    if not subs:
        await _show_step(callback, state, _add_text(lang, 2, t(lang, "ap.no_sub")), _step_kb(lang))
        return
    await _show_step(callback, state, _add_text(lang, 2, t(lang, "ap.choose_sub")), ap_subcategory_kb(lang, parent_id, subs))


async def _show_names_step(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    data = await state.get_data()
    await state.set_state(AddProductStates.names)
    await _show_step(
        callback, state, _prompt_text(lang, 3, "ap.names", data, current=("ap_name_am", "ap_name_en")), _step_kb(lang)
    )


async def _show_media_step(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    data = await state.get_data()
    await state.set_state(AddProductStates.media)
    body = t(lang, "ap.media")
    if data.get("ap_media"):
        body += "\n\n" + t(lang, "media.received", count=len(data["ap_media"]))
    await _show_step(callback, state, _add_text(lang, 4, body), ap_media_kb(lang))


async def _show_details_step(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    data = await state.get_data()
    await state.set_state(AddProductStates.details)
    await _show_step(
        callback,
        state,
        _prompt_text(lang, 5, "ap.details", data, current=("ap_description", "ap_brand")),
        _step_kb(lang),
    )


async def _show_options_step(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    data = await state.get_data()
    await state.set_state(AddProductStates.options)
    current = ()
    if data.get("ap_sizes") or data.get("ap_colors"):
        current = ("ap_sizes", "ap_colors")
        data = {**data, "ap_sizes": ", ".join(data.get("ap_sizes") or []), "ap_colors": ", ".join(data.get("ap_colors") or [])}
    await _show_step(callback, state, _prompt_text(lang, 6, "ap.options", data, current=current), ap_skip_kb(lang, "ap:skip_options"))


async def _show_pricing_step(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    data = await state.get_data()
    await state.set_state(AddProductStates.pricing)
    await _show_step(
        callback,
        state,
        _prompt_text(lang, 7, "ap.pricing", data, retail=data.get("ap_retail", "0"), current=("ap_retail", "ap_wholesale", "ap_moq")),
        _step_kb(lang),
    )


async def _show_stock_step(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    data = await state.get_data()
    await state.set_state(AddProductStates.stock)
    await _show_step(callback, state, _prompt_text(lang, 8, "ap.stock", data, current=("ap_stock",)), _step_kb(lang))


@router.callback_query(F.data == "ap:start", IsAdmin())
async def ap_start(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    await state.clear()
    await state.update_data(ap_media=[], ap_sizes=[], ap_colors=[], ap_brand=None, ap_prompt_id=None)
    await answer(callback)
    await _show_category_step(callback, session, state, lang)


@router.callback_query(F.data.startswith("ap:cat:"), IsAdmin())
async def ap_category(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    raw = callback.data.rsplit(":", 1)[-1]
    category = await catalog_service.get_category(session, int(raw)) if raw.isdigit() else None
    if category is None or category.parent_id is not None or not category.active:
        await answer(callback, t(lang, "ap.publish_category_error"), alert=True)
        return
    await state.update_data(ap_category_id=category.id, ap_subcategory_id=None)
    await answer(callback)
    await _show_subcategory_step(callback, session, state, lang, category.id)


@router.callback_query(F.data.startswith("ap:sub:"), IsAdmin())
async def ap_subcategory(callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin) -> None:
    raw = callback.data.rsplit(":", 1)[-1]
    data = await state.get_data()
    sub_id = int(raw) if raw.isdigit() else 0
    sub = await catalog_service.get_category(session, sub_id) if sub_id else None
    if (
        not data.get("ap_category_id") or sub is None
        or sub.parent_id != int(data["ap_category_id"]) or not sub.active
    ):
        await answer(callback, t(lang, "ap.publish_category_error"), alert=True)
        return
    await state.update_data(ap_subcategory_id=sub_id)
    await answer(callback)
    await _show_names_step(callback, state, lang)


@router.callback_query(F.data == "ap:back", IsAdmin())
async def ap_back(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin
) -> None:
    current = await state.get_state()
    await answer(callback)
    if current == AddProductStates.subcategory.state:
        await _show_category_step(callback, session, state, lang)
    elif current == AddProductStates.names.state:
        await _show_subcategory_step(callback, session, state, lang)
    elif current == AddProductStates.media.state:
        await _show_names_step(callback, state, lang)
    elif current == AddProductStates.details.state:
        await _show_media_step(callback, state, lang)
    elif current == AddProductStates.options.state:
        await _show_details_step(callback, state, lang)
    elif current == AddProductStates.pricing.state:
        await _show_options_step(callback, state, lang)
    elif current == AddProductStates.stock.state:
        await _show_pricing_step(callback, state, lang)
    elif current == AddProductStates.confirm.state:
        await _show_stock_step(callback, state, lang)
    else:
        await _show_category_step(callback, session, state, lang)


@router.callback_query(F.data == "ap:media_done", IsAdmin())
async def ap_media_done(callback: CallbackQuery, state: FSMContext, lang: str, admin) -> None:
    if await state.get_state() != AddProductStates.media.state:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    await answer(callback)
    await _show_details_step(callback, state, lang)


@router.callback_query(F.data == "ap:skip_options", IsAdmin())
async def ap_skip_options(callback: CallbackQuery, state: FSMContext, lang: str, admin) -> None:
    if await state.get_state() != AddProductStates.options.state:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    await state.update_data(ap_sizes=[], ap_colors=[])
    await answer(callback)
    await _show_pricing_step(callback, state, lang)


@router.callback_query(F.data == "ap:publish", IsAdmin())
async def ap_publish(
    callback: CallbackQuery, session: AsyncSession, lang: str, state: FSMContext, admin, app_settings=None
) -> None:
    data = await state.get_data()
    current = await state.get_state()
    required = (
        "ap_category_id", "ap_subcategory_id", "ap_name_am", "ap_name_en",
        "ap_description", "ap_retail", "ap_wholesale", "ap_moq", "ap_stock",
    )
    if current != AddProductStates.confirm.state or any(data.get(k) is None for k in required):
        await state.clear()
        await answer(callback, t(lang, "err.expired"), alert=True)
        await show(callback, t(lang, "err.expired"), kb([[btn(t(lang, "admin.btn.home"), "adm:home")]]))
        return

    parent = await catalog_service.get_category(session, int(data["ap_category_id"]))
    sub = await catalog_service.get_category(session, int(data["ap_subcategory_id"]))
    if (
        parent is None or parent.parent_id is not None or not parent.active
        or sub is None or sub.parent_id != parent.id or not sub.active
    ):
        await answer(callback, t(lang, "ap.publish_category_error"), alert=True)
        await _show_category_step(callback, session, state, lang)
        return

    try:
        product_input = ProductInput(
            category_id=parent.id,
            name_am=data["ap_name_am"],
            name_en=data["ap_name_en"],
            description=data.get("ap_description"),
            brand=data.get("ap_brand"),
            retail_price=Decimal(str(data["ap_retail"])),
            wholesale_price=Decimal(str(data["ap_wholesale"])),
            moq=int(data["ap_moq"]),
            stock=int(data["ap_stock"]),
            sizes=list(data.get("ap_sizes") or []),
            colors=list(data.get("ap_colors") or []),
            media=[(str(m[0]), str(m[1])) for m in (data.get("ap_media") or [])],
        )
        product = await catalog_service.create_product(session, product_input)
    except Exception:  # noqa: BLE001 - keep the wizard data so the admin can retry
        logger.exception("Could not publish product from wizard data")
        preview = await _preview_text(session, lang, data)
        await answer(callback, t(lang, "ap.publish_failed"), alert=True)
        await show(callback, t(lang, "ap.publish_failed") + "\n\n" + preview, ap_preview_kb(lang))
        return
    await state.clear()
    await answer(callback)
    await show(
        callback,
        t(lang, "ap.published", code=esc(product.code), name=esc(product_name(product, lang))),
        ap_published_kb(lang),
    )


@router.callback_query(F.data == "ap:cancel", IsAdmin())
async def ap_cancel(
    callback: CallbackQuery, session: AsyncSession, user, lang: str, admin, state: FSMContext
) -> None:
    await answer(callback)
    await show_admin_home(callback, session, user, lang, admin, state, notice=t(lang, "ap.cancelled"))


# ---------------------------------------------------------------- add-product wizard: message input


def _parse_options(raw: str) -> list[str] | None:
    text = raw.strip()
    if text in {"-", "â€”"}:
        return []
    parts = text.replace("ï¼Œ", ",").replace("ã€", ",").split(",")
    result: list[str] = []
    for part in parts:
        item = clean_text(part, 41)
        if not item:
            continue
        if len(item) > 40:
            return None
        if item not in result:
            result.append(item)
    if not result or len(result) > 10:
        return None
    return result


async def _preview_text(session: AsyncSession, lang: str, data: dict) -> str:
    category = await catalog_service.get_category(session, int(data["ap_subcategory_id"]))
    parent = await catalog_service.get_category(session, int(data["ap_category_id"]))
    cat_label = " â†’ ".join(
        x for x in [
            category_name(parent, lang) if parent else None,
            category_name(category, lang) if category else None,
        ] if x
    )
    sizes = data.get("ap_sizes") or []
    colors = data.get("ap_colors") or []
    lines = [
        f"<b>{esc(data['ap_name_am'])} / {esc(data['ap_name_en'])}</b>",
        t(lang, "admin.ap.card_category", category=esc(cat_label or "â€”")),
        t(lang, "product.retail_price", price=money(Decimal(str(data["ap_retail"])))),
        t(lang, "product.wholesale_price", price=money(Decimal(str(data["ap_wholesale"])))),
        t(lang, "product.moq", moq=int(data["ap_moq"])),
    ]
    if data.get("ap_brand"):
        lines.append(t(lang, "product.brand", brand=esc(data["ap_brand"])))
    lines.append(esc(truncate(data["ap_description"], 250)))
    if sizes:
        lines.append(t(lang, "product.sizes", sizes=esc(", ".join(sizes))))
    if colors:
        lines.append(t(lang, "product.colors", colors=esc(", ".join(colors))))
    variant_count = max(1, len(sizes)) * max(1, len(colors))
    return t(
        lang,
        "ap.preview",
        progress=_progress(lang, ADD_TOTAL),
        card="\n".join(lines),
        stock=int(data["ap_stock"]),
        variants=variant_count,
        media=len(data.get("ap_media") or []),
    )


@router.message(AddProductStates.media, F.photo | F.video, IsAdmin())
async def ap_media_message(message: Message, state: FSMContext, lang: str, admin) -> None:
    data = await state.get_data()
    if not data.get("ap_subcategory_id"):
        await state.clear()
        await message.answer(t(lang, "err.expired"))
        return
    media = [list(item) for item in (data.get("ap_media") or [])]
    if len(media) >= MAX_MEDIA_PER_PRODUCT:
        await message.answer(t(lang, "media.limit"), reply_markup=ap_media_kb(lang))
        return
    if message.photo:
        file_id, media_type = message.photo[-1].file_id, "photo"
    else:
        file_id, media_type = message.video.file_id, "video"
    media.append([file_id, media_type])
    await state.update_data(ap_media=media)
    await _delete_quietly(message.bot, message.chat.id, data.get("ap_prompt_id"))
    sent = await message.answer(
        t(lang, "media.received", count=len(media)), parse_mode="HTML", reply_markup=ap_media_kb(lang)
    )
    await state.update_data(ap_prompt_id=sent.message_id)


@router.message(StateFilter(AddProductStates), ~F.text.startswith("/"), IsAdmin())
async def ap_input(message: Message, state: FSMContext, session: AsyncSession, lang: str, admin) -> None:
    current = await state.get_state()
    data = await state.get_data()
    if current == AddProductStates.media.state:
        await message.answer(t(lang, "ap.media_need"), parse_mode="HTML", reply_markup=ap_media_kb(lang))
        return
    if message.text is None:
        await message.answer(t(lang, "ap.need_text"), parse_mode="HTML", reply_markup=_step_kb(lang))
        return
    text = message.text.strip()
    bot = message.bot
    chat_id = message.chat.id

    if current == AddProductStates.names.state:
        fields = _split_fields(text, 2, [160, 160])
        if fields is None:
            single = clean_text(text, 160)
            if len(single) >= 2:
                fields = [single, single]
        if fields is None or min(len(fields[0]), len(fields[1])) < 2:
            await message.answer(t(lang, "ap.invalid_names"), parse_mode="HTML", reply_markup=_step_kb(lang))
            return
        await state.update_data(ap_name_am=fields[0], ap_name_en=fields[1])
        await state.set_state(AddProductStates.media)
        await _send_prompt(
            bot, chat_id, state, _add_text(lang, 4, t(lang, "ap.media")), ap_media_kb(lang)
        )
        return

    if current == AddProductStates.details.state:
        fields = _split_fields(text, 2, [600, 120])
        if fields is None:
            desc = clean_text(text, 600)
            if len(desc) >= 3:
                fields = [desc, "-"]
        if fields is None or len(fields[0]) < 3:
            await message.answer(t(lang, "ap.invalid_details"), parse_mode="HTML", reply_markup=_step_kb(lang))
            return
        await state.update_data(ap_description=fields[0], ap_brand=_optional(fields[1]))
        await state.set_state(AddProductStates.options)
        await _send_prompt(
            bot, chat_id, state, _prompt_text(lang, 6, "ap.options", await state.get_data()),
            ap_skip_kb(lang, "ap:skip_options"),
        )
        return

    if current == AddProductStates.options.state:
        fields = _split_fields(text, 2, [41, 41])
        sizes = _parse_options(fields[0]) if fields else None
        colors = _parse_options(fields[1]) if fields else None
        if fields is None:
            # Accept a single list as sizes (e.g. "S,M,L" or "-")
            one = _parse_options(text)
            if one is not None:
                sizes, colors = one, []
        if sizes is None or colors is None:
            await message.answer(t(lang, "ap.invalid_options"), parse_mode="HTML", reply_markup=_step_kb(lang))
            return
        if max(1, len(sizes)) * max(1, len(colors)) > MAX_VARIANTS_PER_PRODUCT:
            await message.answer(t(lang, "ap.too_many_variants"), parse_mode="HTML", reply_markup=_step_kb(lang))
            return
        await state.update_data(ap_sizes=sizes, ap_colors=colors)
        await state.set_state(AddProductStates.pricing)
        await _send_prompt(
            bot, chat_id, state,
            _prompt_text(lang, 7, "ap.pricing", await state.get_data(), retail=data.get("ap_retail", "0")),
            _step_kb(lang),
        )
        return

    if current == AddProductStates.pricing.state:
        fields = _split_fields(text, 3, [20, 20, 10])
        if fields is None:
            await message.answer(t(lang, "ap.invalid_pricing"), parse_mode="HTML", reply_markup=_step_kb(lang))
            return
        retail = parse_money(fields[0])
        wholesale = parse_money(fields[1])
        moq = parse_int(fields[2], minimum=1, maximum=100_000)
        if retail is None or wholesale is None or moq is None:
            await message.answer(t(lang, "ap.invalid_pricing"), parse_mode="HTML", reply_markup=_step_kb(lang))
            return
        if wholesale > retail:
            await message.answer(t(lang, "edit.wholesale_gt_retail"), parse_mode="HTML", reply_markup=_step_kb(lang))
            return
        await state.update_data(ap_retail=str(retail), ap_wholesale=str(wholesale), ap_moq=moq)
        await state.set_state(AddProductStates.stock)
        await _send_prompt(
            bot, chat_id, state, _prompt_text(lang, 8, "ap.stock", await state.get_data()), _step_kb(lang)
        )
        return

    if current == AddProductStates.stock.state:
        stock = parse_int(text, minimum=0, maximum=100_000)
        if stock is None:
            await message.answer(t(lang, "edit.invalid_stock"), parse_mode="HTML", reply_markup=_step_kb(lang))
            return
        await state.update_data(ap_stock=stock)
        await state.set_state(AddProductStates.confirm)
        preview = await _preview_text(session, lang, await state.get_data())
        await _send_prompt(bot, chat_id, state, preview, ap_preview_kb(lang))
        return

    await message.answer(t(lang, "err.expired"))


# ---------------------------------------------------------------- edit / delete


def _pid_from(parts: list[str]) -> int | None:
    if len(parts) < 3 or not parts[-1].isdigit():
        return None
    return int(parts[-1])


@router.callback_query(F.data.startswith("ep:"), IsAdmin())
async def ep_dispatch(
    callback: CallbackQuery, session: AsyncSession, lang: str, admin, state: FSMContext, app_settings=None
) -> None:
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else ""
    pid = _pid_from(parts)
    threshold = _threshold(app_settings)
    if pid is None:
        await answer(callback, t(lang, "err.expired"), alert=True)
        return
    product = await catalog_service.get_product(session, pid)
    if product is None:
        await state.clear()
        await answer(callback, t(lang, "err.not_found"), alert=True)
        await show(callback, t(lang, "err.not_found"), kb([[btn(t(lang, "admin.btn.home"), "adm:home")]]))
        return

    if action in {"name", "retail", "wholesale", "desc"}:
        await state.set_state(EditProductStates.value)
        await state.update_data(ep_field=action, ep_product_id=pid)
        await answer(callback)
        if action == "name":
            prompt = t(lang, "admin.product.prompt_name", current=esc(f"{product.name_am} | {product.name_en}"))
        elif action == "retail":
            prompt = t(lang, "edit.prompt_retail", current=money(product.retail_price))
        elif action == "wholesale":
            prompt = t(lang, "edit.prompt_wholesale", current=money(product.wholesale_price), retail=money(product.retail_price))
        else:
            prompt = t(lang, "edit.prompt_desc", current=esc(truncate(product.description or "â€”", 300)))
        await show(callback, prompt, _ep_cancel_kb(lang, pid))
        return

    if action == "stock":
        await state.clear()
        await answer(callback)
        await show(callback, t(lang, "admin.product.stock_title", name=esc(product_name(product, lang))), admin_stock_kb(lang, product))
        return

    if action == "stockv":
        if len(parts) < 4 or not parts[2].isdigit():
            await answer(callback, t(lang, "err.expired"), alert=True)
            return
        variant = next((v for v in product.variants if v.id == int(parts[2])), None)
        if variant is None:
            await answer(callback, t(lang, "err.not_found"), alert=True)
            return
        label = variant_plain_label(variant) or t(lang, "common.default_variant")
        await state.set_state(EditProductStates.value)
        await state.update_data(ep_field="stock", ep_product_id=pid, ep_variant_id=variant.id)
        await answer(callback)
        prompt = t(lang, "edit.prompt_stock") + "\n\n" + t(
            lang, "admin.product.stock_variant_line", variant=esc(label), stock=variant.stock
        )
        await show(callback, prompt, _ep_cancel_kb(lang, pid))
        return

    if action == "media":
        await state.clear()
        await answer(callback)
        await show(
            callback,
            t(lang, "media.title", name=esc(product_name(product, lang)), count=len(product.media)),
            admin_media_kb(lang, product),
        )
        return

    if action == "media_add":
        await state.set_state(EditProductStates.media)
        await state.update_data(ep_product_id=pid, ep_field="media")
        await answer(callback)
        await show(callback, t(lang, "media.prompt_add"), admin_media_prompt_kb(lang, pid))
        return

    if action == "media_done":
        if await state.get_state() != EditProductStates.media.state:
            await answer(callback, t(lang, "err.expired"), alert=True)
            return
        await state.clear()
        await answer(callback)
        await show(callback, _panel_text(product, lang, threshold, t(lang, "edit.saved")), admin_product_detail_kb(lang, product))
        return

    if action == "media_clear":
        await state.clear()
        await answer(callback)
        await show(callback, t(lang, "media.clear_confirm"), admin_media_clear_confirm_kb(lang, pid))
        return

    if action == "media_clear_yes":
        await state.clear()
        await catalog_service.clear_product_media(session, product)
        await answer(callback)
        await show(callback, _panel_text(product, lang, threshold, t(lang, "media.cleared")), admin_product_detail_kb(lang, product))
        return

    if action == "cancel":
        await state.clear()
        await answer(callback)
        await show(callback, _panel_text(product, lang, threshold), admin_product_detail_kb(lang, product))
        return

    if action == "toggle_soldout":
        await state.clear()
        now = await catalog_service.toggle_sold_out(session, product)
        await answer(callback, t(lang, "edit.saved"))
        notice = t(lang, "edit.sold_out_on" if now else "edit.sold_out_off")
        await show(callback, _panel_text(product, lang, threshold, notice), admin_product_detail_kb(lang, product))
        return

    if action == "toggle_hidden":
        await state.clear()
        now = await catalog_service.toggle_product_active(session, product)
        await answer(callback, t(lang, "edit.saved"))
        notice = t(lang, "edit.shown_on" if now else "edit.hidden_on")
        await show(callback, _panel_text(product, lang, threshold, notice), admin_product_detail_kb(lang, product))
        return

    if action == "delete":
        await state.clear()
        await answer(callback)
        await show(
            callback,
            t(lang, "delete.confirm", name=esc(product_name(product, lang))),
            admin_delete_confirm_kb(lang, pid),
        )
        return

    if action == "delete_yes":
        await state.clear()
        name = product_name(product, lang)
        result = await catalog_service.delete_product(session, product)
        await answer(callback, t(lang, "edit.saved"))
        notice = t(lang, "delete.done_hard" if result == "deleted" else "delete.done_soft")
        await show(
            callback,
            f"{notice}\n\n<b>{esc(name)}</b>",
            kb([[btn(t(lang, "admin.btn.products"), "adm:products:1"), btn(t(lang, "admin.btn.home"), "adm:home")]]),
        )
        return

    await answer(callback, t(lang, "err.expired"), alert=True)


# ---------------------------------------------------------------- edit input handlers


@router.message(EditProductStates.media, F.photo | F.video)
async def ep_media_message(message: Message, state: FSMContext, session: AsyncSession, lang: str, admin) -> None:
    data = await state.get_data()
    pid = data.get("ep_product_id")
    if not pid:
        await state.clear()
        await message.answer(t(lang, "err.expired"))
        return
    product = await catalog_service.get_product(session, int(pid))
    if product is None:
        await state.clear()
        await message.answer(t(lang, "err.not_found"))
        return
    if len(product.media) >= MAX_MEDIA_PER_PRODUCT:
        await message.answer(t(lang, "media.limit"), reply_markup=admin_media_prompt_kb(lang, product.id))
        return
    file_id = message.photo[-1].file_id if message.photo else message.video.file_id
    media_type = "photo" if message.photo else "video"
    added = await catalog_service.add_product_media(session, product, file_id, media_type)
    if not added:
        await message.answer(t(lang, "media.limit"), reply_markup=admin_media_prompt_kb(lang, product.id))
        return
    await message.answer(
        t(lang, "media.received", count=len(product.media)), parse_mode="HTML", reply_markup=admin_media_prompt_kb(lang, product.id)
    )


@router.message(StateFilter(EditProductStates), ~F.text.startswith("/"))
async def ep_input(message: Message, state: FSMContext, session: AsyncSession, lang: str, admin, app_settings=None) -> None:
    current = await state.get_state()
    data = await state.get_data()
    pid = data.get("ep_product_id")
    if not pid:
        await state.clear()
        await message.answer(t(lang, "err.expired"))
        return
    if current == EditProductStates.media.state:
        await message.answer(t(lang, "ap.media_need"), parse_mode="HTML", reply_markup=admin_media_prompt_kb(lang, int(pid)))
        return
    if message.text is None:
        await message.answer(t(lang, "ap.need_text"), parse_mode="HTML", reply_markup=_ep_cancel_kb(lang, int(pid)))
        return
    product = await catalog_service.get_product(session, int(pid))
    if product is None:
        await state.clear()
        await message.answer(t(lang, "err.not_found"))
        return
    field = data.get("ep_field")
    text = message.text.strip()
    error: str | None = None

    if field == "name":
        if "|" not in text:
            error = t(lang, "edit.invalid_name")
        else:
            left, right = text.split("|", 1)
            name_am, name_en = clean_text(left, 160), clean_text(right, 160)
            if len(name_am) < 2 or len(name_en) < 2:
                error = t(lang, "edit.invalid_name")
            else:
                product.name_am, product.name_en = name_am, name_en
    elif field == "retail":
        value = parse_money(text)
        if value is None:
            error = t(lang, "admin.invalid.price")
        elif value < Decimal(str(product.wholesale_price)):
            error = t(lang, "edit.retail_lt_wholesale", wholesale=money(product.wholesale_price))
        else:
            product.retail_price = value
    elif field == "wholesale":
        value = parse_money(text)
        if value is None:
            error = t(lang, "admin.invalid.price")
        elif value > Decimal(str(product.retail_price)):
            error = t(lang, "edit.wholesale_gt_retail")
        else:
            product.wholesale_price = value
    elif field == "desc":
        value = clean_text(text, 600)
        if len(value) < 3:
            error = t(lang, "edit.invalid_desc")
        else:
            product.description = value
    elif field == "stock":
        variant = next((v for v in product.variants if v.id == data.get("ep_variant_id")), None)
        value = parse_int(text, minimum=0, maximum=100_000)
        if variant is None:
            error = t(lang, "err.not_found")
        elif value is None:
            error = t(lang, "edit.invalid_stock")
        else:
            await catalog_service.set_variant_stock(session, product, variant, value)
    else:
        await state.clear()
        await message.answer(t(lang, "err.expired"))
        return

    if error:
        await message.answer(error, parse_mode="HTML", reply_markup=_ep_cancel_kb(lang, int(pid)))
        return
    await session.flush()
    await state.clear()
    await _send_panel_message(message.bot, message.chat.id, product, lang, _threshold(app_settings), t(lang, "edit.saved"))



"""Inline keyboards for the in-Telegram admin panel."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.config import PAYMENT_METHOD_IDS
from bot.constants import ORDER_STATUSES
from bot.i18n import t
from bot.keyboards.common import btn, kb, url_btn
from bot.services.pricing import stock_status, total_stock, variant_plain_label
from bot.texts import STATUS_EMOJI, category_name, product_name
from bot.utils import money, truncate


def _chunks(buttons: list[InlineKeyboardButton], size: int = 2) -> list[list[InlineKeyboardButton]]:
    return [buttons[i:i + size] for i in range(0, len(buttons), size)]


# ---------------------------------------------------------------- home


def admin_home_kb(lang: str, role: str) -> InlineKeyboardMarkup:
    if role == "owner":
        rows = [
            [btn(t(lang, "admin.btn.add_product"), "ap:start"), btn(t(lang, "admin.btn.products"), "adm:products:1")],
            [btn(t(lang, "admin.btn.orders"), "adm:orders:all:1"), btn(t(lang, "admin.btn.traders"), "adm:traders:1")],
            [btn(t(lang, "admin.btn.categories"), "ac:home"), btn(t(lang, "admin.btn.broadcast"), "adm:bc")],
            [btn(t(lang, "admin.btn.reports"), "adm:reports"), btn(t(lang, "admin.btn.bulk"), "adm:bulk:1")],
            [btn(t(lang, "admin.btn.settings"), "adm:settings"), btn(t(lang, "admin.btn.customer_menu"), "menu:home")],
        ]
    else:
        rows = [
            [btn(t(lang, "admin.btn.add_product"), "ap:start"), btn(t(lang, "admin.btn.products"), "adm:products:1")],
            [btn(t(lang, "admin.btn.orders"), "adm:orders:all:1"), btn(t(lang, "admin.btn.customer_menu"), "menu:home")],
        ]
    return kb(rows)


def admin_footer_kb(lang: str, *, back_cb: str | None = None, customer: bool = True) -> list[list[InlineKeyboardButton]]:
    row = [btn(t(lang, "admin.btn.home"), "adm:home")]
    if customer:
        row.append(btn(t(lang, "admin.btn.customer_menu"), "menu:home"))
    rows = []
    if back_cb:
        rows.append([btn(t(lang, "common.back"), back_cb), btn(t(lang, "admin.btn.home"), "adm:home")])
    else:
        rows.append(row)
    return rows


# ---------------------------------------------------------------- products


def admin_products_kb(lang: str, products: list, page: int, pages: int) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [[btn(t(lang, "admin.products.btn.add"), "ap:start")]]
    buttons: list[InlineKeyboardButton] = []
    for product in products:
        flags = ""
        if not product.active:
            flags += " · 🙈"
        if product.sold_out_override or total_stock(product) <= 0:
            flags += " · ❌"
        label = t(
            lang,
            "admin.products.item",
            name=truncate(product_name(product, lang), 16),
            price=money(product.retail_price),
            flags=flags,
        )
        buttons.append(btn(truncate(label, 58), f"adm:prod:{product.id}"))
    rows.extend(_chunks(buttons))
    if pages > 1:
        rows.append(
            [
                btn(t(lang, "catalog.prev"), f"adm:products:{page - 1}"),
                btn(t(lang, "catalog.next"), f"adm:products:{page + 1}"),
            ]
        )
    rows.extend(admin_footer_kb(lang))
    return kb(rows)


def admin_product_detail_kb(lang: str, product) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "admin.product.btn.edit_name"), f"ep:name:{product.id}"), btn(t(lang, "admin.product.btn.edit_retail"), f"ep:retail:{product.id}")],
            [btn(t(lang, "admin.product.btn.edit_wholesale"), f"ep:wholesale:{product.id}"), btn(t(lang, "admin.product.btn.edit_stock"), f"ep:stock:{product.id}")],
            [btn(t(lang, "admin.product.btn.edit_desc"), f"ep:desc:{product.id}"), btn(t(lang, "admin.product.btn.edit_media"), f"ep:media:{product.id}")],
            [btn(t(lang, "admin.product.btn.toggle_soldout"), f"ep:toggle_soldout:{product.id}"), btn(t(lang, "admin.product.btn.toggle_hidden"), f"ep:toggle_hidden:{product.id}")],
            [btn(t(lang, "admin.product.btn.delete"), f"ep:delete:{product.id}")],
            [btn(t(lang, "admin.product.btn.back"), "adm:products:1"), btn(t(lang, "admin.btn.home"), "adm:home")],
        ]
    )


def admin_stock_kb(lang: str, product) -> InlineKeyboardMarkup:
    buttons = [
        btn(
            truncate(f"📦 {variant_plain_label(v) or t(lang, 'common.default_variant')} — {v.stock}", 56),
            f"ep:stockv:{v.id}:{product.id}",
        )
        for v in product.variants
    ]
    rows = _chunks(buttons, 1)
    rows.append([btn(t(lang, "common.back"), f"adm:prod:{product.id}"), btn(t(lang, "admin.btn.home"), "adm:home")])
    return kb(rows)


def admin_media_kb(lang: str, product) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [btn(t(lang, "media.btn.add"), f"ep:media_add:{product.id}")]
    ]
    if product.media:
        rows.append([btn(t(lang, "media.btn.clear"), f"ep:media_clear:{product.id}")])
    rows.append([btn(t(lang, "common.back"), f"adm:prod:{product.id}"), btn(t(lang, "admin.btn.home"), "adm:home")])
    return kb(rows)


def admin_media_prompt_kb(lang: str, product_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "media.btn.done"), f"ep:media_done:{product_id}")],
            [btn(t(lang, "common.back"), f"ep:cancel:{product_id}")],
        ]
    )


def admin_media_clear_confirm_kb(lang: str, product_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "delete.yes"), f"ep:media_clear_yes:{product_id}")],
            [btn(t(lang, "common.cancel"), f"adm:prod:{product_id}")],
        ]
    )


def admin_delete_confirm_kb(lang: str, product_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "delete.yes"), f"ep:delete_yes:{product_id}")],
            [btn(t(lang, "common.cancel"), f"adm:prod:{product_id}")],
        ]
    )


# add-product flow


def ap_category_kb(lang: str, top_categories: list) -> InlineKeyboardMarkup:
    buttons = [btn(category_name(c, lang), f"ap:cat:{c.id}") for c in top_categories]
    rows = _chunks(buttons)
    rows.append([btn(t(lang, "common.cancel"), "ap:cancel"), btn(t(lang, "admin.btn.home"), "adm:home")])
    return kb(rows)


def ap_subcategory_kb(lang: str, parent_id: int, subcategories: list) -> InlineKeyboardMarkup:
    buttons = [btn(category_name(c, lang), f"ap:sub:{c.id}") for c in subcategories]
    rows = _chunks(buttons)
    rows.append([btn(t(lang, "common.back"), "ap:back"), btn(t(lang, "common.cancel"), "ap:cancel")])
    return kb(rows)


def ap_skip_kb(lang: str, skip_cb: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "ap.skip"), skip_cb)],
            [btn(t(lang, "common.back"), "ap:back"), btn(t(lang, "common.cancel"), "ap:cancel")],
        ]
    )


def ap_media_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "ap.media_done"), "ap:media_done")],
            [btn(t(lang, "common.back"), "ap:back"), btn(t(lang, "common.cancel"), "ap:cancel")],
        ]
    )


def ap_preview_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "ap.btn.publish"), "ap:publish")],
            [btn(t(lang, "common.back"), "ap:back"), btn(t(lang, "common.cancel"), "ap:cancel")],
        ]
    )


def ap_published_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "ap.btn.add_another"), "ap:start"), btn(t(lang, "admin.btn.products"), "adm:products:1")],
            [btn(t(lang, "admin.btn.home"), "adm:home")],
        ]
    )


# ---------------------------------------------------------------- orders


def admin_orders_kb(lang: str, page_data) -> InlineKeyboardMarkup:
    active = page_data.status or "all"
    filters: list[InlineKeyboardButton] = []
    for status in ("all", *ORDER_STATUSES):
        label = t(lang, f"admin.orders.filter.{status}")
        if status == active:
            label = f"✅ {label}"
        filters.append(btn(label, f"adm:orders:{status}:1"))
    rows = _chunks(filters)
    buttons: list[InlineKeyboardButton] = []
    for order in page_data.orders:
        emoji = STATUS_EMOJI.get(order.status, "📦")
        label = t(lang, "admin.orders.item", emoji=emoji, order_no=order.order_no, total=money(order.total))
        buttons.append(btn(truncate(label, 48), f"adm:order:{order.id}"))
    rows.extend(_chunks(buttons))
    if page_data.pages > 1:
        status = page_data.status or "all"
        rows.append(
            [
                btn(t(lang, "catalog.prev"), f"adm:orders:{status}:{page_data.page - 1}"),
                btn(t(lang, "catalog.next"), f"adm:orders:{status}:{page_data.page + 1}"),
            ]
        )
    rows.extend(admin_footer_kb(lang))
    return kb(rows)


def admin_order_detail_kb(lang: str, order) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    oid = order.id
    if order.status == "new":
        rows.append([btn(t(lang, "admin.order.btn.confirm"), f"adm:order:status:{oid}:confirmed"), btn(t(lang, "admin.order.btn.cancel"), f"adm:order:cancel:{oid}")])
    elif order.status == "confirmed":
        rows.append([btn(t(lang, "admin.order.btn.ship"), f"adm:order:status:{oid}:shipped"), btn(t(lang, "admin.order.btn.cancel"), f"adm:order:cancel:{oid}")])
    elif order.status == "shipped":
        rows.append([btn(t(lang, "admin.order.btn.deliver"), f"adm:order:status:{oid}:delivered"), btn(t(lang, "admin.order.btn.cancel"), f"adm:order:cancel:{oid}")])
    rows.append([btn(t(lang, "admin.order.btn.note"), f"adm:order:note:{oid}")])
    contact_buttons: list[InlineKeyboardButton] = []
    if order.contact_phone:
        contact_buttons.append(url_btn(t(lang, "admin.order.btn.call", phone=order.contact_phone), f"tel:{order.contact_phone}"))
    contact_buttons.append(url_btn(t(lang, "admin.order.btn.contact"), f"tg://user?id={order.user_id}"))
    rows.append(contact_buttons)
    rows.append([btn(t(lang, "admin.order.btn.back"), "adm:orders:all:1"), btn(t(lang, "admin.btn.home"), "adm:home")])
    return kb(rows)


def admin_order_prompt_kb(lang: str, order_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "common.back"), f"adm:order:{order_id}")],
        ]
    )


def admin_alert_kb(lang: str, order) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if order.status == "new":
        rows.append(
            [
                btn(t(lang, "admin.alert.btn.confirm"), f"adm:alert:confirm:{order.id}"),
                btn(t(lang, "admin.alert.btn.cancel"), f"adm:alert:cancel:{order.id}"),
            ]
        )
    contact_buttons: list[InlineKeyboardButton] = []
    if order.contact_phone:
        contact_buttons.append(url_btn(t(lang, "admin.alert.btn.call"), f"tel:{order.contact_phone}"))
    contact_buttons.append(url_btn(t(lang, "admin.alert.btn.chat"), f"tg://user?id={order.user_id}"))
    rows.append(contact_buttons)
    return kb(rows)


# ---------------------------------------------------------------- traders / bulk


def admin_traders_kb(lang: str, traders: list, page: int, pages: int) -> InlineKeyboardMarkup:
    buttons = []
    for user in traders:
        label = t(lang, "admin.traders.item", shop=truncate(user.shop_name or "—", 22), name=truncate(user.name or "—", 18))
        buttons.append(btn(truncate(label, 56), f"adm:trader:{user.telegram_id}"))
    rows = _chunks(buttons, 1)
    if pages > 1:
        rows.append(
            [
                btn(t(lang, "catalog.prev"), f"adm:traders:{page - 1}"),
                btn(t(lang, "catalog.next"), f"adm:traders:{page + 1}"),
            ]
        )
    rows.extend(admin_footer_kb(lang))
    return kb(rows)


def admin_trader_detail_kb(lang: str, user) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if user.trader_status == "pending":
        rows.append(
            [
                btn(t(lang, "admin.trader.btn.approve"), f"adm:trader:set:{user.telegram_id}:approved"),
                btn(t(lang, "admin.trader.btn.reject"), f"adm:trader:set:{user.telegram_id}:rejected"),
            ]
        )
    rows.append([btn(t(lang, "common.back"), "adm:traders:1"), btn(t(lang, "admin.btn.home"), "adm:home")])
    return kb(rows)


def admin_bulk_list_kb(lang: str, requests: list, page: int, pages: int) -> InlineKeyboardMarkup:
    buttons = []
    for request in requests:
        label = t(
            lang,
            "admin.bulk.item",
            id=request.id,
            name=truncate(request.user.name if request.user else "—", 16),
            status=t(lang, f"admin.bulk.status.{request.status}"),
        )
        buttons.append(btn(truncate(label, 56), f"adm:bulk:view:{request.id}"))
    rows = _chunks(buttons, 1)
    if pages > 1:
        rows.append(
            [
                btn(t(lang, "catalog.prev"), f"adm:bulk:{page - 1}"),
                btn(t(lang, "catalog.next"), f"adm:bulk:{page + 1}"),
            ]
        )
    rows.extend(admin_footer_kb(lang))
    return kb(rows)


def admin_bulk_detail_kb(lang: str, request) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if request.status == "new":
        rows.append([btn(t(lang, "admin.bulk.btn.contacted"), f"adm:bulk:status:{request.id}:contacted")])
    if request.status in {"new", "contacted"}:
        rows.append([btn(t(lang, "admin.bulk.btn.closed"), f"adm:bulk:status:{request.id}:closed")])
    rows.append([url_btn(t(lang, "admin.order.btn.contact"), f"tg://user?id={request.user_id}")])
    rows.append([btn(t(lang, "admin.bulk.back"), "adm:bulk:1"), btn(t(lang, "admin.btn.home"), "adm:home")])
    return kb(rows)


def admin_bulk_alert_kb(lang: str, request) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if request.status == "new":
        rows.append(
            [
                btn(t(lang, "admin.bulk.btn.contacted"), f"adm:bulk:done:{request.id}"),
                btn(t(lang, "admin.bulk.btn.open"), f"adm:bulk:view:{request.id}"),
            ]
        )
    rows.append([url_btn(t(lang, "admin.order.btn.contact"), f"tg://user?id={request.user_id}")])
    return kb(rows)


# ---------------------------------------------------------------- categories


def admin_cats_kb(lang: str, top_categories: list) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [[btn(t(lang, "admin.cats.btn.add"), "ac:add")]]
    buttons = []
    for category in top_categories:
        label = f"{category_name(category, lang)} · #{category.position}" + ("" if category.active else " · 🙈")
        buttons.append(btn(truncate(label, 40), f"ac:view:{category.id}"))
    rows.extend(_chunks(buttons))
    rows.extend(admin_footer_kb(lang))
    return kb(rows)


def admin_cat_detail_kb(lang: str, category, subcategories: list) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if category.parent_id is None:
        sub_buttons = [
            btn(category_name(sub, lang) + ("" if sub.active else " · 🙈"), f"ac:view:{sub.id}")
            for sub in subcategories
        ]
        rows.extend(_chunks(sub_buttons))
        rows.append([btn(t(lang, "admin.cats.btn.add_sub"), f"ac:add:{category.id}")])
    rows.append(
        [
            btn(t(lang, "admin.cats.btn.rename_am"), f"ac:rename_am:{category.id}"),
            btn(t(lang, "admin.cats.btn.rename_en"), f"ac:rename_en:{category.id}"),
        ]
    )
    rows.append(
        [
            btn(t(lang, "admin.cats.btn.up"), f"ac:move:{category.id}:-1"),
            btn(t(lang, "admin.cats.btn.down"), f"ac:move:{category.id}:1"),
        ]
    )
    hide_key = "admin.cats.btn.hide" if category.active else "admin.cats.btn.show"
    rows.append([btn(t(lang, hide_key), f"ac:toggle:{category.id}")])
    back_cb = "ac:home" if category.parent_id is None else f"ac:view:{category.parent_id}"
    rows.extend(admin_footer_kb(lang, back_cb=back_cb))
    return kb(rows)


def admin_cat_parent_kb(lang: str, top_categories: list) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [[btn(t(lang, "admin.cats.add_top"), "ac:new:0")]]
    buttons = [btn(t(lang, "admin.cats.add_under", name=truncate(category_name(c, lang), 18)), f"ac:new:{c.id}") for c in top_categories]
    rows.extend(_chunks(buttons))
    rows.append([btn(t(lang, "common.back"), "ac:home")])
    return kb(rows)


# ---------------------------------------------------------------- broadcast / reports / settings


def admin_bc_audience_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "admin.bc.btn.all"), "bc:aud:all"), btn(t(lang, "admin.bc.btn.traders"), "bc:aud:traders")],
            [btn(t(lang, "admin.bc.btn.individuals"), "bc:aud:individuals")],
            *admin_footer_kb(lang),
        ]
    )


def admin_bc_preview_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "admin.bc.btn.send"), "bc:send")],
            [btn(t(lang, "admin.bc.btn.edit"), "bc:edit"), btn(t(lang, "common.cancel"), "bc:cancel")],
        ]
    )


def admin_bc_prompt_kb(lang: str) -> InlineKeyboardMarkup:
    return kb([[btn(t(lang, "common.cancel"), "bc:cancel")]])


def admin_reports_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "report.refresh"), "adm:reports"), btn(t(lang, "admin.btn.home"), "adm:home")],
            [btn(t(lang, "admin.btn.customer_menu"), "menu:home")],
        ]
    )


def admin_settings_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "admin.settings.btn.order_mode"), "aset:mode"), btn(t(lang, "admin.settings.btn.trader_approval"), "aset:approval")],
            [btn(t(lang, "admin.settings.btn.delivery"), "aset:delivery_menu"), btn(t(lang, "admin.settings.btn.payments"), "aset:payments")],
            [btn(t(lang, "admin.settings.btn.agent"), "aset:edit:sales_agent_username"), btn(t(lang, "admin.settings.btn.welcome"), "aset:edit:welcome_message")],
            [btn(t(lang, "admin.settings.btn.group"), "aset:edit:admin_group_id")],
            *admin_footer_kb(lang),
        ]
    )


def admin_payments_kb(lang: str, enabled: list[str]) -> InlineKeyboardMarkup:
    def method_key(method: str) -> str:
        return {
            "cod": "co.pay.cod",
            "telebirr": "co.pay.telebirr",
            "cbe_birr": "co.pay.cbe_birr",
            "bank_transfer": "co.pay.bank_transfer",
        }[method]

    buttons = []
    for method in PAYMENT_METHOD_IDS:
        label = t(lang, method_key(method))
        state_key = "admin.pay.on" if method in enabled else "admin.pay.off"
        buttons.append(btn(truncate(t(lang, state_key, label=label), 48), f"aset:pay_toggle:{method}"))
    rows = _chunks(buttons)
    rows.append(
        [
            btn(t(lang, "admin.pay.btn.telebirr"), "aset:edit:telebirr_number"),
            btn(t(lang, "admin.pay.btn.cbe"), "aset:edit:cbe_birr_number"),
        ]
    )
    rows.append([btn(t(lang, "admin.pay.btn.bank"), "aset:edit:bank_details")])
    rows.append([btn(t(lang, "admin.pay.back"), "adm:settings"), btn(t(lang, "admin.btn.home"), "adm:home")])
    return kb(rows)


def admin_delivery_menu_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "admin.settings.btn.fee_addis"), "aset:edit:delivery_fee")],
            [btn(t(lang, "admin.settings.btn.fee_other"), "aset:edit:other_region_delivery_fee")],
            [btn(t(lang, "admin.settings.btn.back"), "adm:settings"), btn(t(lang, "admin.btn.home"), "adm:home")],
        ]
    )


def admin_settings_prompt_kb(lang: str, back_cb: str = "adm:settings") -> InlineKeyboardMarkup:
    return kb([[btn(t(lang, "common.cancel"), back_cb)]])


# ---------------------------------------------------------------- guards helper for labels


def order_filter_label(lang: str, status: str) -> str:
    return t(lang, f"admin.orders.filter.{status}")


def product_status_summary(product, lang: str, threshold: int) -> str:
    status = stock_status(product, threshold)
    return t(lang, f"product.stock.{status}", count=total_stock(product)) if status != "sold_out" else t(lang, "product.stock.sold_out")

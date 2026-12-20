"""Inline keyboards for the customer experience."""

from __future__ import annotations

from decimal import Decimal

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.i18n import t
from bot.keyboards.common import back_home_rows, btn, kb, url_btn
from bot.services.pricing import min_quantity, tier_price, total_stock, unit_price
from bot.texts import STATUS_EMOJI, category_name, product_name, status_label
from bot.utils import money, truncate

# ---------------------------------------------------------------- shared payload builders


def view_cb(cat_id: int, page: int, sort_idx: int, in_stock: bool, price: int, size_idx: int, color_idx: int) -> str:
    return f"cl:{cat_id}:{page}:{sort_idx}:{int(in_stock)}:{price}:{size_idx}:{color_idx}"


def filter_cb(cat_id: int, sort_idx: int, in_stock: bool, price: int, size_idx: int, color_idx: int) -> str:
    return f"fm:{cat_id}:{sort_idx}:{int(in_stock)}:{price}:{size_idx}:{color_idx}"


# ---------------------------------------------------------------- start / types / menu


def start_kb(lang: str) -> InlineKeyboardMarkup:
    other = "en" if lang == "am" else "am"
    toggle_key = "lang.switch_en" if other == "en" else "lang.switch_am"
    return kb(
        [
            [btn(t(lang, "buyer.individual"), "bt:individual")],
            [btn(t(lang, "buyer.trader"), "bt:trader")],
            [btn(t(lang, toggle_key), f"lang:set:{other}:start")],
        ]
    )


def buyer_type_kb(lang: str, back_cb: str | None = "menu:settings") -> InlineKeyboardMarkup:
    rows = [
        [btn(t(lang, "buyer.individual"), "bt:individual")],
        [btn(t(lang, "buyer.trader"), "bt:trader")],
    ]
    rows.extend(back_home_rows(lang, back_cb))
    return kb(rows)


def main_menu_kb(lang: str, top_categories: list, *, show_bulk: bool = False) -> InlineKeyboardMarkup:
    buttons: list[InlineKeyboardButton] = [
        btn(category_name(cat, lang), f"ct:{cat.id}") for cat in top_categories
    ]
    buttons.extend(
        [
            btn(t(lang, "menu.cart"), "cart:view"),
            btn(t(lang, "menu.orders"), "orders:list"),
            btn(t(lang, "menu.search"), "menu:search"),
            btn(t(lang, "menu.help"), "menu:help"),
            btn(t(lang, "menu.settings"), "menu:settings"),
        ]
    )
    if show_bulk:
        buttons.append(btn(t(lang, "menu.bulk"), "bulk:start"))
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    return kb(rows)


def categories_kb(lang: str, categories: list) -> InlineKeyboardMarkup:
    buttons = [btn(category_name(cat, lang), f"ct:{cat.id}") for cat in categories]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.extend(back_home_rows(lang, None))
    return kb(rows)


def subcategories_kb(lang: str, categories: list) -> InlineKeyboardMarkup:
    buttons = [btn(category_name(cat, lang), f"ct:{cat.id}") for cat in categories]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.extend(back_home_rows(lang, "ct:home"))
    return kb(rows)


# ---------------------------------------------------------------- catalog


def catalog_list_kb(lang: str, page_data, wholesale: bool, *, back_cb: str | None) -> InlineKeyboardMarkup:
    """Keyboard for a category product page. ``back_cb`` is the in-chat Back target."""
    cat = page_data.category
    cat_id = cat.id
    sort_idx = 1 if page_data.sort == "price_asc" else 0
    base = (cat_id, sort_idx, page_data.in_stock, page_data.price_bucket, page_data.size_idx, page_data.color_idx)
    rows: list[list[InlineKeyboardButton]] = []

    product_buttons: list[InlineKeyboardButton] = []
    for product in page_data.products:
        name = truncate(product_name(product, lang), 20)
        price = money(unit_price(product, wholesale, 1))
        src = view_cb(cat_id, page_data.page, *base[1:])
        label = t(lang, "catalog.item_button", name=name, price=price)
        product_buttons.append(btn(label, f"pview:{product.id}:{src}"))
    rows.extend(product_buttons[i:i + 2] for i in range(0, len(product_buttons), 2))

    if page_data.pages > 1:
        prev_page = page_data.page - 1
        next_page = page_data.page + 1
        rows.append(
            [
                btn(t(lang, "catalog.prev"), view_cb(cat_id, prev_page, *base[1:])),
                btn(t(lang, "catalog.next"), view_cb(cat_id, next_page, *base[1:])),
            ]
        )

    sort_key = "catalog.sort_current_price" if sort_idx == 0 else "catalog.sort_current_newest"
    next_sort = 1 - sort_idx
    rows.append(
        [
            btn(t(lang, "catalog.filters"), filter_cb(*base)),
            btn(t(lang, sort_key), view_cb(cat_id, 1, next_sort, *base[2:])),
        ]
    )
    rows.extend(back_home_rows(lang, back_cb))
    return kb(rows)


def filter_menu_kb(lang: str, page_data, *, wholesale: bool) -> InlineKeyboardMarkup:
    cat_id = page_data.category.id
    sort_idx = 1 if page_data.sort == "price_asc" else 0
    stock = 1 if page_data.in_stock else 0

    def fs(field: str, value: int) -> str:
        return f"fs:{field}:{value}:{cat_id}:{sort_idx}:{stock}:{page_data.price_bucket}:{page_data.size_idx}:{page_data.color_idx}"

    def view(page: int = 1) -> str:
        return view_cb(cat_id, page, sort_idx, bool(stock), page_data.price_bucket, page_data.size_idx, page_data.color_idx)

    rows: list[list[InlineKeyboardButton]] = []
    stock_label_key = "catalog.filter.in_stock_on" if page_data.in_stock else "catalog.filter.in_stock_off"
    rows.append(
        [
            btn(t(lang, stock_label_key), fs("stock", 0 if page_data.in_stock else 1)),
            btn(t(lang, f"catalog.filter.price_{page_data.price_bucket}"), fs("price", (page_data.price_bucket + 1) % 4)),
        ]
    )

    any_size = btn(
        t(lang, "catalog.filter.size_any_selected" if page_data.size_idx == 0 else "catalog.filter.size_any"),
        fs("size", 0),
    )
    size_buttons = [any_size]
    for idx, size in enumerate(page_data.sizes, start=1):
        key = "catalog.filter.size_selected" if idx == page_data.size_idx else "catalog.filter.size_option"
        size_buttons.append(btn(t(lang, key, value=truncate(size, 14)), fs("size", 0 if idx == page_data.size_idx else idx)))
    rows.extend(size_buttons[i:i + 2] for i in range(0, len(size_buttons), 2))

    any_color = btn(
        t(lang, "catalog.filter.color_any_selected" if page_data.color_idx == 0 else "catalog.filter.color_any"),
        fs("color", 0),
    )
    color_buttons = [any_color]
    for idx, color in enumerate(page_data.colors, start=1):
        key = "catalog.filter.color_selected" if idx == page_data.color_idx else "catalog.filter.color_option"
        color_buttons.append(btn(t(lang, key, value=truncate(color, 14)), fs("color", 0 if idx == page_data.color_idx else idx)))
    rows.extend(color_buttons[i:i + 2] for i in range(0, len(color_buttons), 2))

    rows.append(
        [
            btn(t(lang, "catalog.filter.show"), view(1)),
            btn(t(lang, "catalog.filter.clear"), f"fs:clear:0:{cat_id}:{sort_idx}:0:0:0:0"),
        ]
    )
    rows.extend(back_home_rows(lang, view(1)))
    return kb(rows)


def empty_catalog_kb(lang: str, back_cb: str = "ct:home") -> InlineKeyboardMarkup:
    return kb(back_home_rows(lang, back_cb))


# ---------------------------------------------------------------- product card


def product_card_kb(
    lang: str,
    product,
    *,
    src: str,
    can_order: bool,
    has_more_media: bool = False,
    ask_cb: str | None = None,
) -> InlineKeyboardMarkup:
    row1: list[InlineKeyboardButton] = []
    if can_order:
        row1 = [
            btn(t(lang, "product.btn.add"), f"padd:{product.id}:{src}"),
            btn(t(lang, "product.btn.buy_now"), f"pnow:{product.id}:{src}"),
        ]
    rows: list[list[InlineKeyboardButton]] = []
    if row1:
        rows.append(row1)
    ask_data = f"ask:{product.code}" if ask_cb is None else ask_cb
    ask_button = btn(t(lang, "product.btn.ask"), ask_data)
    if has_more_media:
        rows.append([btn(t(lang, "product.btn.more_media"), f"pm:{product.id}:{src}"), ask_button])
    else:
        rows.append([ask_button])
    rows.extend(back_home_rows(lang, f"pback:{src}"))
    return kb(rows)


def more_media_kb(lang: str, product_id: int, src: str) -> InlineKeyboardMarkup:
    return kb(back_home_rows(lang, f"pview:{product_id}:{src}"))


# ---------------------------------------------------------------- options


def option_values_kb(lang: str, kind: str, values: list[str], back_cb: str) -> InlineKeyboardMarkup:
    """``kind`` is 'size' or 'color'. Callback includes the index in the in-stock list."""
    buttons = [btn(truncate(value, 24), f"opt:{kind}:{idx}:0") for idx, value in enumerate(values)]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([btn(t(lang, "common.back"), back_cb)])
    return kb(rows)


def quantity_kb(
    lang: str,
    *,
    quantity: int,
    stock: int,
    min_qty: int,
    quick_values: list[int] | None = None,
    moq_value: int | None = None,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            btn("➖", "opt:qty:minus:0"),
            btn("➕", "opt:qty:plus:0"),
        ]
    ]
    quicks: list[int] = []
    for value in quick_values or []:
        if value not in quicks and value <= stock:
            quicks.append(value)
    quick_buttons: list[InlineKeyboardButton] = []
    for value in quicks[:6]:
        if moq_value and value == moq_value and min_qty > 1:
            label = t(lang, "opt.quick_moq", qty=value)
        else:
            label = t(lang, "opt.quick_qty", qty=value)
        quick_buttons.append(btn(label, f"opt:qty:set:{value}"))
    rows.extend(quick_buttons[i:i + 2] for i in range(0, len(quick_buttons), 2))
    rows.append(
        [
            btn(t(lang, "opt.btn.add_cart"), "opt:qty:add:0"),
            btn(t(lang, "opt.btn.buy_now"), "opt:qty:buy:0"),
        ]
    )
    rows.append([btn(t(lang, "common.back"), "opt:back:0:0")])
    return kb(rows)


def added_to_cart_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "cart.btn.checkout_now"), "cart:checkout")],
            [
                btn(t(lang, "cart.btn.view"), "cart:view"),
                btn(t(lang, "cart.btn.keep"), "ct:home"),
            ],
        ]
    )


# ---------------------------------------------------------------- cart


def cart_kb(lang: str, view) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for line in view.lines:
        rows.append(
            [
                btn("➖", f"cart:dec:{line.item_id}"),
                btn("➕", f"cart:inc:{line.item_id}"),
            ]
        )
        name = truncate(product_name(line.product, lang), 22)
        rows.append([btn(t(lang, "cart.btn.remove_item", name=name), f"cart:rem:{line.item_id}")])
    rows.append(
        [
            btn(t(lang, "cart.btn.checkout"), "cart:checkout"),
            btn(t(lang, "cart.btn.clear"), "cart:clear"),
        ]
    )
    rows.append(
        [
            btn(t(lang, "cart.btn.keep"), "ct:home"),
            btn(t(lang, "common.home"), "menu:home"),
        ]
    )
    return kb(rows)


def cart_clear_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn(t(lang, "cart.clear.yes"), "cart:clear:yes"),
                btn(t(lang, "common.back"), "cart:view"),
            ]
        ]
    )


def cart_problem_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "cart.btn.view"), "cart:view")],
            [btn(t(lang, "common.home"), "menu:home")],
        ]
    )


# ---------------------------------------------------------------- search / orders


def search_results_kb(lang: str, search_page, page_data_products: list) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    product_buttons = []
    for product in page_data_products:
        name = truncate(product_name(product, lang), 34)
        product_buttons.append(btn(f"🏷️ {name}", f"pview:{product.id}:sr:{search_page.page}"))
    rows.extend(product_buttons[i:i + 2] for i in range(0, len(product_buttons), 2))
    if search_page.pages > 1:
        rows.append(
            [
                btn(t(lang, "catalog.prev"), f"sres:{search_page.page - 1}"),
                btn(t(lang, "catalog.next"), f"sres:{search_page.page + 1}"),
            ]
        )
    rows.append(
        [
            btn(t(lang, "search.btn.new"), "menu:search"),
            btn(t(lang, "ct.browse"), "ct:home"),
        ]
    )
    rows.append([btn(t(lang, "common.home"), "menu:home")])
    return kb(rows)


def orders_list_kb(lang: str, orders: list) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for order in orders:
        emoji = STATUS_EMOJI.get(order.status, "📦")
        label = t(lang, "orders.item_btn", emoji=emoji, order_no=order.order_no, total=money(order.total))
        rows.append([btn(truncate(label, 58), f"order:view:{order.id}")])
    rows.extend(back_home_rows(lang, None))
    return kb(rows)


def order_detail_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "orders.back_list"), "orders:list"), btn(t(lang, "common.home"), "menu:home")],
        ]
    )


# ---------------------------------------------------------------- settings / help / privacy


def settings_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "settings.btn.language"), "menu:language"), btn(t(lang, "settings.btn.buyer_type"), "menu:buyer_type")],
            [btn(t(lang, "settings.btn.saved"), "menu:saved"), btn(t(lang, "settings.btn.privacy"), "menu:privacy:settings")],
            [btn(t(lang, "common.home"), "menu:home")],
        ]
    )


def language_kb(lang: str, back_cb: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn(t(lang, "lang.am"), "lang:set:am:settings"),
                btn(t(lang, "lang.en"), "lang:set:en:settings"),
            ],
            [btn(t(lang, "common.back"), back_cb), btn(t(lang, "common.home"), "menu:home")],
        ]
    )


def saved_details_kb(lang: str, has_saved: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if has_saved:
        rows.append([btn(t(lang, "settings.btn.clear_saved"), "saved:clear")])
    rows.extend(back_home_rows(lang, "menu:settings"))
    return kb(rows)


def saved_clear_kb(lang: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn(t(lang, "settings.clear_saved_yes"), "saved:clear:yes"),
                btn(t(lang, "common.back"), "menu:saved"),
            ]
        ]
    )


def privacy_kb(lang: str, src: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "privacy.btn.delete"), f"privacy:delete:{src}")],
            [btn(t(lang, "common.back"), "menu:settings" if src == "settings" else "menu:help"), btn(t(lang, "common.home"), "menu:home")],
        ]
    )


def privacy_confirm_kb(lang: str, src: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn(t(lang, "privacy.confirm_yes"), f"privacy:delete_yes:{src}")],
            [btn(t(lang, "common.cancel"), "menu:settings" if src == "settings" else "menu:help"), btn(t(lang, "common.home"), "menu:home")],
        ]
    )


def help_kb(lang: str, *, agent_url: str | None, show_bulk: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if agent_url:
        rows.append([url_btn(t(lang, "help.btn.agent"), agent_url)])
    second: list[InlineKeyboardButton] = [btn(t(lang, "help.btn.privacy"), "menu:privacy:help")]
    if show_bulk:
        second.insert(0, btn(t(lang, "menu.bulk"), "bulk:start"))
    rows.append(second)
    rows.append([btn(t(lang, "common.home"), "menu:home")])
    return kb(rows)


def ask_agent_url(agent_username: str, prefill: str) -> str:
    from urllib.parse import quote

    return f"https://t.me/{agent_username}?text={quote(prefill)}"


def ask_question_kb(lang: str, *, agent_username: str, prefill: str, src: str | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if agent_username:
        rows.append([url_btn(t(lang, "ask.btn.agent"), ask_agent_url(agent_username, prefill))])
    if src:
        rows.extend(back_home_rows(lang, f"pback:{src}"))
    else:
        rows.append([btn(t(lang, "common.home"), "menu:home")])
    return kb(rows)

"""Message text builders shared by customer screens, admin screens and notifications."""

from __future__ import annotations

from decimal import Decimal

from bot.constants import OTHER_REGION
from bot.i18n import t
from bot.models import Category, Order, Product, ProductVariant, User
from bot.services.pricing import (
    in_stock_variants,
    is_wholesale,
    stock_status,
    tier_texts,
    total_stock,
    unit_price,
    variant_plain_label,
)
from bot.utils import esc, format_local, money, truncate

STATUS_EMOJI = {
    "new": "🆕",
    "confirmed": "✅",
    "shipped": "🚚",
    "delivered": "📦",
    "cancelled": "❌",
}

PAYMENT_ICON_KEYS = {
    "cod": "co.pay.cod",
    "telebirr": "co.pay.telebirr",
    "cbe_birr": "co.pay.cbe_birr",
    "bank_transfer": "co.pay.bank_transfer",
}


def category_name(category: Category, lang: str) -> str:
    if lang == "am":
        return category.name_am or category.name_en
    return category.name_en or category.name_am


def product_name(product: Product | None, lang: str) -> str:
    if product is None:
        return ""
    if lang == "am":
        return product.name_am or product.name_en
    return product.name_en or product.name_am


def order_item_name(item, lang: str) -> str:
    if lang == "am":
        return item.product_name_am or item.product_name_en or "—"
    return item.product_name_en or item.product_name_am or "—"


def variant_display(variant: ProductVariant | None, lang: str) -> str:
    if variant is None:
        return t(lang, "common.default_variant")
    parts: list[str] = []
    if variant.size:
        parts.append(f"{t(lang, 'common.size')}: {variant.size}")
    if variant.color:
        parts.append(f"{t(lang, 'common.color')}: {variant.color}")
    return " · ".join(parts) if parts else t(lang, "common.default_variant")


def order_variant_display(label: str | None, lang: str) -> str:
    return label or t(lang, "common.default_variant")


def buyer_type_label(user: User, approval_required: bool, lang: str) -> str:
    if user.buyer_type == "individual":
        return t(lang, "buyer.label.individual")
    if user.buyer_type == "trader":
        if approval_required and user.trader_status == "pending":
            return t(lang, "buyer.label.pending")
        if approval_required and user.trader_status == "rejected":
            return t(lang, "buyer.label.rejected")
        return t(lang, "buyer.label.trader")
    return t(lang, "buyer.label.none")


def purchase_type_label(buyer_type: str, lang: str) -> str:
    return t(lang, "summary.trader" if buyer_type == "trader" else "summary.individual")


def payment_label(method: str, lang: str) -> str:
    key = PAYMENT_ICON_KEYS.get(method)
    return t(lang, key) if key else method


def status_label(status: str, lang: str) -> str:
    return t(lang, f"order.status.{status}")


def buyer_notice(user: User, approval_required: bool, lang: str) -> str:
    if user.buyer_type == "trader" and approval_required:
        if user.trader_status == "pending":
            return t(lang, "buyer.notice.pending")
        if user.trader_status == "rejected":
            return t(lang, "buyer.notice.rejected")
    return ""


def product_card_text(
    product: Product,
    lang: str,
    *,
    wholesale: bool,
    low_stock_threshold: int = 5,
    approval_required: bool = True,
    user: User | None = None,
    compact: bool = False,
) -> str:
    lines: list[str] = [f"<b>{esc(product_name(product, lang))}</b>"]
    lines.append(t(lang, "product.code", code=esc(product.code)))
    if product.brand:
        lines.append(t(lang, "product.brand", brand=esc(product.brand)))
    if product.description:
        lines.append(esc(truncate(product.description, 180 if compact else 600)))

    variants = in_stock_variants(product) or list(product.variants)
    sizes = sorted({v.size for v in variants if v.size})
    colors = sorted({v.color for v in variants if v.color})
    if sizes:
        lines.append(t(lang, "product.sizes", sizes=esc(", ".join(sizes))))
    if colors:
        lines.append(t(lang, "product.colors", colors=esc(", ".join(colors))))

    price = unit_price(product, wholesale, 1)
    if wholesale:
        lines.append(t(lang, "product.wholesale_price", price=money(price)))
        lines.append(t(lang, "product.moq", moq=product.moq))
        tiers = tier_texts(product)
        if compact:
            tiers = tiers[:6]
        if tiers:
            lines.append(t(lang, "product.tiers_header"))
            for min_qty, tier_unit in tiers:
                lines.append(t(lang, "product.tier_line", min_qty=min_qty, price=money(tier_unit)))
    else:
        lines.append(t(lang, "product.retail_price", price=money(price)))

    status = stock_status(product, low_stock_threshold)
    if status == "sold_out":
        lines.append(t(lang, "product.stock.sold_out"))
    elif status == "few":
        lines.append(t(lang, "product.stock.few", count=total_stock(product)))
    else:
        lines.append(t(lang, "product.stock.in_stock", count=total_stock(product)))

    if user is not None:
        notice = buyer_notice(user, approval_required, lang)
        if notice:
            lines.append("\n" + notice)
    return "\n".join(lines)


def cart_issue_block(line, lang: str) -> str:
    for issue in line.issues:
        if issue == "moq":
            return t(lang, "cart.issue.moq", min_qty=line.min_qty)
        if issue == "stock" and line.variant is not None:
            return t(lang, "cart.issue.stock", available=line.variant.stock)
        if issue in {"sold_out", "unavailable"}:
            return t(lang, f"cart.issue.{issue}")
    return ""


def cart_text(view, lang: str) -> str:
    lines: list[str] = [t(lang, "cart.title", count=view.item_count), ""]
    for index, line in enumerate(view.lines, start=1):
        lines.append(
            t(
                lang,
                "cart.line",
                index=index,
                name=esc(product_name(line.product, lang)),
                variant_line=esc(variant_display(line.variant, lang)),
                qty=line.quantity,
                unit_price=money(line.unit_price),
                line_total=money(line.line_total),
                issue_block=cart_issue_block(line, lang),
            )
        )
    lines.append("")
    lines.append(t(lang, "cart.total", subtotal=money(view.subtotal)))
    return "\n".join(lines)


def cart_notices_text(notices: list[dict], lang: str) -> str:
    if not notices:
        return t(lang, "cart.notice.race")
    lines: list[str] = []
    for notice in notices:
        name = notice.get("name_am") if lang == "am" else notice.get("name_en") or notice.get("name_am")
        if notice["code"] == "reduced":
            lines.append(
                t(lang, "cart.notice.reduced", name=esc(name or ""), old=notice.get("old", "?"), quantity=notice.get("quantity", "?"))
            )
        else:
            lines.append(t(lang, "cart.notice.removed", name=esc(name or "")))
    return "\n".join(lines)


def cart_problems_text(problems: list[dict], lang: str) -> str:
    lines: list[str] = []
    for problem in problems:
        name = problem.get("name_am") if lang == "am" else problem.get("name_en") or problem.get("name_am")
        lines.append(
            t(
                lang,
                "cart.problem.moq",
                name=esc(name or ""),
                min_qty=problem["min_qty"],
                quantity=problem["quantity"],
            )
        )
    return "\n".join(lines)


def _order_body(order: Order, lang: str, tz_name: str = "Africa/Addis_Ababa", *, include_notes: bool = False) -> str:
    lines: list[str] = []
    lines.append(t(lang, "summary.order_no", order_no=esc(order.order_no)))
    lines.append(t(lang, "summary.status_label", status=status_label(order.status, lang)))
    lines.append(t(lang, "summary.date", date=format_local(order.created_at, tz_name)))
    lines.append(t(lang, "summary.buyer_type", buyer_type=purchase_type_label(order.buyer_type, lang)))
    lines.append("")
    lines.append(t(lang, "summary.items"))
    for item in order.items:
        variant = order_variant_display(item.variant_label, lang)
        lines.append(
            t(
                lang,
                "summary.item",
                name=esc(order_item_name(item, lang)),
                variant=esc(variant),
                qty=item.quantity,
                line_total=money(Decimal(str(item.unit_price)) * item.quantity),
            )
        )
    lines.append("")
    lines.append(t(lang, "summary.subtotal", subtotal=money(order.subtotal)))
    if order.delivery_type == "pickup":
        lines.append(t(lang, "summary.pickup_fee", fee=money(order.delivery_fee)))
    else:
        lines.append(t(lang, "summary.delivery_fee", fee=money(order.delivery_fee)))
    lines.append(t(lang, "summary.total", total=money(order.total)))
    lines.append("")
    lines.append(t(lang, "summary.contact", name=esc(order.contact_name or "—"), phone=esc(order.contact_phone or "—")))
    if order.delivery_type == "pickup":
        lines.append(t(lang, "summary.pickup"))
    else:
        city = t(lang, "checkout.other_region") if order.city == OTHER_REGION else (order.city or "—")
        lines.append(t(lang, "summary.delivery", city=esc(city), address=esc(order.address or "—")))
    lines.append(t(lang, "summary.payment", method=esc(payment_label(order.payment_method, lang))))
    if order.status == "cancelled" and order.cancel_reason:
        lines.append(t(lang, "summary.cancel_reason", reason=esc(order.cancel_reason)))
    if include_notes:
        if order.notes:
            lines.append(t(lang, "admin.order.notes", notes=esc(order.notes)))
        else:
            lines.append(t(lang, "admin.order.no_notes"))
    return "\n".join(lines)


def order_body_text(order: Order, lang: str, tz_name: str = "Africa/Addis_Ababa") -> str:
    return _order_body(order, lang, tz_name)


def order_summary_text(
    order: Order,
    lang: str,
    *,
    heading_key: str = "co.summary_title",
    tz_name: str = "Africa/Addis_Ababa",
) -> str:
    return t(lang, heading_key) + "\n\n" + _order_body(order, lang, tz_name)


def admin_order_detail_text(order: Order, lang: str, tz_name: str = "Africa/Addis_Ababa") -> str:
    body = _order_body(order, lang, tz_name, include_notes=True)
    customer = t(
        lang,
        "admin.order.customer_link",
        tg_id=order.user_id,
        name=esc(order.contact_name or "—"),
    )
    return t(lang, "co.summary_title") + "\n\n" + customer + "\n" + body


def admin_order_alert_text(order: Order, lang: str, tz_name: str = "Africa/Addis_Ababa") -> str:
    return t(lang, "admin.alert.title", order_no=esc(order.order_no)) + "\n\n" + _order_body(order, lang, tz_name)


def product_wholesale_for(user: User, approval_required: bool) -> bool:
    return is_wholesale(user, approval_required)

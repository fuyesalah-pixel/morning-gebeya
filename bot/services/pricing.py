"""Pure pricing and stock rules shared by customer and admin flows."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from bot.models import Product, ProductVariant, User
from bot.utils import tier_price


def is_wholesale(user: User, approval_required: bool) -> bool:
    """True when this user must see wholesale prices and obey MOQ rules."""
    if user.buyer_type != "trader":
        return False
    if not approval_required:
        return True
    return user.trader_status == "approved"


def min_quantity(product: Product, wholesale: bool) -> int:
    if wholesale and product.moq and product.moq > 1:
        return int(product.moq)
    return 1


def unit_price(product: Product, wholesale: bool, quantity: int = 1) -> Decimal:
    """Live price from the database object; never trust a price from a callback."""
    if wholesale:
        return tier_price(product, quantity)
    return Decimal(str(product.retail_price)).quantize(Decimal("0.01"))


def total_stock(product: Product) -> int:
    if product.sold_out_override:
        return 0
    return sum(max(0, int(v.stock)) for v in product.variants)


def stock_status(product: Product, low_stock_threshold: int = 5) -> str:
    stock = total_stock(product)
    if stock <= 0:
        return "sold_out"
    if stock <= low_stock_threshold:
        return "few"
    return "in_stock"


def variant_parts(variant: ProductVariant | None) -> tuple[str | None, str | None]:
    if variant is None:
        return None, None
    return (variant.size or None, variant.color or None)


def variant_plain_label(variant: ProductVariant | None) -> str:
    size, color = variant_parts(variant)
    parts: list[str] = []
    if size:
        parts.append(f"Size: {size}")
    if color:
        parts.append(f"Color: {color}")
    return " · ".join(parts)


def product_has_choices(product: Product) -> bool:
    return any((v.size or v.color) for v in product.variants)


def in_stock_variants(product: Product) -> list[ProductVariant]:
    if product.sold_out_override:
        return []
    return [v for v in product.variants if v.stock > 0]


def tier_texts(product: Product) -> list[tuple[int, Decimal]]:
    tiers: list[tuple[int, Decimal]] = []
    for tier in product.price_tiers or []:
        try:
            tiers.append((int(tier["min_qty"]), Decimal(str(tier["price"])).quantize(Decimal("0.01"))))
        except (KeyError, TypeError, ValueError, ArithmeticError):
            continue
    return sorted(tiers, key=lambda pair: pair[0])


def public_product_available(product: Product) -> bool:
    """Product is active and both it and its category chain are visible."""
    if not product.active or product.category is None:
        return False
    category = product.category
    if not category.active:
        return False
    parent = category.parent
    if category.parent_id is not None and (parent is None or not parent.active):
        return False
    return True


def parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return default

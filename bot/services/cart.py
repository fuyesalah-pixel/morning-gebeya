"""Persistent cart with live pricing, stock checks and MOQ rules."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.constants import MAX_CART_LINES
from bot.models import CartItem, Category, Product, ProductVariant, User
from bot.services.pricing import (
    is_wholesale,
    min_quantity,
    public_product_available,
    unit_price,
)

MAX_QUANTITY = 100_000


class CartError(Exception):
    def __init__(self, code: str, **context: object) -> None:
        super().__init__(code)
        self.code = code
        self.context = context


@dataclass
class CartLine:
    item_id: int
    product: Product
    variant: ProductVariant
    quantity: int
    unit_price: Decimal
    line_total: Decimal
    min_qty: int
    issues: list[str] = field(default_factory=list)


@dataclass
class CartView:
    lines: list[CartLine] = field(default_factory=list)
    subtotal: Decimal = Decimal("0.00")

    @property
    def item_count(self) -> int:
        return sum(line.quantity for line in self.lines)

    @property
    def blocking_issues(self) -> list[CartLine]:
        return [line for line in self.lines if line.issues]

    @property
    def is_empty(self) -> bool:
        return len(self.lines) == 0


def _cart_options():
    return (
        selectinload(CartItem.product).selectinload(Product.variants),
        selectinload(CartItem.product).selectinload(Product.media),
        selectinload(CartItem.product).selectinload(Product.category).selectinload(Category.parent),
        selectinload(CartItem.variant),
    )


async def _load_items(session: AsyncSession, user_id: int) -> list[CartItem]:
    stmt = (
        select(CartItem)
        .where(CartItem.user_id == user_id)
        .options(*_cart_options())
        .order_by(CartItem.id.asc())
    )
    return list((await session.scalars(stmt)).all())


def _line_from_item(item: CartItem, wholesale: bool) -> CartLine:
    product = item.product
    variant = item.variant
    min_qty = min_quantity(product, wholesale)
    price = unit_price(product, wholesale, item.quantity)
    issues: list[str] = []
    if not public_product_available(product):
        issues.append("unavailable")
    elif product.sold_out_override or variant is None or variant.stock <= 0:
        issues.append("sold_out")
    elif item.quantity > variant.stock:
        issues.append("stock")
    if item.quantity < min_qty:
        issues.append("moq")
    return CartLine(
        item_id=item.id,
        product=product,
        variant=variant,
        quantity=item.quantity,
        unit_price=price,
        line_total=(price * item.quantity).quantize(Decimal("0.01")),
        min_qty=min_qty,
        issues=issues,
    )


async def get_cart_view(session: AsyncSession, user: User, approval_required: bool) -> CartView:
    wholesale = is_wholesale(user, approval_required)
    items = await _load_items(session, user.telegram_id)
    lines = [_line_from_item(item, wholesale) for item in items]
    subtotal = sum((line.line_total for line in lines), Decimal("0.00")).quantize(Decimal("0.01"))
    return CartView(lines=lines, subtotal=subtotal)


async def add_to_cart(
    session: AsyncSession,
    user: User,
    product_id: int,
    variant_id: int,
    quantity: int,
    approval_required: bool,
) -> CartItem:
    wholesale = is_wholesale(user, approval_required)
    stmt = (
        select(Product)
        .where(Product.id == product_id)
        .options(
            selectinload(Product.variants),
            selectinload(Product.category).selectinload(Category.parent),
        )
    )
    product = (await session.scalars(stmt)).first()
    if product is None or not public_product_available(product):
        raise CartError("unavailable")
    if product.sold_out_override:
        raise CartError("sold_out")
    variant = next((v for v in product.variants if v.id == variant_id), None)
    if variant is None or variant.stock <= 0:
        raise CartError("sold_out")
    if quantity < 1 or quantity > MAX_QUANTITY:
        raise CartError("invalid_quantity")
    min_qty = min_quantity(product, wholesale)
    if quantity < min_qty:
        raise CartError("moq", min_qty=min_qty)

    existing = (
        await session.scalars(
            select(CartItem).where(
                CartItem.user_id == user.telegram_id,
                CartItem.product_id == product_id,
                CartItem.variant_id == variant_id,
            )
        )
    ).first()
    if existing is None:
        line_count = int(
            (await session.scalar(select(func.count()).select_from(CartItem).where(CartItem.user_id == user.telegram_id)))
            or 0
        )
        if line_count >= MAX_CART_LINES:
            raise CartError("cart_full", limit=MAX_CART_LINES)
        new_quantity = quantity
    else:
        new_quantity = existing.quantity + quantity
    if new_quantity > variant.stock:
        raise CartError("stock", available=variant.stock)
    if existing is None:
        existing = CartItem(
            user_id=user.telegram_id,
            product_id=product_id,
            variant_id=variant_id,
            quantity=new_quantity,
        )
        session.add(existing)
    else:
        existing.quantity = new_quantity
    await session.flush()
    return existing


async def update_cart_quantity(
    session: AsyncSession,
    user: User,
    item_id: int,
    quantity: int,
    approval_required: bool,
) -> int:
    """Set an exact quantity (0 removes the line). Returns the resulting quantity."""
    wholesale = is_wholesale(user, approval_required)
    stmt = (
        select(CartItem)
        .where(CartItem.id == item_id, CartItem.user_id == user.telegram_id)
        .options(*_cart_options())
    )
    item = (await session.scalars(stmt)).first()
    if item is None:
        raise CartError("item_missing")
    if quantity <= 0:
        await session.delete(item)
        await session.flush()
        return 0
    if quantity > MAX_QUANTITY:
        raise CartError("invalid_quantity")
    product = item.product
    if not public_product_available(product):
        raise CartError("unavailable")
    if product.sold_out_override or item.variant is None or item.variant.stock <= 0:
        raise CartError("sold_out")
    min_qty = min_quantity(product, wholesale)
    if quantity < min_qty:
        raise CartError("moq", min_qty=min_qty)
    if quantity > item.variant.stock:
        raise CartError("stock", available=item.variant.stock)
    item.quantity = quantity
    await session.flush()
    return quantity


async def remove_cart_item(session: AsyncSession, user_id: int, item_id: int) -> bool:
    item = (
        await session.scalars(
            select(CartItem).where(CartItem.id == item_id, CartItem.user_id == user_id)
        )
    ).first()
    if item is None:
        return False
    await session.delete(item)
    await session.flush()
    return True


async def clear_cart(session: AsyncSession, user_id: int) -> None:
    await session.execute(delete(CartItem).where(CartItem.user_id == user_id))
    await session.flush()


def _notice(code: str, item: CartItem, **extra: object) -> dict:
    product = item.product
    return {
        "code": code,
        "product_id": product.id,
        "name_am": product.name_am,
        "name_en": product.name_en,
        **extra,
    }


async def validate_and_fix_cart(
    session: AsyncSession, user: User, approval_required: bool
) -> tuple[CartView, list[dict]]:
    """Remove unavailable lines and trim quantities to current stock.

    Lines below the applicable MOQ are left in place and flagged in the returned view
    so the customer can decide to increase or remove them.
    """
    wholesale = is_wholesale(user, approval_required)
    items = await _load_items(session, user.telegram_id)
    notices: list[dict] = []
    for item in items:
        product = item.product
        variant = item.variant
        min_qty = min_quantity(product, wholesale)
        unavailable = (
            not public_product_available(product)
            or product.sold_out_override
            or variant is None
            or variant.stock <= 0
        )
        if unavailable:
            notices.append(_notice("removed", item, old=item.quantity))
            await session.delete(item)
            continue
        if item.quantity > variant.stock:
            if variant.stock >= min_qty:
                old = item.quantity
                item.quantity = variant.stock
                notices.append(_notice("reduced", item, old=old, quantity=variant.stock))
            else:
                notices.append(_notice("removed", item, old=item.quantity))
                await session.delete(item)
    await session.flush()
    view = await get_cart_view(session, user, approval_required)
    return view, notices


def notice_name(notice: dict, lang: str) -> str:
    return notice.get("name_am") if lang == "am" else notice.get("name_en") or notice.get("name_am") or ""

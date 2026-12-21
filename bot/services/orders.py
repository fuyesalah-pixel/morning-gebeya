"""Checkout, order lifecycle, order history and bulk quote requests."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.constants import ADDIS_SUBCITIES, ORDER_STATUSES, ORDER_TRANSITIONS, OTHER_REGION
from bot.models import BulkRequest, CartItem, Category, Order, OrderItem, Product, ProductVariant, User
from bot.services.cart import validate_and_fix_cart
from bot.services.pricing import (
    is_wholesale,
    min_quantity,
    public_product_available,
    unit_price,
    variant_plain_label,
)
from bot.services.settings import enabled_payment_methods
from bot.utils import clean_text, normalize_phone, utcnow_naive

ZERO = Decimal("0.00")


class OrderError(Exception):
    def __init__(self, code: str, **context: object) -> None:
        super().__init__(code)
        self.code = code
        self.context = context


@dataclass
class CheckoutData:
    name: str
    phone: str
    delivery_type: str
    city: str | None
    address: str | None
    payment_method: str
    payment_proof: str | None = None


@dataclass
class OrderPage:
    orders: list[Order] = field(default_factory=list)
    page: int = 1
    pages: int = 1
    total: int = 0
    status: str | None = None


def delivery_fee_for(settings_map: dict, delivery_type: str, city: str | None) -> Decimal:
    if delivery_type == "pickup":
        return ZERO
    if city == OTHER_REGION:
        raw = settings_map.get("other_region_delivery_fee", "300")
    else:
        raw = settings_map.get("delivery_fee", "150")
    try:
        return Decimal(str(raw)).quantize(Decimal("0.01"))
    except Exception:
        return ZERO


def _cart_raw_options():
    return (
        selectinload(CartItem.product).selectinload(Product.variants),
        selectinload(CartItem.product).selectinload(Product.category).selectinload(Category.parent),
        selectinload(CartItem.variant),
    )


def _notice(code: str, product: Product, **extra: object) -> dict:
    return {
        "code": code,
        "product_id": product.id,
        "name_am": product.name_am,
        "name_en": product.name_en,
        **extra,
    }


async def create_order(
    session: AsyncSession,
    user: User,
    checkout: CheckoutData,
    settings_map: dict,
) -> Order:
    """Validate cart against live DB data, reserve stock and persist the order.

    Raises OrderError with code ``cart_changed`` (after committing cart fixes) when
    the customer must review changes before ordering, or other codes for blocking
    validation failures.
    """
    name = clean_text(checkout.name, 120)
    phone = normalize_phone(checkout.phone)
    if len(name) < 2:
        raise OrderError("invalid_name")
    if phone is None:
        raise OrderError("invalid_phone")
    if checkout.delivery_type not in {"delivery", "pickup"}:
        raise OrderError("invalid_delivery")
    city = clean_text(checkout.city, 120) if checkout.city else None
    address = clean_text(checkout.address, 500) if checkout.address else None
    if checkout.delivery_type == "delivery" and (not city or not address):
        raise OrderError("invalid_address")
    if checkout.delivery_type == "pickup":
        city = None
        address = None
    if checkout.payment_method not in enabled_payment_methods(settings_map):
        raise OrderError("invalid_payment")

    approval_required = bool(settings_map.get("trader_approval_required", True))
    wholesale = is_wholesale(user, approval_required)
    buyer_type = "trader" if wholesale else "individual"

    stmt = (
        select(CartItem)
        .where(CartItem.user_id == user.telegram_id)
        .options(*_cart_raw_options())
        .order_by(CartItem.id.asc())
    )
    items = list((await session.scalars(stmt)).all())
    if not items:
        raise OrderError("empty_cart")

    changes: list[dict] = []
    problems: list[dict] = []
    valid: list[tuple[CartItem, Decimal]] = []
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
            changes.append(_notice("removed", product, old=item.quantity))
            await session.delete(item)
            continue
        if item.quantity < min_qty:
            problems.append(
                {
                    "product_id": product.id,
                    "name_am": product.name_am,
                    "name_en": product.name_en,
                    "min_qty": min_qty,
                    "quantity": item.quantity,
                }
            )
            continue
        if item.quantity > variant.stock:
            if variant.stock >= min_qty:
                old = item.quantity
                item.quantity = variant.stock
                changes.append(_notice("reduced", product, old=old, quantity=variant.stock))
            else:
                changes.append(_notice("removed", product, old=item.quantity))
                await session.delete(item)
                continue
        valid.append((item, unit_price(product, wholesale, item.quantity)))
    await session.flush()

    if changes:
        await session.commit()
        raise OrderError("cart_changed", notices=changes)
    if problems:
        raise OrderError("cart_problems", problems=problems)
    if not valid:
        raise OrderError("empty_cart")

    subtotal = sum((price * item.quantity for item, price in valid), ZERO).quantize(Decimal("0.01"))
    fee = delivery_fee_for(settings_map, checkout.delivery_type, city)
    total = (subtotal + fee).quantize(Decimal("0.01"))

    order = Order(
        order_no=f"TMP-{uuid.uuid4().hex[:28]}",
        user_id=user.telegram_id,
        user=user,
        buyer_type=buyer_type,
        status="new",
        delivery_type=checkout.delivery_type,
        city=city,
        address=address,
        contact_name=name,
        contact_phone=phone,
        payment_method=checkout.payment_method,
        payment_proof=checkout.payment_proof,
        subtotal=subtotal,
        delivery_fee=fee,
        total=total,
        items=[],
    )
    session.add(order)
    await session.flush()
    order.order_no = f"MG-{order.id:06d}"

    race = False
    for item, price in valid:
        product = item.product
        result = await session.execute(
            update(ProductVariant)
            .where(ProductVariant.id == item.variant_id, ProductVariant.stock >= item.quantity)
            .values(stock=ProductVariant.stock - item.quantity)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            race = True
            break
        order.items.append(
            OrderItem(
                product_id=product.id,
                variant_id=item.variant_id,
                product_name_am=product.name_am,
                product_name_en=product.name_en,
                product_code=product.code,
                variant_label=variant_plain_label(item.variant),
                quantity=item.quantity,
                unit_price=price,
            )
        )

    if race:
        # A concurrent order took the last pieces: roll back, repair the cart and
        # ask the customer to review it.
        await session.rollback()
        fresh_user = await session.get(User, user.telegram_id)
        notices: list[dict] = []
        if fresh_user is not None:
            _view, notices = await validate_and_fix_cart(session, fresh_user, approval_required)
        await session.commit()
        raise OrderError("cart_changed", notices=notices)

    await session.flush()
    await session.execute(delete(CartItem).where(CartItem.user_id == user.telegram_id))

    user.name = name
    user.phone = phone
    if checkout.delivery_type == "delivery":
        user.saved_city = city
        user.saved_address = address
    await session.flush()
    return order


def validate_transition(current: str, new: str) -> None:
    if current == new:
        raise OrderError("same_status")
    if new not in ORDER_TRANSITIONS.get(current, set()):
        raise OrderError("invalid_transition", current=current, new=new)


async def change_order_status(
    session: AsyncSession, order: Order, new_status: str, *, reason: str | None = None
) -> Order:
    validate_transition(order.status, new_status)
    cancel_reason = clean_text(reason, 300) or None
    if new_status == "cancelled" and not cancel_reason:
        raise OrderError("reason_required")
    order.status = new_status
    if new_status == "cancelled":
        order.cancel_reason = cancel_reason
    order.updated_at = utcnow_naive()
    await session.flush()
    return order


def _order_load_options():
    return (
        selectinload(Order.items),
        selectinload(Order.user),
    )


async def get_order(session: AsyncSession, order_id: int) -> Order | None:
    stmt = select(Order).where(Order.id == order_id).options(*_order_load_options())
    return (await session.scalars(stmt)).first()


async def list_user_orders(session: AsyncSession, user_id: int, limit: int = 10) -> list[Order]:
    stmt = (
        select(Order)
        .where(Order.user_id == user_id)
        .options(*_order_load_options())
        .order_by(Order.created_at.desc(), Order.id.desc())
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())


async def get_user_order(session: AsyncSession, user_id: int, order_id: int) -> Order | None:
    stmt = (
        select(Order)
        .where(Order.id == order_id, Order.user_id == user_id)
        .options(*_order_load_options())
    )
    return (await session.scalars(stmt)).first()


async def list_orders_admin(
    session: AsyncSession,
    status: str | None = None,
    page: int = 1,
    page_size: int = 6,
) -> OrderPage:
    if status not in ORDER_STATUSES:
        status = None
    count_stmt = select(func.count()).select_from(Order)
    stmt = select(Order)
    if status:
        count_stmt = count_stmt.where(Order.status == status)
        stmt = stmt.where(Order.status == status)
    total = int((await session.scalar(count_stmt)) or 0)
    pages = max(1, math.ceil(total / page_size)) if total else 1
    page = max(1, min(page, pages))
    stmt = (
        stmt.options(*_order_load_options())
        .order_by(Order.created_at.desc(), Order.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    orders = list((await session.scalars(stmt)).all())
    return OrderPage(orders=orders, page=page, pages=pages, total=total, status=status)


async def create_bulk_request(
    session: AsyncSession, user: User, product_or_category: str, quantity: int, notes: str | None
) -> BulkRequest:
    details = (
        f"Product/Category: {clean_text(product_or_category, 120)}\n"
        f"Quantity: {quantity}\n"
        f"Notes: {clean_text(notes, 300) or '-'}"
    )
    request = BulkRequest(user_id=user.telegram_id, user=user, details=details, status="new")
    session.add(request)
    await session.flush()
    return request


async def get_bulk_request(session: AsyncSession, request_id: int) -> BulkRequest | None:
    stmt = select(BulkRequest).where(BulkRequest.id == request_id).options(selectinload(BulkRequest.user))
    return (await session.scalars(stmt)).first()


async def list_bulk_requests(
    session: AsyncSession, page: int = 1, page_size: int = 6
) -> tuple[list[BulkRequest], int, int, int]:
    total = int((await session.scalar(select(func.count()).select_from(BulkRequest))) or 0)
    pages = max(1, math.ceil(total / page_size)) if total else 1
    page = max(1, min(page, pages))
    stmt = (
        select(BulkRequest)
        .options(selectinload(BulkRequest.user))
        .order_by(BulkRequest.created_at.desc(), BulkRequest.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list((await session.scalars(stmt)).all()), page, pages, total


"""Checkout, stock reservation, order status transitions and order numbers."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from bot.models import CartItem, Order, ProductVariant
from bot.services.cart import add_to_cart
from bot.services.orders import (
    CheckoutData,
    OrderError,
    change_order_status,
    create_order,
    delivery_fee_for,
    get_order,
    list_user_orders,
)


def checkout(**overrides) -> CheckoutData:
    data = dict(
        name="Abebe Bikila",
        phone="0912345678",
        delivery_type="delivery",
        city="Bole",
        address="Near Bole church, blue gate",
        payment_method="cod",
    )
    data.update(overrides)
    return CheckoutData(**data)


async def _cart(session, user, product, qty=2):
    await add_to_cart(session, user, product.id, product.variants[0].id, qty, True)
    await session.commit()


async def test_delivery_fee_rules(settings_map):
    assert delivery_fee_for(settings_map, "pickup", None) == Decimal("0.00")
    assert delivery_fee_for(settings_map, "delivery", "Bole") == Decimal("150.00")
    assert delivery_fee_for(settings_map, "delivery", "Other region") == Decimal("300.00")


async def test_create_order_retail(session, sample_product, individual, settings_map):
    await _cart(session, individual, sample_product, qty=2)
    order = await create_order(session, individual, checkout(), settings_map)
    await session.commit()

    assert order.order_no == f"MG-{order.id:06d}"
    assert order.buyer_type == "individual"
    assert order.status == "new"
    assert order.subtotal == Decimal("2000.00")
    assert order.delivery_fee == Decimal("150.00")
    assert order.total == Decimal("2150.00")
    assert order.contact_phone == "+251912345678"
    assert len(order.items) == 1
    assert order.items[0].unit_price == Decimal("1000.00")
    assert order.items[0].quantity == 2

    stock = await session.scalar(
        select(ProductVariant.stock).where(ProductVariant.id == sample_product.variants[0].id)
    )
    assert stock == 18
    cart_count = await session.scalar(select(func.count()).select_from(CartItem))
    assert cart_count == 0
    assert individual.phone == "+251912345678"
    assert individual.saved_city == "Bole"


async def test_create_order_trader_uses_tier_price(session, sample_product, trader, settings_map):
    await _cart(session, trader, sample_product, qty=12)
    order = await create_order(
        session, trader, checkout(delivery_type="pickup", city=None, address=None, payment_method="telebirr"),
        settings_map,
    )
    await session.commit()
    assert order.buyer_type == "trader"
    assert order.subtotal == Decimal("9000.00")  # 12 * 750
    assert order.delivery_fee == Decimal("0.00")
    assert order.total == Decimal("9000.00")


async def test_pending_trader_checked_out_as_individual(session, sample_product, trader, settings_map):
    trader.trader_status = "pending"
    await session.flush()
    await _cart(session, trader, sample_product, qty=1)
    order = await create_order(session, trader, checkout(), settings_map)
    await session.commit()
    assert order.buyer_type == "individual"
    assert order.subtotal == Decimal("1000.00")


async def test_stock_drop_reduces_quantity_and_raises(session, sample_product, individual, settings_map):
    await _cart(session, individual, sample_product, qty=5)
    variant = await session.get(ProductVariant, sample_product.variants[0].id)
    variant.stock = 3
    await session.commit()

    with pytest.raises(OrderError) as exc:
        await create_order(session, individual, checkout(), settings_map)
    assert exc.value.code == "cart_changed"
    notices = exc.value.context["notices"]
    assert notices[0]["code"] == "reduced" and notices[0]["quantity"] == 3
    line = await session.scalar(select(CartItem))
    assert line is not None and line.quantity == 3


async def test_moq_problem_blocks_checkout_without_mutation(session, sample_product, trader, settings_map):
    await add_to_cart(session, trader, sample_product.id, sample_product.variants[0].id, 5, True)
    await session.commit()
    trader.trader_status = "approved"
    # Simulate an MOQ that increased after the item was added to the cart.
    sample_product.moq = 10
    await session.commit()

    with pytest.raises(OrderError) as exc:
        await create_order(session, trader, checkout(), settings_map)
    assert exc.value.code == "cart_problems"
    assert exc.value.context["problems"][0]["min_qty"] == 10
    assert await session.scalar(select(func.count()).select_from(Order)) == 0


async def test_invalid_inputs_rejected(session, sample_product, individual, settings_map):
    await _cart(session, individual, sample_product, qty=1)
    for bad, code in [
        (checkout(name="A"), "invalid_name"),
        (checkout(phone="12345"), "invalid_phone"),
        (checkout(city="", address=""), "invalid_address"),
        (checkout(payment_method="bitcoin"), "invalid_payment"),
    ]:
        with pytest.raises(OrderError) as exc:
            await create_order(session, individual, bad, settings_map)
        assert exc.value.code == code


async def test_empty_cart_rejected(session, individual, settings_map):
    with pytest.raises(OrderError) as exc:
        await create_order(session, individual, checkout(), settings_map)
    assert exc.value.code == "empty_cart"


async def test_status_transitions(session, sample_product, individual, settings_map):
    await _cart(session, individual, sample_product, qty=1)
    order = await create_order(session, individual, checkout(), settings_map)
    await session.commit()

    await change_order_status(session, order, "confirmed")
    with pytest.raises(OrderError) as exc:
        await change_order_status(session, order, "delivered")
    assert exc.value.code == "invalid_transition"
    assert order.status == "confirmed"

    await change_order_status(session, order, "shipped")
    await change_order_status(session, order, "delivered")
    assert order.status == "delivered"
    with pytest.raises(OrderError) as exc:
        await change_order_status(session, order, "cancelled", reason="late")
    assert exc.value.code == "invalid_transition"


async def test_cancel_requires_reason_and_keeps_status(session, sample_product, individual, settings_map):
    await _cart(session, individual, sample_product, qty=1)
    order = await create_order(session, individual, checkout(), settings_map)
    await session.commit()
    with pytest.raises(OrderError) as exc:
        await change_order_status(session, order, "cancelled", reason="   ")
    assert exc.value.code == "reason_required"
    assert order.status == "new"
    await change_order_status(session, order, "cancelled", reason="Customer requested")
    await session.commit()

    loaded = await get_order(session, order.id)
    assert loaded is not None
    assert loaded.status == "cancelled"
    assert loaded.cancel_reason == "Customer requested"
    assert [o.id for o in await list_user_orders(session, individual.telegram_id)] == [order.id]

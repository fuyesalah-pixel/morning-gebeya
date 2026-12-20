"""Validation, parsing, pricing, MOQ and cart rules."""

from __future__ import annotations

from decimal import Decimal

import pytest

from bot.models import User
from bot.services.cart import CartError, add_to_cart, get_cart_view, update_cart_quantity
from bot.services.pricing import is_wholesale, min_quantity, unit_price
from bot.utils import money, normalize_phone, parse_int, parse_money, tier_price


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0912345678", "+251912345678"),
        ("0712345678", "+251712345678"),
        ("+251912345678", "+251912345678"),
        ("+251712345678", "+251712345678"),
        ("251912345678", "+251912345678"),
        ("09 12 34 56 78", "+251912345678"),
        ("091234567", None),
        ("09123456789", None),
        ("0812345678", None),
        ("abc", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_phone(raw, expected):
    assert normalize_phone(raw) == expected


def test_parse_money_and_int():
    assert parse_money("1,500") == Decimal("1500.00")
    assert parse_money("ETB 99.5") == Decimal("99.50")
    assert parse_money("0") is None
    assert parse_money("0", allow_zero=True) == Decimal("0.00")
    assert parse_money("-5") is None
    assert parse_money("abc") is None
    assert parse_money("NaN") is None
    assert parse_int("12", minimum=1, maximum=100) == 12
    assert parse_int("0", minimum=1) is None
    assert parse_int("x") is None
    assert money(Decimal("1234.5")) == "1,234.50"


def test_wholesale_pricing_rules():
    retail = User(telegram_id=1, buyer_type="individual")
    pending = User(telegram_id=2, buyer_type="trader", trader_status="pending")
    approved = User(telegram_id=3, buyer_type="trader", trader_status="approved")

    assert not is_wholesale(retail, True)
    assert not is_wholesale(pending, True)
    assert is_wholesale(approved, True)
    assert is_wholesale(pending, False)


def test_unit_price_tiers_and_moq(sample_product):
    wholesale = True
    assert min_quantity(sample_product, False) == 1
    assert min_quantity(sample_product, wholesale) == 5
    assert unit_price(sample_product, False, 3) == Decimal("1000.00")
    assert unit_price(sample_product, wholesale, 5) == Decimal("800.00")
    assert unit_price(sample_product, wholesale, 12) == Decimal("750.00")
    assert tier_price(sample_product, 50) == Decimal("750.00")


async def test_trader_cannot_add_below_moq(session, sample_product, trader):
    variant = sample_product.variants[0]
    with pytest.raises(CartError) as exc:
        await add_to_cart(session, trader, sample_product.id, variant.id, 3, True)
    assert exc.value.code == "moq"
    assert exc.value.context["min_qty"] == 5


async def test_trader_wholesale_cart_price_and_stock_cap(session, sample_product, trader):
    variant = sample_product.variants[0]
    item = await add_to_cart(session, trader, sample_product.id, variant.id, 5, True)
    assert item.quantity == 5
    with pytest.raises(CartError) as exc:
        await add_to_cart(session, trader, sample_product.id, variant.id, 16, True)
    assert exc.value.code == "stock"
    assert exc.value.context["available"] == 20

    view = await get_cart_view(session, trader, True)
    assert len(view.lines) == 1
    assert view.lines[0].unit_price == Decimal("800.00")
    assert view.subtotal == Decimal("4000.00")


async def test_pending_trader_gets_retail_price(session, sample_product, trader):
    trader.trader_status = "pending"
    await session.flush()
    variant = sample_product.variants[0]
    await add_to_cart(session, trader, sample_product.id, variant.id, 1, True)
    view = await get_cart_view(session, trader, True)
    assert view.lines[0].unit_price == Decimal("1000.00")
    assert view.lines[0].min_qty == 1


async def test_individual_can_add_one_and_update_quantity(session, sample_product, individual):
    variant = sample_product.variants[0]
    item = await add_to_cart(session, individual, sample_product.id, variant.id, 1, True)
    assert await update_cart_quantity(session, individual, item.id, 19, True) == 19
    with pytest.raises(CartError) as exc:
        await update_cart_quantity(session, individual, item.id, 21, True)
    assert exc.value.code == "stock"
    assert await update_cart_quantity(session, individual, item.id, 0, True) == 0
    view = await get_cart_view(session, individual, True)
    assert view.is_empty


async def test_out_of_stock_variant_rejected(session, sample_product, individual):
    variant = sample_product.variants[0]
    variant.stock = 0
    await session.flush()
    with pytest.raises(CartError) as exc:
        await add_to_cart(session, individual, sample_product.id, variant.id, 1, True)
    assert exc.value.code == "sold_out"

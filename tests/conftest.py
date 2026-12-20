"""Shared test fixtures: isolated SQLite database per test."""

from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.db import Base, create_engine, create_session_factory
from bot.models import Category, Product, User
from bot.services.catalog import ProductInput, create_category, create_product


@pytest_asyncio.fixture
async def engine(tmp_path):
    db_path = tmp_path / "test.db"
    eng = create_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session(engine) -> AsyncSession:
    factory = create_session_factory(engine)
    async with factory() as s:
        yield s


@pytest.fixture
def settings_map() -> dict:
    return {
        "trader_approval_required": True,
        "order_mode": "in_bot",
        "delivery_fee": "150",
        "other_region_delivery_fee": "300",
        "payment_methods": ["cod", "telebirr", "cbe_birr", "bank_transfer"],
        "telebirr_number": "0912345678",
        "cbe_birr_number": "0912345678",
        "bank_details": "CBE 1000123456789",
        "sales_agent_username": "",
    }


async def get_product(session: AsyncSession, product_id: int) -> Product:
    stmt = (
        select(Product)
        .where(Product.id == product_id)
        .options(
            selectinload(Product.variants),
            selectinload(Product.media),
            selectinload(Product.category).selectinload(Category.parent),
        )
    )
    product = (await session.scalars(stmt)).one()
    return product


@pytest_asyncio.fixture
async def sample_product(session: AsyncSession) -> Product:
    cat = await create_category(session, None, "አልባሳት", "Clothing")
    sub = await create_category(session, cat.id, "የወንዶች", "Men's")
    product = await create_product(
        session,
        ProductInput(
            category_id=sub.id,
            name_am="ሸሚዝ",
            name_en="Shirt",
            description="Cotton shirt",
            brand="Test",
            retail_price="1000",
            wholesale_price="800",
            moq=5,
            stock=20,
            sizes=["M", "L"],
            colors=["Blue", "White"],
            price_tiers=[
                {"min_qty": 5, "price": "800"},
                {"min_qty": 12, "price": "750"},
            ],
        ),
    )
    await session.commit()
    return await get_product(session, product.id)


@pytest_asyncio.fixture
async def individual(session: AsyncSession) -> User:
    user = User(
        telegram_id=1001,
        name="Abebe",
        language="en",
        buyer_type="individual",
        trader_status="none",
    )
    session.add(user)
    await session.commit()
    return user


@pytest_asyncio.fixture
async def trader(session: AsyncSession) -> User:
    user = User(
        telegram_id=2002,
        name="Kebede",
        language="en",
        buyer_type="trader",
        trader_status="approved",
        shop_name="Kebede Shop",
    )
    session.add(user)
    await session.commit()
    return user

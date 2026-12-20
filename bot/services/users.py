"""User, admin and trader-application services."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models import Admin, BulkRequest, CartItem, Order, OrderItem, User
from bot.utils import clean_text


async def get_or_create_user(
    session: AsyncSession, telegram_id: int, full_name: str | None, default_language: str = "am"
) -> User:
    user = await session.get(User, telegram_id)
    if user is None:
        user = User(
            telegram_id=telegram_id,
            name=clean_text(full_name, 120) or None,
            language=default_language,
            trader_status="none",
        )
        session.add(user)
        await session.flush()
    return user


async def get_admin(session: AsyncSession, telegram_id: int) -> Admin | None:
    return await session.get(Admin, telegram_id)


async def bootstrap_admins(session: AsyncSession, owner_ids: Iterable[int]) -> None:
    existing = set((await session.scalars(select(Admin.telegram_id))).all())
    for tg_id in owner_ids:
        if tg_id not in existing:
            session.add(Admin(telegram_id=tg_id, role="owner"))
    await session.flush()


async def list_pending_traders(session: AsyncSession) -> list[User]:
    stmt = (
        select(User)
        .where(User.buyer_type == "trader", User.trader_status == "pending")
        .order_by(User.created_at.asc(), User.telegram_id.asc())
    )
    return list((await session.scalars(stmt)).all())


async def set_trader_status(session: AsyncSession, user: User, status: str) -> None:
    user.trader_status = status
    await session.flush()


async def broadcast_recipients(session: AsyncSession, audience: str) -> list[int]:
    stmt = select(User.telegram_id).where(User.buyer_type.is_not(None))
    if audience == "traders":
        stmt = stmt.where(User.buyer_type == "trader")
    elif audience == "individuals":
        stmt = stmt.where(User.buyer_type == "individual")
    stmt = stmt.order_by(User.telegram_id.asc())
    return list((await session.scalars(stmt)).all())


async def delete_user_data(session: AsyncSession, user: User) -> None:
    """Permanently erase a customer's personal data, orders, cart and requests."""
    tg_id = user.telegram_id
    order_ids = list((await session.scalars(select(Order.id).where(Order.user_id == tg_id))).all())
    if order_ids:
        await session.execute(delete(OrderItem).where(OrderItem.order_id.in_(order_ids)))
        await session.execute(delete(Order).where(Order.id.in_(order_ids)))
    await session.execute(delete(CartItem).where(CartItem.user_id == tg_id))
    await session.execute(delete(BulkRequest).where(BulkRequest.user_id == tg_id))
    await session.delete(user)
    await session.flush()

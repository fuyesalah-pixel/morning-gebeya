"""Admin reports: sales periods, top products, buyer mix and low stock."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models import Order, OrderItem, Product, ProductVariant
from bot.utils import utcnow_naive


@dataclass
class PeriodStats:
    orders: int = 0
    revenue: Decimal = Decimal("0.00")


@dataclass
class TopProduct:
    product_id: int
    name_am: str | None
    name_en: str | None
    quantity: int
    revenue: Decimal


@dataclass
class BuyerSplit:
    buyer_type: str
    orders: int
    revenue: Decimal


@dataclass
class LowStockItem:
    product_id: int
    product_name_am: str
    product_name_en: str
    code: str
    size: str | None
    color: str | None
    stock: int


@dataclass
class ReportData:
    today: PeriodStats = field(default_factory=PeriodStats)
    week: PeriodStats = field(default_factory=PeriodStats)
    month: PeriodStats = field(default_factory=PeriodStats)
    top_products: list[TopProduct] = field(default_factory=list)
    buyer_split: list[BuyerSplit] = field(default_factory=list)
    low_stock: list[LowStockItem] = field(default_factory=list)
    generated_at_utc: datetime | None = None


def period_starts(tz_name: str, now_utc: datetime | None = None) -> dict[str, datetime]:
    """Return naive-UTC start instants for today, this week (Monday) and this month."""
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("UTC")
    now_utc = now_utc or utcnow_naive()
    local_now = now_utc.replace(tzinfo=timezone.utc).astimezone(tz)
    today_local = datetime.combine(local_now.date(), time.min, tzinfo=tz)
    week_local = datetime.combine(local_now.date() - timedelta(days=local_now.weekday()), time.min, tzinfo=tz)
    month_local = datetime.combine(local_now.date().replace(day=1), time.min, tzinfo=tz)
    return {
        "today": today_local.astimezone(timezone.utc).replace(tzinfo=None),
        "week": week_local.astimezone(timezone.utc).replace(tzinfo=None),
        "month": month_local.astimezone(timezone.utc).replace(tzinfo=None),
    }


async def _period_stats(session: AsyncSession, since: datetime) -> PeriodStats:
    stmt = select(func.count(Order.id), func.coalesce(func.sum(Order.total), 0)).where(
        Order.created_at >= since, Order.status != "cancelled"
    )
    orders, revenue = (await session.execute(stmt)).one()
    return PeriodStats(orders=int(orders or 0), revenue=Decimal(str(revenue or 0)).quantize(Decimal("0.01")))


async def build_report(
    session: AsyncSession,
    tz_name: str,
    low_stock_threshold: int = 5,
    now_utc: datetime | None = None,
) -> ReportData:
    starts = period_starts(tz_name, now_utc)
    report = ReportData(generated_at_utc=now_utc or utcnow_naive())
    report.today = await _period_stats(session, starts["today"])
    report.week = await _period_stats(session, starts["week"])
    report.month = await _period_stats(session, starts["month"])

    top_stmt = (
        select(
            OrderItem.product_id,
            func.max(OrderItem.product_name_am),
            func.max(OrderItem.product_name_en),
            func.sum(OrderItem.quantity),
            func.sum(OrderItem.quantity * OrderItem.unit_price),
        )
        .join(Order, Order.id == OrderItem.order_id)
        .where(Order.status != "cancelled")
        .group_by(OrderItem.product_id)
        .order_by(func.sum(OrderItem.quantity).desc())
        .limit(5)
    )
    for product_id, name_am, name_en, qty, revenue in (await session.execute(top_stmt)).all():
        report.top_products.append(
            TopProduct(
                product_id=int(product_id),
                name_am=name_am,
                name_en=name_en,
                quantity=int(qty or 0),
                revenue=Decimal(str(revenue or 0)).quantize(Decimal("0.01")),
            )
        )

    split_stmt = (
        select(Order.buyer_type, func.count(Order.id), func.coalesce(func.sum(Order.total), 0))
        .where(Order.status != "cancelled")
        .group_by(Order.buyer_type)
    )
    split_rows = {row[0]: row for row in (await session.execute(split_stmt)).all()}
    for buyer_type in ("individual", "trader"):
        row = split_rows.get(buyer_type)
        report.buyer_split.append(
            BuyerSplit(
                buyer_type=buyer_type,
                orders=int(row[1]) if row else 0,
                revenue=Decimal(str(row[2] if row else 0)).quantize(Decimal("0.01")),
            )
        )

    low_stmt = (
        select(ProductVariant, Product)
        .join(Product, Product.id == ProductVariant.product_id)
        .where(
            Product.active.is_(True),
            Product.sold_out_override.is_(False),
            ProductVariant.stock <= low_stock_threshold,
        )
        .order_by(ProductVariant.stock.asc(), Product.id.asc())
        .limit(10)
    )
    for variant, product in (await session.execute(low_stmt)).all():
        report.low_stock.append(
            LowStockItem(
                product_id=product.id,
                product_name_am=product.name_am,
                product_name_en=product.name_en,
                code=product.code,
                size=variant.size,
                color=variant.color,
                stock=variant.stock,
            )
        )
    return report

"""Catalog, category, product search and admin product persistence."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.constants import (
    ADMIN_PAGE_SIZE,
    CATALOG_PAGE_SIZE,
    MAX_MEDIA_PER_PRODUCT,
    MAX_VARIANTS_PER_PRODUCT,
)
from bot.models import CartItem, Category, OrderItem, Product, ProductMedia, ProductVariant
from bot.services.pricing import public_product_available, total_stock, unit_price
from bot.utils import clean_text

PRICE_BUCKETS: dict[int, tuple[Decimal | None, Decimal | None]] = {
    0: (None, None),
    1: (None, Decimal("1000")),
    2: (Decimal("1000"), Decimal("3000")),
    3: (Decimal("3000"), None),
}


@dataclass
class CatalogPage:
    products: list[Product] = field(default_factory=list)
    page: int = 1
    pages: int = 1
    total: int = 0
    sizes: list[str] = field(default_factory=list)
    colors: list[str] = field(default_factory=list)
    category: Category | None = None
    sort: str = "newest"
    in_stock: bool = False
    price_bucket: int = 0
    size_idx: int = 0
    color_idx: int = 0


@dataclass
class SearchPage:
    products: list[Product] = field(default_factory=list)
    page: int = 1
    pages: int = 1
    total: int = 0
    query: str = ""


def _load_options():
    return (
        selectinload(Product.variants),
        selectinload(Product.media),
        selectinload(Product.category).selectinload(Category.parent),
    )


# ---------------------------------------------------------------- categories


async def list_top_categories(session: AsyncSession, include_inactive: bool = False) -> list[Category]:
    stmt = select(Category).where(Category.parent_id.is_(None))
    if not include_inactive:
        stmt = stmt.where(Category.active.is_(True))
    stmt = stmt.order_by(Category.position.asc(), Category.id.asc())
    return list((await session.scalars(stmt)).all())


async def list_subcategories(
    session: AsyncSession, parent_id: int, include_inactive: bool = False
) -> list[Category]:
    stmt = select(Category).where(Category.parent_id == parent_id)
    if not include_inactive:
        stmt = stmt.where(Category.active.is_(True))
    stmt = stmt.order_by(Category.position.asc(), Category.id.asc())
    return list((await session.scalars(stmt)).all())


async def get_category(session: AsyncSession, category_id: int) -> Category | None:
    stmt = (
        select(Category)
        .where(Category.id == category_id)
        .options(selectinload(Category.parent))
    )
    return (await session.scalars(stmt)).first()


async def create_category(
    session: AsyncSession, parent_id: int | None, name_am: str, name_en: str
) -> Category:
    parent_cond = Category.parent_id.is_(None) if parent_id is None else Category.parent_id == parent_id
    stmt = select(func.max(Category.position)).where(parent_cond)
    max_pos = (await session.scalar(stmt)) or 0
    category = Category(
        parent_id=parent_id,
        name_am=clean_text(name_am, 120),
        name_en=clean_text(name_en, 120),
        position=int(max_pos) + 1,
        active=True,
    )
    session.add(category)
    await session.flush()
    return category


async def move_category(session: AsyncSession, category: Category, direction: int) -> bool:
    """Move a category up (-1) or down (+1) among its siblings."""
    sibling_cond = (
        Category.parent_id.is_(None)
        if category.parent_id is None
        else Category.parent_id == category.parent_id
    )
    stmt = select(Category).where(sibling_cond).order_by(
        Category.position.asc(), Category.id.asc()
    )
    siblings = list((await session.scalars(stmt)).all())
    ids = [c.id for c in siblings]
    if category.id not in ids:
        return False
    idx = ids.index(category.id)
    new_idx = idx + direction
    if new_idx < 0 or new_idx >= len(siblings):
        return False
    siblings[idx], siblings[new_idx] = siblings[new_idx], siblings[idx]
    for pos, sibling in enumerate(siblings):
        sibling.position = pos
    await session.flush()
    return True


# ---------------------------------------------------------------- catalog


def _in_price_bucket(price: Decimal, bucket: int) -> bool:
    low, high = PRICE_BUCKETS.get(bucket, (None, None))
    if low is not None and price < low:
        return False
    if high is not None and price >= high:
        return False
    return True


async def list_catalog_products(
    session: AsyncSession,
    category_id: int,
    *,
    page: int = 1,
    sort: str = "newest",
    in_stock: bool = False,
    price_bucket: int = 0,
    size_idx: int = 0,
    color_idx: int = 0,
    wholesale: bool = False,
    page_size: int = CATALOG_PAGE_SIZE,
) -> CatalogPage:
    category = await get_category(session, category_id)
    empty = CatalogPage(
        category=category, page=1, pages=1, total=0, sort=sort,
        in_stock=in_stock, price_bucket=price_bucket if price_bucket in PRICE_BUCKETS else 0,
        size_idx=0, color_idx=0,
    )
    if category is None or category.parent_id is None or not category.active:
        return empty
    if category.parent is None or not category.parent.active:
        return empty

    stmt = (
        select(Product)
        .where(Product.category_id == category_id, Product.active.is_(True))
        .options(*_load_options())
        .order_by(Product.created_at.desc(), Product.id.desc())
    )
    products = list((await session.scalars(stmt)).all())
    base_products = [p for p in products if public_product_available(p)]

    sizes = sorted({v.size for p in base_products for v in p.variants if v.size})
    colors = sorted({v.color for p in base_products for v in p.variants if v.color})
    size_idx = size_idx if 1 <= size_idx <= len(sizes) else 0
    color_idx = color_idx if 1 <= color_idx <= len(colors) else 0
    selected_size = sizes[size_idx - 1] if size_idx else None
    selected_color = colors[color_idx - 1] if color_idx else None
    if sort not in {"newest", "price_asc"}:
        sort = "newest"
    if price_bucket not in PRICE_BUCKETS:
        price_bucket = 0

    filtered: list[Product] = []
    for product in base_products:
        if in_stock or selected_size or selected_color:
            if product.sold_out_override:
                continue
            matching = [
                v for v in product.variants
                if v.stock > 0
                and (selected_size is None or v.size == selected_size)
                and (selected_color is None or v.color == selected_color)
            ]
            if not matching:
                continue
        if not _in_price_bucket(unit_price(product, wholesale, 1), price_bucket):
            continue
        filtered.append(product)

    if sort == "price_asc":
        filtered.sort(key=lambda p: (unit_price(p, wholesale, 1), p.id))
    else:
        filtered.sort(key=lambda p: (p.created_at, p.id), reverse=True)

    total = len(filtered)
    pages = max(1, math.ceil(total / page_size)) if total else 1
    page = max(1, min(page, pages))
    start = (page - 1) * page_size
    return CatalogPage(
        products=filtered[start:start + page_size],
        page=page,
        pages=pages,
        total=total,
        sizes=sizes,
        colors=colors,
        category=category,
        sort=sort,
        in_stock=in_stock,
        price_bucket=price_bucket,
        size_idx=size_idx,
        color_idx=color_idx,
    )


async def search_products(
    session: AsyncSession,
    query: str,
    *,
    page: int = 1,
    wholesale: bool = False,
    page_size: int = CATALOG_PAGE_SIZE,
) -> SearchPage:
    q = clean_text(query, 100)
    if not q:
        return SearchPage(page=1, pages=1, total=0, query=q)
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"
    stmt = (
        select(Product)
        .where(
            Product.active.is_(True),
            or_(
                Product.name_am.ilike(pattern, escape="\\"),
                Product.name_en.ilike(pattern, escape="\\"),
                Product.brand.ilike(pattern, escape="\\"),
                Product.code.ilike(pattern, escape="\\"),
                Product.description.ilike(pattern, escape="\\"),
            ),
        )
        .options(*_load_options())
        .order_by(Product.created_at.desc(), Product.id.desc())
    )
    rows = [p for p in (await session.scalars(stmt)).all() if public_product_available(p)]
    total = len(rows)
    pages = max(1, math.ceil(total / page_size)) if total else 1
    page = max(1, min(page, pages))
    start = (page - 1) * page_size
    return SearchPage(products=rows[start:start + page_size], page=page, pages=pages, total=total, query=q)


# ---------------------------------------------------------------- products


async def get_product(session: AsyncSession, product_id: int) -> Product | None:
    stmt = select(Product).where(Product.id == product_id).options(*_load_options())
    return (await session.scalars(stmt)).first()


async def list_products_admin(
    session: AsyncSession, page: int = 1, page_size: int = ADMIN_PAGE_SIZE
) -> tuple[list[Product], int, int, int]:
    total = int((await session.scalar(select(func.count()).select_from(Product))) or 0)
    pages = max(1, math.ceil(total / page_size)) if total else 1
    page = max(1, min(page, pages))
    stmt = (
        select(Product)
        .options(*_load_options())
        .order_by(Product.created_at.desc(), Product.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list((await session.scalars(stmt)).all()), page, pages, total


@dataclass
class ProductInput:
    category_id: int
    name_am: str
    name_en: str
    description: str | None
    brand: str | None
    retail_price: Decimal
    wholesale_price: Decimal
    moq: int
    stock: int
    sizes: list[str] = field(default_factory=list)
    colors: list[str] = field(default_factory=list)
    media: list[tuple[str, str]] = field(default_factory=list)  # (file_id, type)
    price_tiers: list[dict] = field(default_factory=list)


async def create_product(session: AsyncSession, data: ProductInput) -> Product:
    sizes = data.sizes[:10] or [""]
    colors = data.colors[:10] or [""]
    variants: list[ProductVariant] = []
    for size in sizes:
        for color in colors:
            if len(variants) >= MAX_VARIANTS_PER_PRODUCT:
                break
            variants.append(ProductVariant(size=size or None, color=color or None, stock=data.stock))
    media = [
        ProductMedia(telegram_file_id=file_id, type=media_type)
        for file_id, media_type in data.media[:MAX_MEDIA_PER_PRODUCT]
    ]
    product = Product(
        code=f"TMP-{uuid.uuid4().hex[:24]}",
        category_id=data.category_id,
        name_am=clean_text(data.name_am, 160),
        name_en=clean_text(data.name_en, 160),
        description=clean_text(data.description, 600) or None,
        brand=clean_text(data.brand, 120) or None,
        retail_price=data.retail_price,
        wholesale_price=data.wholesale_price,
        moq=data.moq,
        price_tiers=data.price_tiers or [],
        active=True,
        variants=variants,
        media=media,
    )
    session.add(product)
    await session.flush()
    product.code = f"MG-{product.id:04d}"
    await session.flush()
    return product


async def set_variant_stock(session: AsyncSession, product: Product, variant: ProductVariant, stock: int) -> None:
    variant.stock = stock
    if stock > 0 and product.sold_out_override:
        product.sold_out_override = False
    await session.flush()


async def toggle_sold_out(session: AsyncSession, product: Product) -> bool:
    product.sold_out_override = not product.sold_out_override
    await session.flush()
    return product.sold_out_override


async def toggle_product_active(session: AsyncSession, product: Product) -> bool:
    product.active = not product.active
    await session.flush()
    return product.active


async def add_product_media(session: AsyncSession, product: Product, file_id: str, media_type: str) -> bool:
    if len(product.media) >= MAX_MEDIA_PER_PRODUCT:
        return False
    product.media.append(ProductMedia(telegram_file_id=file_id, type=media_type))
    await session.flush()
    return True


async def clear_product_media(session: AsyncSession, product: Product) -> None:
    product.media.clear()
    await session.flush()


async def delete_product(session: AsyncSession, product: Product) -> str:
    """Hard-delete When there is no order history, otherwise hide and archive it."""
    has_orders = bool(
        await session.scalar(select(func.count()).select_from(OrderItem).where(OrderItem.product_id == product.id))
    )
    await session.execute(delete(CartItem).where(CartItem.product_id == product.id))
    if has_orders:
        product.active = False
        product.sold_out_override = True
        await session.flush()
        return "hidden"
    await session.delete(product)
    await session.flush()
    return "deleted"


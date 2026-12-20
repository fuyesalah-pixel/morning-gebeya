"""Idempotent sample data: 4 categories with sub-categories and 10 products.

Run after migrations:
    python -m scripts.seed
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import get_settings
from bot.db import create_engine, create_session_factory
from bot.models import Category, Product, ProductMedia
from bot.services.catalog import ProductInput, create_category, create_product

CATEGORIES: list[tuple[tuple[str, str], list[tuple[str, str]]]] = [
    (
        ("👕 አልባሳት", "👕 Clothing"),
        [("👔 የወንዶች አልባሳት", "👔 Men's"), ("👗 የሴቶች አልባሳት", "👗 Women's")],
    ),
    (
        ("📱 ኤሌክትሮኒክስ", "📱 Electronics"),
        [
            ("📞 ስልኮች", "📞 Phones"),
            ("💻 ላፕቶፖች", "💻 Laptops"),
            ("🎧 መለዋወጫዎች", "🎧 Accessories"),
        ],
    ),
    (
        ("👟 ጫማዎች", "👟 Shoes"),
        [("👞 የወንዶች ጫማ", "👞 Men's"), ("👠 የሴቶች ጫማ", "👠 Women's")],
    ),
    (
        ("💄 ኮስሜቲክስ", "💄 Cosmetics"),
        [
            ("🧴 የቆዳ እንክብካቤ", "🧴 Skincare"),
            ("🌸 ሽቶ", "🌸 Perfumes"),
            ("💋 ሜካፕ", "💋 Makeup"),
        ],
    ),
]

# (category_en, subcategory_en, payload)
PRODUCTS: list[tuple[str, str, dict]] = [
    (
        "👕 Clothing",
        "👔 Men's",
        {
            "name_am": "የወንዶች ቼክ ሸሚዝ",
            "name_en": "Men's Check Shirt",
            "description": "Cotton long-sleeve shirt with a modern check pattern. Comfortable for office and casual wear.",
            "brand": "Habesha Style",
            "retail_price": Decimal("1250"),
            "wholesale_price": Decimal("950"),
            "moq": 6,
            "stock": 15,
            "sizes": ["S", "M", "L", "XL"],
            "colors": ["Blue", "White"],
            "price_tiers": [
                {"min_qty": 6, "price": "950"},
                {"min_qty": 12, "price": "890"},
                {"min_qty": 36, "price": "820"},
            ],
        },
    ),
    (
        "👕 Clothing",
        "👗 Women's",
        {
            "name_am": "የሴቶች ረጅም ቀሚስ",
            "name_en": "Women's Long Dress",
            "description": "Elegant flowing dress made from breathable fabric. Perfect for events and everyday wear.",
            "brand": "Sheba Collection",
            "retail_price": Decimal("2100"),
            "wholesale_price": Decimal("1650"),
            "moq": 4,
            "stock": 10,
            "sizes": ["S", "M", "L"],
            "colors": ["Black", "Red", "Emerald"],
            "price_tiers": [
                {"min_qty": 4, "price": "1650"},
                {"min_qty": 12, "price": "1500"},
            ],
        },
    ),
    (
        "👟 Shoes",
        "👞 Men's",
        {
            "name_am": "የወንዶች ስኒከር ጫማ",
            "name_en": "Men's Sneakers",
            "description": "Lightweight everyday sneakers with cushioned sole and durable stitching.",
            "brand": "Addis Step",
            "retail_price": Decimal("3200"),
            "wholesale_price": Decimal("2600"),
            "moq": 6,
            "stock": 12,
            "sizes": ["39", "40", "41", "42", "43"],
            "colors": ["Black", "White"],
            "price_tiers": [
                {"min_qty": 6, "price": "2600"},
                {"min_qty": 12, "price": "2400"},
            ],
        },
    ),
    (
        "👟 Shoes",
        "👠 Women's",
        {
            "name_am": "የሴቶች ተረከዝ ጫማ",
            "name_en": "Women's Heels",
            "description": "Classic mid-heel shoes with a soft insole for all-day comfort.",
            "brand": "Addis Step",
            "retail_price": Decimal("2800"),
            "wholesale_price": Decimal("2200"),
            "moq": 6,
            "stock": 8,
            "sizes": ["36", "37", "38", "39"],
            "colors": ["Black", "Nude"],
            "price_tiers": [{"min_qty": 6, "price": "2200"}, {"min_qty": 12, "price": "2000"}],
        },
    ),
    (
        "📱 Electronics",
        "📞 Phones",
        {
            "name_am": "ስማርት ስልክ 128GB",
            "name_en": "Smartphone 128GB",
            "description": "6.6-inch display, 50MP camera, 5000mAh battery and dual SIM. 128GB storage.",
            "brand": "Tecno",
            "retail_price": Decimal("24500"),
            "wholesale_price": Decimal("22500"),
            "moq": 2,
            "stock": 20,
            "sizes": [],
            "colors": ["Black", "Blue"],
            "price_tiers": [{"min_qty": 2, "price": "22500"}, {"min_qty": 5, "price": "21800"}],
        },
    ),
    (
        "📱 Electronics",
        "💻 Laptops",
        {
            "name_am": "ላፕቶፕ 15 ኢንች",
            "name_en": "15-inch Laptop",
            "description": "15.6-inch Full HD laptop with 8GB RAM and 512GB SSD. Great for work and study.",
            "brand": "HP",
            "retail_price": Decimal("58000"),
            "wholesale_price": Decimal("54000"),
            "moq": 1,
            "stock": 10,
            "sizes": [],
            "colors": ["Silver"],
            "price_tiers": [{"min_qty": 3, "price": "52500"}],
        },
    ),
    (
        "📱 Electronics",
        "🎧 Accessories",
        {
            "name_am": "ብሉቱዝ ጆሮ ማዳመጫ",
            "name_en": "Bluetooth Headphones",
            "description": "Wireless over-ear headphones with noise isolation and 20-hour battery life.",
            "brand": "Anker",
            "retail_price": Decimal("3500"),
            "wholesale_price": Decimal("2800"),
            "moq": 5,
            "stock": 25,
            "sizes": [],
            "colors": ["Black", "White"],
            "price_tiers": [{"min_qty": 5, "price": "2800"}, {"min_qty": 12, "price": "2600"}],
        },
    ),
    (
        "💄 Cosmetics",
        "🧴 Skincare",
        {
            "name_am": "የፊት ማስተካከያ ሰረም",
            "name_en": "Face Vitamin C Serum",
            "description": "Brightening vitamin C serum with hyaluronic acid. 30ml bottle for daily use.",
            "brand": "Glow Ethiopia",
            "retail_price": Decimal("950"),
            "wholesale_price": Decimal("720"),
            "moq": 6,
            "stock": 30,
            "sizes": [],
            "colors": [],
            "price_tiers": [{"min_qty": 6, "price": "720"}, {"min_qty": 24, "price": "650"}],
        },
    ),
    (
        "💄 Cosmetics",
        "🌸 Perfumes",
        {
            "name_am": "የሴቶች ሽቶ 50ml",
            "name_en": "Women's Perfume 50ml",
            "description": "Long-lasting floral fragrance in an elegant 50ml bottle.",
            "brand": "Amber Rose",
            "retail_price": Decimal("1800"),
            "wholesale_price": Decimal("1400"),
            "moq": 6,
            "stock": 18,
            "sizes": [],
            "colors": [],
            "price_tiers": [{"min_qty": 6, "price": "1400"}, {"min_qty": 12, "price": "1300"}],
        },
    ),
    (
        "💄 Cosmetics",
        "💋 Makeup",
        {
            "name_am": "ማቅለሚያ ከንፈር ቀለም",
            "name_en": "Matte Lipstick Set",
            "description": "Set of 4 matte lipstick shades. Smooth application and long wear.",
            "brand": "Glow Ethiopia",
            "retail_price": Decimal("750"),
            "wholesale_price": Decimal("560"),
            "moq": 12,
            "stock": 40,
            "sizes": [],
            "colors": ["Red", "Pink", "Nude", "Berry"],
            "price_tiers": [{"min_qty": 12, "price": "560"}, {"min_qty": 36, "price": "500"}],
        },
    ),
]


async def _find_category(
    session: AsyncSession, parent_id: int | None, name_en: str
) -> Category | None:
    stmt = select(Category).where(Category.name_en == name_en)
    if parent_id is None:
        stmt = stmt.where(Category.parent_id.is_(None))
    else:
        stmt = stmt.where(Category.parent_id == parent_id)
    return (await session.scalars(stmt)).first()


PRODUCT_IMAGES: dict[str, list[str]] = {
    "Men's Check Shirt": [
        "https://images.unsplash.com/photo-1596755094514-f87e34085b2c?w=900&q=80&auto=format&fit=crop",
    ],
    "Women's Long Dress": [
        "https://images.unsplash.com/photo-1595777457583-95e059d581b8?w=900&q=80&auto=format&fit=crop",
    ],
    "Men's Sneakers": [
        "https://images.unsplash.com/photo-1542291026-7eec264c27ff?w=900&q=80&auto=format&fit=crop",
    ],
    "Women's Heels": [
        "https://images.unsplash.com/photo-1543163521-1bf539c55dd2?w=900&q=80&auto=format&fit=crop",
    ],
    "Smartphone 128GB": [
        "https://images.unsplash.com/photo-1511707171634-5f897ff02aa9?w=900&q=80&auto=format&fit=crop",
    ],
    "15-inch Laptop": [
        "https://images.unsplash.com/photo-1496181133206-80ce9b88a853?w=900&q=80&auto=format&fit=crop",
    ],
    "Bluetooth Headphones": [
        "https://images.unsplash.com/photo-1505740420928-5e560c06d30e?w=900&q=80&auto=format&fit=crop",
    ],
    "Face Vitamin C Serum": [
        "https://images.unsplash.com/photo-1620916566398-39f1143ab7be?w=900&q=80&auto=format&fit=crop",
    ],
    "Women's Perfume 50ml": [
        "https://images.unsplash.com/photo-1541643600914-78b084683601?w=900&q=80&auto=format&fit=crop",
    ],
    "Matte Lipstick Set": [
        "https://images.unsplash.com/photo-1586495777744-4413f21062fa?w=900&q=80&auto=format&fit=crop",
    ],
}


async def seed(session: AsyncSession) -> tuple[int, int]:
    """Ensure sample categories and products exist. Returns (categories_added, products_added)."""
    added_cats = 0
    added_products = 0
    lookup: dict[tuple[str, str | None], Category] = {}

    for (top_am, top_en), subs in CATEGORIES:
        top = await _find_category(session, None, top_en)
        if top is None:
            top = await create_category(session, None, top_am, top_en)
            added_cats += 1
        for sub_am, sub_en in subs:
            sub = await _find_category(session, top.id, sub_en)
            if sub is None:
                sub = await create_category(session, top.id, sub_am, sub_en)
                added_cats += 1
            lookup[(top_en, sub_en)] = sub
    await session.flush()

    for top_en, sub_en, payload in PRODUCTS:
        product = (await session.scalars(select(Product).where(Product.name_en == payload["name_en"]))).first()
        if product is None:
            category = lookup[(top_en, sub_en)]
            data = ProductInput(category_id=category.id, **payload)
            product = await create_product(session, data)
            added_products += 1
        # Attach seed images if product has no media yet.
        if product is not None:
            existing_media = await session.scalar(
                select(func.count()).select_from(ProductMedia).where(ProductMedia.product_id == product.id)
            )
            if not existing_media:
                for url in PRODUCT_IMAGES.get(payload["name_en"], []):
                    session.add(ProductMedia(product_id=product.id, telegram_file_id=url, type="photo"))
                await session.flush()

    await session.commit()
    return added_cats, added_products


async def main() -> None:
    settings = get_settings()
    engine = create_engine(settings.db_url)
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            cats, products = await seed(session)
        print(f"Seed complete: {cats} categories added, {products} products added.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

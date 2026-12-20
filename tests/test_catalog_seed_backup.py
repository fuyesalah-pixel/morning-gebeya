"""Catalog creation regression, admin product deletion and recurring tasks."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from bot.models import Product
from bot.services.catalog import (
    ProductInput,
    create_category,
    create_product,
    delete_product,
    list_catalog_products,
    search_products,
)


async def test_create_product_assigns_code_variants_and_is_searchable(session):
    cat = await create_category(session, None, "ጫማ", "Shoes")
    sub = await create_category(session, cat.id, "የወንዶች ጫማ", "Men's")
    product = await create_product(
        session,
        ProductInput(
            category_id=sub.id,
            name_am="ስኒከር",
            name_en="Runner Sneakers",
            description="Light shoes",
            brand="Addis",
            retail_price=Decimal("2500"),
            wholesale_price=Decimal("2000"),
            moq=6,
            stock=4,
            sizes=["40", "41"],
            colors=["Black", "White"],
        ),
    )
    await session.commit()
    assert product.code == f"MG-{product.id:04d}"
    loaded = (
        await session.scalars(
            select(Product)
            .where(Product.id == product.id)
            .options(selectinload(Product.variants), selectinload(Product.media))
        )
    ).one()
    assert len(loaded.variants) == 4
    assert all(v.stock == 4 for v in loaded.variants)

    page = await list_catalog_products(session, category_id=sub.id)
    assert page.total == 1 and page.products[0].id == product.id
    found = await search_products(session, "Runner")
    assert found.total == 1
    assert (await search_products(session, loaded.code)).total == 1


async def test_delete_product_hard_when_unused(session):
    cat = await create_category(session, None, "ሌላ", "Other")
    product = await create_product(
        session,
        ProductInput(
            category_id=cat.id,
            name_am="እቃ",
            name_en="Item",
            description=None,
            brand=None,
            retail_price="10",
            wholesale_price="8",
            moq=1,
            stock=2,
        ),
    )
    await session.commit()
    product = (
        await session.scalars(
            select(Product).where(Product.id == product.id).options(selectinload(Product.variants))
        )
    ).one()
    result = await delete_product(session, product)
    await session.commit()
    assert result == "deleted"
    assert await session.get(Product, product.id) is None


async def test_seed_script_is_idempotent(session):
    from scripts.seed import seed

    cats1, products1 = await seed(session)
    cats2, products2 = await seed(session)
    assert cats1 == 14 and products1 == 10
    assert cats2 == 0 and products2 == 0


async def test_sqlite_backup_creates_gzip_and_prunes(tmp_path, settings_map):
    from bot.backup import backup_once, prune_backups
    from bot.config import Settings

    db_path = tmp_path / "source.db"
    import sqlite3

    conn = sqlite3.connect(db_path)
    conn.execute("create table t (id integer primary key, name text)")
    conn.execute("insert into t (name) values ('morning')")
    conn.commit()
    conn.close()

    backup_dir = tmp_path / "backups"
    settings = Settings(
        db_url=f"sqlite+aiosqlite:///{db_path.as_posix()}",
        backup_dir=str(backup_dir),
        backup_keep_days=7,
    )
    out = backup_once(settings)
    assert out.exists() and out.name.startswith("morning_gebeya-") and out.suffix == ".gz"

    import gzip

    restored = tmp_path / "restored.db"
    with gzip.open(out, "rb") as f_in, restored.open("wb") as f_out:
        f_out.write(f_in.read())
    rconn = sqlite3.connect(restored)
    assert rconn.execute("select name from t").fetchall() == [("morning",)]
    rconn.close()

    old = backup_dir / "morning_gebeya-20000101-000000.db.gz"
    old.write_bytes(b"old")
    import os
    import time

    stale = time.time() - 86400 * 30
    os.utime(old, (stale, stale))
    assert prune_backups(backup_dir, 7) == 1
    assert not old.exists()

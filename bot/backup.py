"""Daily database backup CLI.

Usage:
    python -m bot.backup            # run one backup and exit
    python -m bot.backup --loop     # run forever (used by the Docker backup service)

SQLite uses the online backup API; PostgreSQL uses ``pg_dump``. Output is gzip-compressed
into BACKUP_DIR as ``morning_gebeya-YYYYmmdd-HHMMSS.sql.gz`` (or ``.db.gz`` for SQLite).
Old backups are pruned according to BACKUP_KEEP_DAYS.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bot.config import Settings, get_settings

logger = logging.getLogger("bot.backup")


def _sqlite_path(db_url: str) -> Path:
    raw = db_url.split("///", 1)[-1]
    if raw in {":memory:", ""}:
        raise ValueError("Cannot back up an in-memory SQLite database")
    return Path(raw).expanduser().resolve()


def _libpq_url(db_url: str) -> str:
    return db_url.replace("postgresql+asyncpg://", "postgresql://").replace(
        "postgresql+psycopg://", "postgresql://"
    )


def _backup_sqlite(db_url: str, destination: Path) -> None:
    source_path = _sqlite_path(db_url)
    if not source_path.exists():
        raise FileNotFoundError(f"SQLite database not found: {source_path}")
    with tempfile.TemporaryDirectory() as tmp:
        raw_copy = Path(tmp) / "backup.db"
        src = sqlite3.connect(str(source_path))
        dst = sqlite3.connect(str(raw_copy))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        with raw_copy.open("rb") as f_in, gzip.open(destination, "wb", compresslevel=6) as f_out:
            shutil.copyfileobj(f_in, f_out)


def _backup_postgres(db_url: str, destination: Path) -> None:
    pg_dump = shutil.which("pg_dump")
    if pg_dump is None:
        raise RuntimeError("pg_dump was not found. Install the PostgreSQL client tools.")
    url = _libpq_url(db_url)
    proc = subprocess.run(
        [pg_dump, "--no-owner", "--no-privileges", "--dbname", url],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=os.environ.copy(),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pg_dump failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
    with gzip.open(destination, "wb", compresslevel=6) as f_out:
        f_out.write(proc.stdout)


def prune_backups(backup_dir: Path, keep_days: int) -> int:
    if keep_days <= 0 or not backup_dir.exists():
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)
    removed = 0
    for path in backup_dir.iterdir():
        if not path.is_file() or not path.name.startswith("morning_gebeya-"):
            continue
        if path.suffix not in {".gz", ".sql", ".db"}:
            continue
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        if mtime < cutoff:
            try:
                path.unlink()
                removed += 1
            except OSError:
                logger.warning("Could not delete old backup %s", path)
    return removed


def backup_once(settings: Settings) -> Path:
    backup_dir = Path(settings.backup_dir).expanduser().resolve()
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    if settings.db_url.startswith("sqlite"):
        destination = backup_dir / f"morning_gebeya-{stamp}.db.gz"
        _backup_sqlite(settings.db_url, destination)
    elif settings.db_url.startswith("postgresql"):
        destination = backup_dir / f"morning_gebeya-{stamp}.sql.gz"
        _backup_postgres(settings.db_url, destination)
    else:
        raise ValueError(f"Unsupported DB_URL for backup: {settings.db_url}")
    removed = prune_backups(backup_dir, settings.backup_keep_days)
    logger.info("Backup written to %s (%d old files pruned)", destination, removed)
    print(f"Backup written: {destination} (pruned {removed})")
    return destination


async def backup_loop(settings: Settings) -> None:
    interval = max(300, int(settings.backup_interval_seconds))
    while True:
        try:
            backup_once(settings)
        except Exception:  # noqa: BLE001
            logger.exception("Scheduled backup failed")
        await asyncio.sleep(interval)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Morning Gebeya database backup")
    parser.add_argument("--loop", action="store_true", help="Run backups forever at BACKUP_INTERVAL_SECONDS")
    parser.add_argument("--once", action="store_true", help="Run one backup (default)")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        stream=sys.stdout,
    )
    settings = get_settings()
    if args.loop:
        try:
            asyncio.run(backup_loop(settings))
        except KeyboardInterrupt:
            return 0
        return 0
    try:
        backup_once(settings)
    except Exception as exc:  # noqa: BLE001
        logger.error("Backup failed: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

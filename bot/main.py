"""Application entry point: polling for development, webhook for production."""

from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from bot.config import Settings, get_settings
from bot.db import create_engine, create_session_factory
from bot.handlers import cart, catalog, checkout, common, customer, fallback, trader
from bot.handlers.admin import build_admin_router
from bot.middlewares import RateLimitMiddleware, UserSessionMiddleware, error_handler
from bot.services.settings import bootstrap_settings
from bot.services.users import bootstrap_admins

logger = logging.getLogger(__name__)


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        stream=sys.stdout,
    )
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)


def build_dispatcher(settings: Settings, session_factory) -> Dispatcher:
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage(), app_settings=settings)
    dp["app_settings"] = settings

    session_mw = UserSessionMiddleware(session_factory, settings.default_language)
    rate_mw = RateLimitMiddleware(bot)
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(session_mw)
        observer.outer_middleware(rate_mw)

    # Common handlers (start, cancel, reply buttons) must see updates first.
    dp.include_router(common.router)
    dp.include_router(build_admin_router())
    dp.include_router(customer.router)
    dp.include_router(cart.router)
    dp.include_router(checkout.router)
    dp.include_router(trader.router)
    dp.include_router(catalog.router)
    dp.include_router(fallback.router)
    dp.errors.register(error_handler)
    return dp


async def bootstrap(settings: Settings, session_factory) -> None:
    async with session_factory() as session:
        await bootstrap_admins(session, settings.admin_id_list)
        await bootstrap_settings(session, settings.initial_settings())
        await session.commit()


async def set_commands(bot: Bot) -> None:
    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Start / Menu"),
            BotCommand(command="cancel", description="Cancel current step"),
            BotCommand(command="admin", description="Admin panel (team only)"),
        ]
    )


async def run_polling(bot: Bot, dp: Dispatcher) -> None:
    await bot.delete_webhook(drop_pending_updates=False)
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


async def run_webhook(bot: Bot, dp: Dispatcher, settings: Settings) -> None:
    from aiohttp import web
    from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

    base = settings.webhook_url.rstrip("/")
    full_url = f"{base}{settings.webhook_path}"
    await bot.set_webhook(full_url, secret_token=settings.webhook_secret, drop_pending_updates=False)
    logger.info("Webhook set to %s", full_url)
    app = web.Application()
    SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=settings.webhook_secret).register(
        app, path=settings.webhook_path
    )
    setup_application(app, dp, bot=bot)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", settings.web_port)
    await site.start()
    logger.info("Webhook server listening on port %s", settings.web_port)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


async def main(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    setup_logging(settings.log_level)
    if not settings.bot_token:
        raise SystemExit("BOT_TOKEN is not set. Copy .env.example to .env and add your bot token.")
    engine = create_engine(settings.db_url)
    session_factory = create_session_factory(engine)
    await bootstrap(settings, session_factory)
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        dp = build_dispatcher(settings, session_factory)
        try:
            await set_commands(bot)
        except Exception:  # noqa: BLE001 - command hints are not critical to start
            logger.warning("Could not set bot commands", exc_info=True)
        if settings.use_webhook:
            await run_webhook(bot, dp, settings)
        else:
            await run_polling(bot, dp)
    finally:
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

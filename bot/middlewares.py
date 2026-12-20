"""Update-level middlewares: DB session, user loading, rate limiting and error handling."""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, ErrorEvent, Message, TelegramObject, Update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.i18n import t
from bot.keyboards.common import btn, kb
from bot.services.users import get_or_create_user

logger = logging.getLogger(__name__)


class UserSessionMiddleware(BaseMiddleware):
    """Open a session per update, load/create the customer and commit on success."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], default_language: str = "am") -> None:
        self.session_factory = session_factory
        self.default_language = default_language

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        from_user = data.get("event_from_user")
        if from_user is None or from_user.is_bot:
            return await handler(event, data)
        async with self.session_factory() as session:
            try:
                user = await get_or_create_user(
                    session, from_user.id, from_user.full_name, self.default_language
                )
                data["session"] = session
                data["user"] = user
                data["lang"] = user.language
                result = await handler(event, data)
                await session.commit()
                return result
            except Exception:
                await session.rollback()
                raise


class RateLimitMiddleware(BaseMiddleware):
    """Simple sliding-window per-user anti-spam for messages and callbacks."""

    def __init__(self, bot: Bot, limit: int = 25, window: float = 10.0, callback_limit: int = 30) -> None:
        self.bot = bot
        self.limit = limit
        self.window = window
        self.callback_limit = callback_limit
        self._hits: dict[tuple[int, str], deque[float]] = {}
        self._warned: dict[int, float] = {}

    def _blocked(self, key: tuple[int, str], limit: int) -> bool:
        now = time.monotonic()
        bucket = self._hits.setdefault(key, deque())
        while bucket and now - bucket[0] > self.window:
            bucket.popleft()
        if len(bucket) >= limit:
            return True
        bucket.append(now)
        if len(self._hits) > 10_000:
            for stale_key in list(self._hits)[:1000]:
                if stale_key != key:
                    self._hits.pop(stale_key, None)
        return False

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        from_user = data.get("event_from_user")
        if from_user is None or from_user.is_bot:
            return await handler(event, data)
        lang = data.get("lang", "am")
        if isinstance(event, CallbackQuery):
            if self._blocked((from_user.id, "cb"), self.callback_limit):
                try:
                    await event.answer(t(lang, "err.rate"), show_alert=True)
                except TelegramBadRequest:
                    pass
                return None
            return await handler(event, data)
        if isinstance(event, Message):
            if self._blocked((from_user.id, "msg"), self.limit):
                now = time.monotonic()
                if now - self._warned.get(from_user.id, 0.0) > self.window:
                    self._warned[from_user.id] = now
                    try:
                        await event.answer(t(lang, "err.rate"))
                    except TelegramBadRequest:
                        pass
                return None
        return await handler(event, data)


def error_fallback_kb(lang: str):
    return kb([[btn(t(lang, "common.home"), "menu:home")]])


async def error_handler(event: ErrorEvent, bot: Bot | None = None, session=None, lang: str = "en", **kwargs) -> bool:
    """Global fallback: log, then tell the user something went wrong with a Main Menu button."""
    exception = event.exception
    logger.error("Unhandled update error: %s", exception, exc_info=exception)
    update = getattr(event, "update", None)
    if session is not None:
        try:
            await session.rollback()
        except Exception:
            logger.exception("Rollback after handler error failed")
    lang = (lang or kwargs.get("lang") or "en")
    markup = error_fallback_kb(lang)
    if update is None:
        return True
    try:
        if isinstance(update, Update) and update.callback_query is not None:
            cq = update.callback_query
            try:
                await cq.answer(t(lang, "err.generic"), show_alert=True)
            except TelegramBadRequest:
                pass
            if cq.message is not None and bot is not None:
                try:
                    await bot.send_message(cq.message.chat.id, t(lang, "err.generic"), parse_mode="HTML", reply_markup=markup)
                except TelegramBadRequest:
                    pass
        elif getattr(update, "message", None) is not None and bot is not None:
            try:
                await bot.send_message(update.message.chat.id, t(lang, "err.generic"), parse_mode="HTML", reply_markup=markup)
            except TelegramBadRequest:
                pass
    except Exception:  # noqa: BLE001 - error handler must never raise
        logger.exception("Error handler failed")
    return True

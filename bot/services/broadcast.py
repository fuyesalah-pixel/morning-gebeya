"""Rate-limit friendly broadcast delivery with blocked-user handling."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup

logger = logging.getLogger(__name__)


@dataclass
class BroadcastResult:
    sent: int = 0
    blocked: int = 0
    failed: int = 0


async def run_broadcast(
    bot: Bot,
    recipients: list[int],
    text: str,
    *,
    parse_mode: str | None = "HTML",
    reply_markup: InlineKeyboardMarkup | None = None,
    photo_file_id: str | None = None,
    video_file_id: str | None = None,
    delay: float = 0.05,
    progress: Callable[[int, int], Awaitable[None]] | None = None,
) -> BroadcastResult:
    """Send a promotion to each recipient, never letting one failure stop the run."""
    result = BroadcastResult()
    total = len(recipients)
    for index, chat_id in enumerate(recipients, start=1):
        for attempt in range(2):
            try:
                if photo_file_id:
                    await bot.send_photo(
                        chat_id, photo_file_id, caption=text, parse_mode=parse_mode, reply_markup=reply_markup
                    )
                elif video_file_id:
                    await bot.send_video(
                        chat_id, video_file_id, caption=text, parse_mode=parse_mode, reply_markup=reply_markup
                    )
                else:
                    await bot.send_message(chat_id, text, parse_mode=parse_mode, reply_markup=reply_markup)
                result.sent += 1
                break
            except TelegramRetryAfter as exc:
                if attempt == 0:
                    await asyncio.sleep(float(exc.retry_after) + 0.5)
                    continue
                result.failed += 1
            except TelegramForbiddenError:
                result.blocked += 1
                break
            except TelegramAPIError as exc:
                logger.warning("Broadcast to %s failed: %s", chat_id, exc)
                result.failed += 1
                break
            except Exception:  # noqa: BLE001 - one bad recipient must not abort the broadcast
                logger.exception("Unexpected broadcast error for %s", chat_id)
                result.failed += 1
                break
        if progress is not None and (index % 25 == 0 or index == total):
            try:
                await progress(index, total)
            except Exception:  # noqa: BLE001 - progress reporting is best-effort
                logger.debug("Broadcast progress callback failed", exc_info=True)
        if index < total and delay > 0:
            await asyncio.sleep(delay)
    return result

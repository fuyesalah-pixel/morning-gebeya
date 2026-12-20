"""Admin authentication filter, /admin entry and home screen."""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import BaseFilter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.i18n import t
from bot.keyboards.admin import admin_home_kb
from bot.models import Admin, User
from bot.services.users import get_admin
from bot.ui import answer, show
from bot.utils import esc

logger = logging.getLogger(__name__)
router = Router(name="admin_common")


class IsAdmin(BaseFilter):
    async def __call__(self, event, session: AsyncSession, user: User | None = None):
        admin = await get_admin(session, event.from_user.id)
        if admin is None:
            return False
        return {"admin": admin}


async def ensure_owner(callback: CallbackQuery, session: AsyncSession, lang: str) -> bool:
    admin = await get_admin(session, callback.from_user.id)
    if admin is None or admin.role != "owner":
        await answer(callback, t(lang, "admin.owner_only"), alert=True)
        return False
    return True


def admin_home_text(user: User, admin: Admin, lang: str) -> str:
    return t(
        lang,
        "admin.home.title",
        name=esc(user.name or "Admin"),
        role=t(lang, f"admin.role.{admin.role}"),
    )


async def show_admin_home(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    lang: str,
    admin: Admin,
    state: FSMContext | None = None,
    *,
    notice: str | None = None,
) -> None:
    if state is not None:
        await state.clear()
    text = admin_home_text(user, admin, lang)
    if notice:
        text = notice + "\n\n" + text
    await show(callback, text, admin_home_kb(lang, admin.role))


@router.message(Command("admin"))
async def cmd_admin(message: Message, session: AsyncSession, user: User, lang: str, state: FSMContext) -> None:
    await state.clear()
    admin = await get_admin(session, message.from_user.id)
    if admin is None:
        await message.answer(t(lang, "admin.denied"))
        return
    await message.bot.send_message(
        message.chat.id,
        admin_home_text(user, admin, lang),
        parse_mode="HTML",
        reply_markup=admin_home_kb(lang, admin.role),
        disable_web_page_preview=True,
    )


@router.callback_query(F.data == "adm:home", IsAdmin())
async def cb_admin_home(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str, admin: Admin, state: FSMContext
) -> None:
    await answer(callback)
    await show_admin_home(callback, session, user, lang, admin, state)

"""Admin panel routers, assembled in a fixed order."""

from aiogram import Router

from bot.handlers.admin import common, management, orders, products


def build_admin_router() -> Router:
    router = Router(name="admin")
    router.include_router(common.router)
    router.include_router(products.router)
    router.include_router(orders.router)
    router.include_router(management.router)
    return router

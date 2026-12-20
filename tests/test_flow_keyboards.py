"""Key flow screens must expose the completion and navigation buttons."""

from __future__ import annotations

from bot.keyboards.admin import ap_media_kb, ap_preview_kb
from bot.keyboards.checkout import order_complete_kb
from bot.keyboards.customer import added_to_cart_kb, quantity_kb


def callbacks(markup) -> list[str]:
    return [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]


def test_post_product_buttons():
    added = added_to_cart_kb("en")
    assert "cart:checkout" in callbacks(added)
    assert all(len(row) <= 2 for row in added.inline_keyboard)

    quantity = quantity_kb("en", quantity=1, stock=12, min_qty=1)
    qty_callbacks = callbacks(quantity)
    assert "opt:qty:add:0" in qty_callbacks
    assert "opt:qty:buy:0" in qty_callbacks
    assert all(len(row) <= 2 for row in quantity.inline_keyboard)


def test_order_completion_buttons():
    done = callbacks(order_complete_kb("en", 42))
    assert "order:view:42" in done
    assert "orders:list" in done
    assert "ct:home" in done
    assert "menu:home" in done
    assert all(len(row) <= 2 for row in order_complete_kb("en", 42).inline_keyboard)


def test_admin_wizard_navigation_buttons():
    media = callbacks(ap_media_kb("en"))
    preview = callbacks(ap_preview_kb("en"))
    assert "ap:media_done" in media
    assert "ap:back" in media and "ap:cancel" in media
    assert "ap:publish" in preview
    assert "ap:back" in preview and "ap:cancel" in preview

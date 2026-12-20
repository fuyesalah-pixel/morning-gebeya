"""Finite state machine groups for all multi-step flows."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class TraderRegStates(StatesGroup):
    shop_name = State()
    phone = State()
    location = State()


class CheckoutStates(StatesGroup):
    saved = State()
    phone = State()
    name = State()
    delivery = State()
    city = State()
    address = State()
    payment = State()
    payment_proof = State()
    confirm = State()


class OptionsStates(StatesGroup):
    choosing = State()


class SearchStates(StatesGroup):
    waiting = State()


class BulkStates(StatesGroup):
    product = State()
    quantity = State()
    notes = State()
    confirm = State()


class AddProductStates(StatesGroup):
    category = State()
    subcategory = State()
    names = State()
    media = State()
    details = State()
    options = State()
    pricing = State()
    stock = State()
    confirm = State()


class EditProductStates(StatesGroup):
    value = State()
    media = State()


class CategoryStates(StatesGroup):
    name_am = State()
    name_en = State()


class OrderAdminStates(StatesGroup):
    note = State()
    cancel_reason = State()


class BroadcastStates(StatesGroup):
    message = State()


class AdminSettingStates(StatesGroup):
    value = State()

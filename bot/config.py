from __future__ import annotations

from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PAYMENT_METHOD_IDS = ("cod", "telebirr", "cbe_birr", "bank_transfer")
ORDER_MODES = ("in_bot", "redirect_to_agent")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    bot_token: str = ""
    db_url: str = "sqlite+aiosqlite:///./morning_gebeya.db"
    admin_ids: str = ""
    admin_group_id: int | None = None

    trader_approval_required: bool = True
    order_mode: Literal["in_bot", "redirect_to_agent"] = "in_bot"
    sales_agent_username: str = ""
    delivery_fee: Decimal = Decimal("150")
    other_region_delivery_fee: Decimal = Decimal("300")
    payment_methods: str = "cod,telebirr,cbe_birr,bank_transfer"
    telebirr_number: str = ""
    cbe_birr_number: str = ""
    bank_details: str = ""
    welcome_message: str = ""

    default_language: Literal["am", "en"] = "am"
    low_stock_threshold: int = Field(default=5, ge=0)
    timezone: str = "Africa/Addis_Ababa"

    use_webhook: bool = False
    webhook_url: str = ""
    webhook_path: str = "/webhook"
    webhook_secret: str = "change-me"
    web_port: int = 8080

    backup_dir: str = "./backups"
    backup_keep_days: int = 7
    backup_interval_seconds: int = 86400

    log_level: str = "INFO"

    @field_validator("admin_group_id", mode="before")
    @classmethod
    def _parse_admin_group_id(cls, value: object) -> int | None:
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        try:
            return int(str(value).strip())
        except (TypeError, ValueError) as exc:
            raise ValueError("must be a valid integer chat ID") from exc

    @field_validator("delivery_fee", "other_region_delivery_fee", mode="before")
    @classmethod
    def _parse_money(cls, value: object) -> Decimal:
        try:
            amount = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("must be a valid amount") from exc
        if amount < 0:
            raise ValueError("must not be negative")
        return amount.quantize(Decimal("0.01"))

    @field_validator("admin_ids", mode="before")
    @classmethod
    def _stringify_admin_ids(cls, value: object) -> str:
        if isinstance(value, (list, tuple, set)):
            return ",".join(str(v) for v in value)
        return str(value or "")

    @property
    def admin_id_list(self) -> list[int]:
        result: list[int] = []
        for chunk in self.admin_ids.replace(";", ",").split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            try:
                result.append(int(chunk))
            except ValueError:
                continue
        return result

    @property
    def payment_method_list(self) -> list[str]:
        parts = [p.strip().lower() for p in self.payment_methods.split(",")]
        return [p for p in PAYMENT_METHOD_IDS if p in parts] or ["cod"]

    @property
    def sales_agent_clean(self) -> str:
        return self.sales_agent_username.strip().lstrip("@")

    def initial_settings(self) -> dict[str, object]:
        """Values written into the settings table on first bootstrap."""
        return {
            "order_mode": self.order_mode,
            "trader_approval_required": self.trader_approval_required,
            "sales_agent_username": self.sales_agent_clean,
            "delivery_fee": str(self.delivery_fee),
            "other_region_delivery_fee": str(self.other_region_delivery_fee),
            "payment_methods": self.payment_method_list,
            "telebirr_number": self.telebirr_number.strip(),
            "cbe_birr_number": self.cbe_birr_number.strip(),
            "bank_details": self.bank_details.strip(),
            "welcome_message": self.welcome_message.strip(),
            "admin_group_id": self.admin_group_id,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

"""Domain constants shared across services and handlers."""

ADDIS_SUBCITIES: tuple[str, ...] = (
    "Addis Ketema",
    "Akaki Kaliti",
    "Arada",
    "Bole",
    "Gulele",
    "Kirkos",
    "Kolfe Keranio",
    "Lideta",
    "Nifas Silk-Lafto",
    "Lemi Kura",
    "Yeka",
)
OTHER_REGION = "Other region"

ORDER_STATUSES: tuple[str, ...] = ("new", "confirmed", "shipped", "delivered", "cancelled")
ORDER_TRANSITIONS: dict[str, set[str]] = {
    "new": {"confirmed", "cancelled"},
    "confirmed": {"shipped", "cancelled"},
    "shipped": {"delivered", "cancelled"},
    "delivered": set(),
    "cancelled": set(),
}
BULK_STATUSES: tuple[str, ...] = ("new", "contacted", "closed")

CATALOG_PAGE_SIZE = 5
ADMIN_PAGE_SIZE = 6
MAX_CART_LINES = 20
MAX_VARIANTS_PER_PRODUCT = 50
MAX_MEDIA_PER_PRODUCT = 10
MAX_PRICE_TIER_COUNT = 10

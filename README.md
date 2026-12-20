# Morning Gebeya Telegram Bot

A production-ready Telegram marketplace for Ethiopia, built with **Python 3.11+**, **aiogram 3**, **SQLAlchemy 2 (async)** and **Alembic**. Customers browse Clothing, Electronics, Shoes and Cosmetics, see retail or wholesale prices depending on their buyer type, and place orders without leaving Telegram. The Morning Gebeya team manages products, orders, traders, broadcasts, reports and settings from an in-Telegram admin panel.

Copy is Amharic-first with English labels in brackets; every string lives in `bot/locales/am.json` and `bot/locales/en.json`.

---

## 1. Features

### Customer experience
- `/start` → choose **Individual Buyer** or **Trader**. Returning users go straight to the main menu; buyer type can be switched from Settings.
- Persistent bottom reply keyboard (`🏠 Menu`, `🛒 Cart`) plus one-column/two-column inline menus.
- Database-backed top categories and sub-categories, fully editable by admins.
- Product browsing with 5 products per page, previous/next buttons, filters (size, color, price bucket, in-stock) and sorting (newest, price low→high).
- Product cards show photo/video (Telegram `file_id` reused, never re-uploaded), product code, description, brand, sizes, colors, stock status, retail or wholesale price, MOQ and price tiers.
- Variant picker (size, color, quantity stepper, quick ×12 buttons). Only in-stock options are shown.
- Persistent cart with live pricing, MOQ enforcement for approved traders, stock caps, block/unavailable detection and friendly notices.
- Fast checkout (4 steps max): phone (Telegram contact request or typed Ethiopian number), name (prefilled from Telegram), delivery/pickup (Addis Ababa sub-cities, other region, landmark or Telegram location), payment (COD, Telebirr, CBE Birr, Bank Transfer with screenshot upload).
- Saved details are offered with one tap on the next order; order summary with Confirm / Edit / Cancel; order confirmation with tracking and automatic status updates (Confirmed → Shipped → Delivered, or Cancelled with reason).
- Trader bulk/quote request form forwarded to admins, and "Ask a Question" with the product code pre-filled for the sales agent.
- `ORDER_MODE` can be set to `redirect_to_agent`; "Order Now" and checkout then open the sales agent's chat with a pre-filled order message instead of placing the order in-bot.
- Typing indicators on slow operations; `/cancel`, Back and Main Menu always available.
- Privacy notice and **Delete my data** (permanently removes profile, cart, orders and bulk requests).

### Pricing and stock rules
- Every product stores `retail_price`, `wholesale_price`, `moq`, optional `price_tiers` and stock per variant.
- Individuals see retail prices and can order 1+. Approved traders see wholesale prices (lowest matching tier) and must meet MOQ. While a trader application is pending or rejected, retail prices apply.
- Prices are read from the database at checkout — callback data never carries prices.
- Stock is reserved atomically (`UPDATE ... WHERE stock >= qty`). If stock drops during checkout, the cart is repaired, committed and the customer is asked to review changes before confirming.

### Admin panel (`/admin`)
Access is limited to Telegram IDs in the `admins` table. Roles: **Owner** (full access) and **Staff** (products and orders only).
- **Add Product**: guided wizard with progress ("Step 2 of 4") — category → sub-category → name (AM/EN) → media → description → brand → sizes/colors → retail price → wholesale price → MOQ → stock → preview → Publish. Product codes are auto-generated (`MG-0001`).
- **Products**: searchable list, edit name/description/prices/stock/media, toggle Sold Out, hide/show, delete (hard delete when unused, hide otherwise so order history stays intact).
- **Orders**: filter by status with pagination, open an order to view items/contact/proof, change status (customer notified automatically), cancel with reason, add internal notes.
- **Instant order alerts**: sent to the admin group (`admin_group_id`) or each admin's DM with order details and **Confirm · Cancel · Contact Customer** buttons (and a tap-to-call phone link).
- **Trader approvals**: pending applications with Approve / Reject and automatic customer notification.
- **Categories**: add top-level or sub-categories (AM/EN names), rename, hide/show, move up/down.
- **Broadcast**: choose all users / traders / individuals, preview, then send in the background with rate limiting; blocked users and failures are counted and the status message updates when done.
- **Reports**: today/week/month orders and revenue (cancelled excluded), top products, trader vs individual split, low-stock alerts.
- **Bulk requests**: list and update status (New / Contacted / Closed).
- **Settings**: order mode, payment method toggles, delivery fees, Telebirr/CBE Birr numbers, bank details, sales agent username, trader approval toggle, welcome message, admin group, and order alerts.

### Technical
- Fully async; PostgreSQL in production (`asyncpg`), SQLite for local development (`aiosqlite`).
- Alembic migrations (`migrations/`), idempotent seed script.
- FSM flows (options, checkout, trader registration, bulk request, add/edit product, categories, broadcast, settings) with Cancel available.
- Locale JSON files, no hardcoded user copy.
- Per-user sliding-window rate limiting for messages and callbacks, global error handler with logging and a Main Menu fallback, handling of blocked users, expired buttons, duplicate taps and random text.
- Daily automated database backup module (`python -m bot.backup`) and a Docker `backup` service.
- Dockerfile and docker-compose (Postgres + bot + backup).

---

## 2. Project structure

```
bot/
  __main__.py            entry point (python -m bot)
  main.py                dispatcher, polling / webhook, bootstrap
  config.py              pydantic-settings environment config
  db.py                  async engine/session factory, Base
  models.py              SQLAlchemy models
  constants.py           domain constants and order transitions
  states.py              FSM states
  i18n.py                translation loader
  ui.py                  edit-in-place rendering, media cards, reply keyboards
  texts.py               message builders
  notifications.py       order alerts and customer status notifications
  middlewares.py         per-update session, user loading, rate limit, error handler
  backup.py              SQLite/PostgreSQL backup CLI
  locales/am.json        Amharic copy
  locales/en.json        English copy
  keyboards/             inline/reply keyboards (common, customer, checkout, admin)
  services/              settings, users, pricing, catalog, cart, orders, reports, broadcast
  handlers/
    common.py            /start, menu, language, cancel, reply keyboard
    catalog.py           categories, product list/card, filters, options, search
    cart.py              cart screen and mutations
    checkout.py          checkout FSM, order creation, summary, confirmation
    customer.py          orders, settings, help, privacy, buyer type
    trader.py            trader registration, bulk quote form
    fallback.py          random text / unknown commands
    admin/               common, products, orders, management
migrations/              Alembic env and versions
scripts/seed.py          sample categories and 10 products
tests/                   pytest suite
Dockerfile, docker-compose.yml, alembic.ini, requirements*.txt
```

---

## 3. Local setup

Requirements: Python 3.11+ (tested on 3.12), and optionally Docker.

```bash
# from the project folder (quote the path if it contains spaces)
python -m venv .venv
# Windows (Git Bash)
source .venv/Scripts/activate
# Linux/macOS
# source .venv/bin/activate

pip install -r requirements-dev.txt   # runtime deps + pytest
```

### Environment variables

Copy `.env.example` to `.env` and fill in the values:

| Variable | Description |
|---|---|
| `BOT_TOKEN` | Token from @BotFather (required) |
| `DB_URL` | `sqlite+aiosqlite:///./morning_gebeya.db` or `postgresql+asyncpg://user:pass@host:5432/db` |
| `ADMIN_IDS` | Comma-separated Telegram user IDs that become Owners on first start |
| `ADMIN_GROUP_ID` | Optional group chat ID for order alerts (bot must be in the group) |
| `TRADER_APPROVAL_REQUIRED` | `true`: traders wait for approval; `false`: instant wholesale access |
| `ORDER_MODE` | `in_bot` or `redirect_to_agent` |
| `SALES_AGENT_USERNAME` | Telegram username (with or without `@`) for questions/redirect orders |
| `DELIVERY_FEE`, `OTHER_REGION_DELIVERY_FEE` | Default delivery fees in ETB (pickup is free) |
| `PAYMENT_METHODS` | Comma-separated from `cod,telebirr,cbe_birr,bank_transfer` |
| `TELEBIRR_NUMBER`, `CBE_BIRR_NUMBER`, `BANK_DETAILS` | Payment instructions shown to customers |
| `WELCOME_MESSAGE` | Optional extra text appended to `/start` |
| `DEFAULT_LANGUAGE` | `am` or `en` for new users |
| `LOW_STOCK_THRESHOLD` | Stock at or below this is shown as "Few left" (default 5) |
| `TIMEZONE` | Reporting and timestamp timezone (default `Africa/Addis_Ababa`) |
| `USE_WEBHOOK`, `WEBHOOK_URL`, `WEBHOOK_PATH`, `WEBHOOK_SECRET`, `WEB_PORT` | Production webhook configuration |
| `BACKUP_DIR`, `BACKUP_KEEP_DAYS`, `BACKUP_INTERVAL_SECONDS` | Backup settings |
| `LOG_LEVEL` | Logging level (default `INFO`) |

Environment defaults are written to the `settings` table **once** on first start. After that, the admin Settings screen is the source of truth.

### Database, migrations and seed data

SQLite (development):

```bash
alembic upgrade head
python -m scripts.seed
python -m bot
```

PostgreSQL: set `DB_URL` in `.env`, create the database, then run the same three commands. The seed script is idempotent: re-running it adds only missing categories/products (4 top categories, 10 sub-categories, 10 products with variants, MOQ and price tiers; products have no media because admins upload real photos via Telegram).

### First admin

1. Find your Telegram user ID (for example via @userinfobot).
2. Put it in `ADMIN_IDS=123456789` in `.env` (multiple IDs comma-separated).
3. Start the bot; the ID is inserted into `admins` with role `owner`.
4. Send `/admin` in Telegram.

To add a **Staff** admin (products and orders only), insert into `admins`:

```sql
INSERT INTO admins (telegram_id, role) VALUES (123456789, 'staff')
ON CONFLICT (telegram_id) DO UPDATE SET role = 'staff';
```

Docker: `docker compose exec db psql -U morning -d morning_gebeya -c "..."`.

---

## 4. Running

- **Development / polling**: `python -m bot` (default `USE_WEBHOOK=false`).
- **Production / webhook**: set `USE_WEBHOOK=true`, `WEBHOOK_URL=https://your-domain.example`, `WEBHOOK_PATH=/webhook`, a strong `WEBHOOK_SECRET`, `WEB_PORT=8080`. Put a reverse proxy (Caddy/Nginx) in front of the container and forward `/webhook` to port 8080 with TLS.
- **Tests**: `python -m pytest -q`.

The FSM uses in-memory storage (aiogram `MemoryStorage`), which is suitable for a single long-running bot process. Restarting the process clears in-progress wizards only; carts, orders, profiles and settings are in the database. To scale horizontally, switch `MemoryStorage` to Redis storage and run a single webhook replica per bot token.

---

## 5. Docker deployment

```bash
cp .env.example .env
# edit .env: BOT_TOKEN, ADMIN_IDS, POSTGRES_PASSWORD, and for webhook set USE_WEBHOOK etc.
docker compose up -d --build
docker compose logs -f bot
```

`docker-compose.yml` starts:
- `db`: PostgreSQL 16 with a persistent `pgdata` volume and healthcheck.
- `bot`: builds the image, waits for Postgres, runs `alembic upgrade head`, seeds sample data (idempotent) and starts `python -m bot`.
- `backup`: same image, runs `python -m bot.backup --loop` (interval `BACKUP_INTERVAL_SECONDS`, default daily) writing gzip backups to the `./backups` host folder, pruning files older than `BACKUP_KEEP_DAYS`.

The compose file overrides `DB_URL` to point at the `db` service; `POSTGRES_DB`, `POSTGRES_USER` and `POSTGRES_PASSWORD` are read from `.env` (defaults are insecure — change them).

### VPS checklist
1. Create a small Ubuntu VPS, point a DNS record at it, install Docker Engine and the Compose plugin.
2. Clone/copy the project, create `.env`, set `BOT_TOKEN`, `ADMIN_IDS`, strong `POSTGRES_PASSWORD`, and `WEBHOOK_*` for production.
3. `docker compose up -d --build`; check `docker compose logs -f bot`.
4. Put Caddy or Nginx in front for HTTPS (for webhook mode) and forward the `WEB_PORT` port. For polling mode no inbound port is needed.
5. Schedule host-level snapshots of `./backups` (or copy them off-server) for disaster recovery. The container already creates daily database dumps.
6. Keep the host updated and restrict SSH access.

---

## 6. Backup and restore

- One-off backup: `python -m bot.backup` (SQLite uses the online backup API; PostgreSQL uses `pg_dump`, so `postgresql-client` must be installed).
- Continuous scheduler: `python -m bot.backup --loop`.
- Files are written to `BACKUP_DIR` as `morning_gebeya-YYYYmmdd-HHMMSS.db.gz` (SQLite) or `.sql.gz` (PostgreSQL). Files older than `BACKUP_KEEP_DAYS` are removed.

Restore examples:
```bash
# SQLite
gunzip -c backups/morning_gebeya-YYYYmmdd-HHMMSS.db.gz > morning_gebeya.db
# PostgreSQL
gunzip -c backups/morning_gebeya-YYYYmmdd-HHMMSS.sql.gz | docker compose exec -T db psql -U morning -d morning_gebeya
```

---

## 7. Admin user guide

1. **Open the panel**: send `/admin`. Staff only see Products and Orders.
2. **Add your first product**: `➕ Add Product` → pick a category → sub-category → type Amharic and English names → send photos/videos (or Done) → description → brand (or Skip) → sizes/colors (comma-separated, or Skip) → retail price → wholesale price → MOQ → stock per variant → review the preview → Publish. The code (e.g. `MG-0001`) is generated automatically. To change photos later, open the product → `🖼️ Media` → send new photos → Done (or Clear all).
3. **Manage products**: `✏️ Products` lists products in pages. Open a product to edit name, description, retail/wholesale price, stock (all variants or one variant), toggle Sold Out, hide/show, or delete. Products referenced by orders are hidden instead of hard-deleted to keep history.
4. **Handle orders**: `📋 Orders` → choose a filter (New, Confirmed, Shipped, Delivered, Cancelled) → open an order. Use `✅ Confirm`, `🚚 Mark Shipped`, `📦 Mark Delivered`, or `❌ Cancel` (a reason is required and is sent to the customer). You can also add an internal note. The customer receives an automatic status update.
5. **Instant alerts**: each new order sends an alert to `ADMIN_GROUP_ID` if configured, otherwise to every admin's DM. Use `✅ Confirm`, `❌ Cancel` (with reason) or `💬 Contact Customer` directly from the alert; the alert message updates with the new status.
6. **Approve traders**: `🏪 Traders` lists pending applications; open one and choose Approve or Reject. Approved traders immediately see wholesale prices and MOQ; rejected/pending traders see retail prices and a notice. Turn approval off in Settings if you want instant wholesale access.
7. **Categories**: `🗂️ Categories` → open a top category to rename it (AM/EN), hide/show, move up/down, or add a sub-category. Add new top-level categories from the list screen. Categories and sub-categories are stored in the database and appear on the customer main menu.
8. **Broadcast**: `📢 Broadcast` → choose All, Traders or Individuals → send the message text (optionally a photo/video with caption) → check the preview and recipient count → Send. Large audiences are processed in the background with Telegram rate limiting; the status message reports sent, blocked and failed counts.
9. **Reports**: `📊 Reports` shows today/week/month orders and revenue (cancelled excluded), top products, trader vs individual sales and low-stock products. Use `🔄 Refresh` to reload.
10. **Bulk requests**: `📦 Bulk Requests` lists trader quote requests; open one to see contact details and mark it Contacted or Closed.
11. **Settings** (`⚙️`, Owner only): switch order mode (`in_bot` vs `redirect_to_agent`), toggle payment methods, edit delivery fees, Telebirr number, CBE Birr number, bank details, sales agent username, trader approval toggle, welcome message and admin group chat ID. Payment method toggles and payment details are read live by checkout. For `redirect_to_agent`, set a sales agent username first.
12. **Admin group alerts**: add the bot to your team group, get the group's numeric chat ID (e.g. via `@userinfobot` or the Bot API `getUpdates`), and set it in Settings → Admin group. When empty, alerts go to admin DMs.
13. **Admin whitelist**: only IDs in `admins` can open `/admin`. Owner IDs come from `ADMIN_IDS`; add Staff with the SQL in section 3.

Currency is displayed in ETB. For privacy, admins only see customer data needed to fulfil orders (name, phone, delivery address, payment proof and order history).

---

## 8. Tests and verification

```bash
python -m pytest -q
```

The suite covers:
- locale key and placeholder parity between Amharic and English;
- Ethiopian phone normalization and money/int parsing;
- retail vs wholesale vs pending-trader pricing, MOQ and price tiers;
- cart MOQ/stock rules and quantity updates;
- checkout order creation, stock reservation, cart clearing, saved details, trader tiers, stock-drop repair, MOQ blocking, invalid inputs, status transitions and cancellation reasons;
- product creation code generation and catalog search; product deletion;
- seed script idempotency;
- SQLite gzip backup and retention pruning.

The manual end-to-end checklist is in [`TEST_CHECKLIST.md`](TEST_CHECKLIST.md).

---

## 9. Privacy and data deletion

- Only necessary data is stored: Telegram ID, name, phone, language, buyer type, shop name/location for traders, saved delivery city/address, cart lines, orders, and bulk requests.
- No payment card data is collected; payment proof screenshots are stored as Telegram `file_id` references.
- Customers can read the notice and choose **Delete my data** in Settings (or Help → Privacy). This permanently deletes their profile, cart, orders/order items and bulk requests.

---

## 10. Known limitations

- Media and payment proofs are Telegram `file_id`s; they are tied to the bot and cannot be exported outside Telegram.
- In-memory FSM storage means active wizards are lost on restart (see section 4).
- The live Telegram network interaction (real sends, contact request, group alerts) must be checked with a real `BOT_TOKEN` and admin IDs; the bundled automated tests exercise services, migrations, seed and fixtures without contacting Telegram.
- Staff accounts are managed through the database (`admins` table), not through an in-bot admin management screen.

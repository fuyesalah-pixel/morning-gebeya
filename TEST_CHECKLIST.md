# Morning Gebeya — Test Checklist

Use this checklist against a test bot token before going live. Automated checks (`python -m pytest -q`) cover pricing, cart, checkout, order status, catalog, seed and backup logic; the items below verify real Telegram interaction.

## Setup
- [ ] `alembic upgrade head` succeeds on a clean database.
- [ ] `python -m scripts.seed` creates 4 top categories, 10 sub-categories and 10 products; running it again adds 0.
- [ ] `.env` has `BOT_TOKEN`, `ADMIN_IDS` (your Telegram ID), and `SALES_AGENT_USERNAME` (for the agent flows).
- [ ] `python -m bot` starts without errors; `/admin` opens the admin home for your ID and is denied for non-admin IDs.

## 1. New user
- [ ] Send `/start` as a new user: welcome message appears with **Individual Buyer** and **Trader** buttons and a language toggle.
- [ ] Switch language to English and back to Amharic; buttons and text update and the reply keyboard (`🏠 Menu`, `🛒 Cart`) is present.
- [ ] Choose Individual Buyer: main menu shows the 4 categories, My Cart, My Orders, Search, Help and Settings.
- [ ] Double-tap a button quickly: no duplicate messages or errors.

## 2. Returning user
- [ ] Send `/start` again: the buyer-type step is skipped and the main menu opens directly.
- [ ] Settings → Switch buyer type changes the profile and shows the correct confirmation.
- [ ] Restart the bot process and send `/start`: profile, buyer type, cart and orders are preserved.

## 3. Categories and browsing
- [ ] Open Clothing → sub-categories appear (Men's, Women's); open one → product list shows max 5 per page, "Page 1 of N", ⬅️ Previous / Next ➡️.
- [ ] Empty sub-category shows the "Coming soon" text with a button to other categories.
- [ ] Filters (size, color, price bucket, in-stock) and sort (newest / price low-high) change the results; Clear filters resets them.
- [ ] Open a product with media: card shows photo, name, code, description, brand, sizes, colors, stock status and price; extra media and Back/Main Menu work.
- [ ] Back navigation edits the existing message instead of spamming new ones.

## 4. Trader vs individual pricing and MOQ
- [ ] As Individual Buyer: product card shows retail price only; 1 piece can be added to the cart.
- [ ] As a new Trader with `TRADER_APPROVAL_REQUIRED=true`: complete registration (shop, phone, location); you see a "pending approval" notice and retail prices.
- [ ] Admin → Traders: pending application appears; Approve → trader gets a notification.
- [ ] Approved trader reopens a product: wholesale price and MOQ are shown; price tiers appear if configured.
- [ ] Trader tries to add fewer than MOQ: friendly rejection message; adding exactly MOQ succeeds.
- [ ] Trader adds a quantity ≥ a higher price tier (e.g. ×12): cart line uses the tier price.
- [ ] Admin switches `Trader approval` off: a newly registered trader immediately gets wholesale pricing.
- [ ] Admin changes a product's retail price while it is in a cart: cart and checkout show the new DB price.
- [ ] Out-of-stock variant cannot be selected/added.

## 5. Cart
- [ ] Add multiple items, change quantity with ➕/➖, remove one with 🗑️, and Clear Cart (with confirmation).
- [ ] Cart totals equal sum of quantity × current unit price.
- [ ] Set a trader cart quantity below MOQ: cart flags the problem and Checkout is blocked with a clear message.
- [ ] Ask admin to reduce stock below cart quantity: on opening the cart/checkout the quantity is trimmed or the line removed, with a notice.
- [ ] Cart persists after closing Telegram and coming back.

## 6. Checkout (in-bot mode)
- [ ] "Use saved details" is offered when a previous name/phone/address exists; one tap fills them.
- [ ] Phone: tapping "Share my phone" sends a contact request; using your own contact fills a valid +251 number. Typed valid formats (`0912345678`, `0712345678`, `+251912345678`) work; invalid formats show an error and allow retry.
- [ ] Name: "Use [Telegram name]" works; typing another name works; 1-character name is rejected.
- [ ] Delivery: choose Delivery → Addis Ababa sub-city or Other region; landmark typed or Telegram location shared; a 2-character address is rejected. Pickup skips the address and has zero delivery fee.
- [ ] Payment: only enabled methods are shown. Telebirr/CBE Birr/Bank Transfer show the configured details and require a screenshot (photo/document); non-photo input is rejected with retry. COD skips the screenshot.
- [ ] Summary shows items, subtotal, delivery fee, total, contact and address. Edit changes one section and returns to the summary; Cancel exits cleanly.
- [ ] Confirm Order creates `MG-000123`-style order, clears the cart, saves details, and shows the confirmation with Track Order / Main Menu.
- [ ] If stock drops between reaching the summary and confirming, the customer is notified and shown the repaired cart instead of an over-sold order.
- [ ] Double-tapping Confirm does not create two orders.
- [ ] `/start` or `/cancel` mid-checkout cancels the flow and returns to the menu; random text during a step shows a helpful retry message.

## 7. Trader extras
- [ ] Trader main menu has "Bulk / Quote"; submit the form (product/category, quantity, notes) → confirmation shown; admin receives a bulk-request alert and sees it under Bulk Requests.
- [ ] "Ask a Question" on a product opens the sales agent chat with the product name and code pre-filled (or shows a clear message if no agent is configured).

## 8. Order tracking and notifications
- [ ] My Orders lists recent orders; opening one shows items, status, payment method, delivery info and a progress line.
- [ ] Admin changes status New → Confirmed → Shipped → Delivered: the customer receives a Telegram message at each step and My Orders reflects it.
- [ ] Admin cancels with a reason: customer receives the reason; cancelled order is terminal and cannot transition again.
- [ ] Admin adds an internal note: visible only in the admin order screen.
- [ ] Order alert in admin group / DMs includes order number, customer, phone, address, items, total, buyer type and payment method; Confirm / Cancel / Contact buttons work. Cancel from an alert asks for a reason.
- [ ] If the admin group ID is empty, alerts go to admin DMs.

## 9. Admin — add/edit product
- [ ] Add Product wizard: category → sub-category → AM name → EN name → photos/videos (Done) → description → brand (or Skip) → sizes/colors (or Skip) → retail → wholesale → MOQ → stock → preview → Publish.
- [ ] Wholesale price higher than retail is rejected; non-numeric price/stock/MOQ is rejected with retry.
- [ ] Publish creates a product with auto code `MG-0001` and it appears in the customer catalog and search.
- [ ] Edit name/description/retail/wholesale/stock (all or one variant), add/clear media: changes are visible to customers immediately.
- [ ] Toggle Sold Out shows "Sold out" to customers; turning it off restores stock status.
- [ ] Hide removes the product from the catalog; Show brings it back.
- [ ] Delete on a product with no orders removes it; delete on a product referenced by an order hides it and keeps order history intact.

## 10. Admin — categories, broadcast, reports, settings
- [ ] Add a top-level category and a sub-category; rename in AM and EN; hide/show; move up/down changes the customer menu order.
- [ ] Deleting/hiding a category hides its products from customers.
- [ ] Broadcast: select Traders → preview shows recipient count → Send → delivery arrives; blocked users are counted; progress/status message updates. Text over 800 chars is rejected.
- [ ] Reports: today/week/month figures match test orders, cancelled orders are excluded, top products and trader/individual split are correct, low-stock list matches products at/below threshold.
- [ ] Settings: toggle payment methods (cannot disable the last one), edit delivery fees, order mode, trader approval, agent username, welcome message, admin group; changes persist across restart and are reflected in customer flows.
- [ ] Redirect mode (`ORDER_MODE=redirect_to_agent`): "Order Now" and Checkout open the agent chat with a pre-filled message instead of creating an order.
- [ ] Staff admin (role `staff`): sees only Products and Orders; cannot access Traders, Categories, Broadcast, Reports or Settings.

## 11. Edge cases and resilience
- [ ] Send random text or an unknown command: friendly fallback with a Main Menu button, no crash.
- [ ] Tap an old/expired button from an earlier screen: clear "expired" alert or safe return to the menu, no traceback.
- [ ] User blocks the bot before a broadcast/status update: broadcast continues and counts the blocked user; admin sees a caution if a direct notification fails.
- [ ] Rapidly spam messages/callbacks: rate limit warning appears; normal use resumes after a few seconds.
- [ ] Trigger an unexpected error (e.g. temporarily break a handler or simulate a Telegram error): user sees "Something went wrong, please try again" with Main Menu; logs contain the traceback.

## 12. Privacy
- [ ] Help → Privacy shows the notice; Delete my data asks for confirmation.
- [ ] Confirm deletion: profile, cart, orders and bulk requests are removed from the database; the user can `/start` fresh.

## 13. Ops and deployment
- [ ] `docker compose up -d --build` starts db, bot and backup; logs show migrations + seed + bot start.
- [ ] `docker compose logs backup` shows a successful backup in `./backups`, and old backups are pruned per `BACKUP_KEEP_DAYS`.
- [ ] `python -m bot.backup` creates a gzip backup; restoring it into a fresh database works.
- [ ] Webhook mode (`USE_WEBHOOK=true` with HTTPS URL and secret) receives updates through the reverse proxy; polling mode starts cleanly with `USE_WEBHOOK=false`.

# carinfo-bot — Project Instructions

## Branching

**Push directly to `main`.** Do not create feature branches or PRs.
(If a session explicitly designates a working branch, use that branch instead and say so.)

> Last verified against the code: 2026-10-12. When you change behaviour, update the matching section here. **The code is the source of truth** — grep before trusting any table below.

---

## Architecture Overview

Israeli vehicle lookup service — Telegram Bot + React Mini App (WebApp), monetised by subscription plans, subscriptions, alert packs and digital products.

- **Backend**: FastAPI (`api.py`) + Telegram Bot (`bot.py`, python-telegram-bot 22, polling). One process: `python bot.py` starts uvicorn in a daemon thread next to the bot.
- **Database**: Turso (libsql / serverless SQLite) via `src/db.py::execute` (async; Turso **HTTP pipeline** transport when a remote URL+token are set — truly async, no GIL held, `execute_batch()` sends many statements in one request; libsql 6-thread pool remains the fallback for local file DBs, `DB_TRANSPORT=libsql`, and HTTP transport failures; positional `?` params, rows are **tuples**). `get_bot_setting` reads a 5 s in-memory snapshot of all of `bot_settings` (invalidated by `set_bot_setting`) — never add per-key SELECTs. Query count is the cost driver: batch with scalar sub-selects / `gather`.
- **Frontend**: React 18 + Vite (JS, no TypeScript, no router, no tests), built to `webapp/dist` and served by FastAPI at `/`.
- **Deployment**: Render.com, Docker (Python 3.12 + Node 20; `npm ci && npm run build` inside the image), port 8080, health check `/health`.
- **Data sources**: data.gov.il (vehicle registry, many resources), Yad2 (market price + new-listing alerts, geo-blocked outside Israel → proxy), car images (`image_api`).
- **Tests / CI**: `tests/` (stdlib unittest, local file DB) + `.github/workflows/ci.yml` (compileall, unit tests, webapp build on push to main). Deeper verification is still manual — see `.claude/skills/qa-verify-change`.

---

## Directory Structure

```
carinfo-bot/
├── api.py                  # FastAPI app: REST API + SPA serving (~2.5k lines)
├── bot.py                  # Telegram bot handlers + scheduled jobs (~2.75k lines)
├── requirements.txt  Dockerfile  Procfile(legacy)  render.yaml
├── cloudflare-worker.js    # Yad2 proxy worker (alt. to /yad2 endpoint)
├── data/users.json         # legacy user backup
├── uploads/                # admin-uploaded images, served at /uploads
├── .claude/                # project agents + skills (see "AI Team")
├── src/
│   ├── db.py               # connection, init_db(), core tables, bot_settings get/set
│   ├── users.py            # quota, subscribers/VIP groups, codes, referrals, admin_grant, stats, expiry
│   ├── packages.py         # packages CRUD + default seed
│   ├── products.py         # digital/physical products + stock units + delivery
│   ├── banners.py          # home/page banners
│   ├── payment_methods.py  # configurable payment methods (logo, url)
│   ├── admin_grants.py     # admin "benefit" presets (label + searches)
│   ├── garage.py           # owned vehicles, expenses, sale
│   ├── yad2.py             # Yad2 URL building + market price (cached) 
│   ├── yad2_models.json   # manufacturer→model→Yad2 ID map
│   ├── yad2_watcher.py     # new-listing alerts ("watches")
│   ├── pricing.py          # Levi list price vs Yad2 median (compare / compare_text), market_for_plate, premium_extras (PDF)
│   ├── insurance.py        # registered-insurer lookup via the operator's Car check API (/api/property-insurance-check, today's date)
│   ├── levi.py             # Levi Yitzhak price list: SMS login on the user's own account (API of the official app)
│   ├── formatter.py        # vehicle data → Telegram text (HTML)
│   ├── scheduled_broadcast.py  # broadcasts scheduled for a later date/time (table scheduled_broadcasts, atomic claim)
│   ├── reminders.py        # annual-test (טסט) reminders: table test_reminders, daily job logic
│   ├── mirror.py           # activity mirror: exact live copy of every private-chat action + bot reply (HTML, buttons, photos, tables) in one group topic (MirrorBot)
│   ├── rich.py             # sendRichMessage client (tables), gated by bot_settings.rich_messages_enabled
│   ├── messages.py         # ALL user/admin bot copy: HTML builders, personal tone, first-name greeting
│   ├── pdf_report.py       # PDF report (reportlab + python-bidi)
│   ├── plate_watch.py        # follow one vehicle: snapshot diff + daily change alerts
│   ├── price_history.py      # Yad2 median snapshots per make/model/year + trend
│   ├── costs.py              # licence fee (official Apr-2026 table), cost/km, annual cost, sale ad
│   ├── error_alerts.py       # throttled, secret-safe admin DMs for unhandled errors
│   ├── tickets.py  activity.py  cache.py(1h TTL)  
│   ├── notifier.py         # callback registry: api.py ↔ bot.py decoupling
│   └── api/{gov_api.py, image_api.py}
└── webapp/
    ├── vite.config.js
    └── src/
        ├── App.jsx  main.jsx  api.js  styles.css  vehicleNames.js
        ├── pages/   HomePage ReportPage PackagesPage PaymentPage ProfilePage OrdersPage
        │            HistoryPage GaragePage GarageHowItWorksPage WatchesPage ReferralPage
        │            TicketPage HowItWorksPage PrivacyPolicyPage AdminPage(~5.3k lines, lazy)
        ├── components/ BackButton BottomNav LicensePlate PageBanners QuotaProgressBar
        │               SkeletonCard VehicleLookupLoader
        └── utils/   marketPrice.js safeHtml.js time.js
```

---

## Database Schema

Created idempotently at startup (`init_db()` in `src/db.py` plus per-module `init_*`); columns are added later with `try: ALTER TABLE … ADD COLUMN`. Rows are read **by tuple index** — only ever append columns. See `.claude/skills/db-schema-change`.

### Users & access
| Table | Key columns | Purpose |
|-------|-------------|---------|
| **users** | user_id PK, username, full_name, searches_done, searches_quota, first_seen, last_seen, last_plate, blocked, quota_expires, channel, referred_by, **member_id**, **watch_quota**, **broadcast_consent** | Accounts + quota. `member_id` = sequential public id used in order refs. `watch_quota` = per-user override of alert limit |
| **user_groups** / **user_group_members** | (group_id,user_id) | Groups: `מנויים`, `מנהלים`, `VIP` (created on demand) |
| **codes** / **user_codes** | code PK, searches(=plan DAYS), unlimited, plan_id | Promo codes: `searches` is a number of plan DAYS; `unlimited` with 0 days = permanent plan; `plan_id` = which plan (NULL = default) |
| **grants** | user_id, granted_by, searches, note | Audit of admin/payment grants |
| **admin_grants** | label, searches(=days / −1 / −2 / 0), plan_id, display_order | Preset "benefits" the admin can grant: days of a chosen plan (not an audit log) |
| **referrals** | referrer_id, referee_id, bonus | Referral records |
| **search_history** | user_id, plate, searched_at | Lookup log |
| **vehicle_notes** | (user_id, plate), note | Private note per plate |

### Commerce
| Table | Key columns | Purpose |
|-------|-------------|---------|
| **packages** | id, label, searches, price, image_url, display_order, duration_months, features(JSON), chips(JSON), **package_type** (`searches`\|`alerts`\|`product`…), is_active | Plans. `searches=-1` → unlimited/monthly; `searches=0` = FREE card |
| **products** | name, description, price, delivery_type (`auto`\|manual), quantity_stock, availability_status (`available`\|`coming_soon`), features, is_active | Digital/other goods |
| **product_stock** | product_id, content, is_used, order_ref | Units for auto-delivery |
| **pending_payments** | ref UNIQUE, phone(=user_id), searches, price, label, duration_months, package_type, product_id, product_quantity | Awaiting admin approval |
| **paypal_transactions** | ref, user_id, amount, currency(ILS), label, searches, **status**, package_type, product_id, delivery_type, delivery_content, product_quantity | Order ledger. Statuses: `intent`→`created`→`completed`/`pending_delivery`/`declined`/`expired`/`user_cancelled` |
| **payment_methods** | name, logo_url, payment_url, active, requires_manual_approval | Shown in payment screen |
| **banners** | title, subtitle, icon, image_url, colors, link_type/value, placements(JSON), is_active | Promo banners per page |

### Features & support
| Table | Purpose |
|-------|---------|
| **owned_vehicles**, **owned_vehicle_expenses** | "Garage": cars the user bought (purchase/sale data, expenses) |
| **yad2_watches** | user_id, make, model, year, seen_ids, active — new-listing alerts |
| **plate_watches** | user_id, plate, label, snapshot(JSON), active — follow one vehicle; daily job diffs the registry snapshot (ownership/test/km/colour/inactive/scrapped/recalls/import/tag) and DMs changes. Premium (same `yad2_watch` gate), max 10/user |
| **yad2_price_history** | (make, model, year, recorded_on) PK, median, avg, listings — one snapshot/day recorded organically on fresh market fetches; trend needs ≥7 days span |
| **levi_sessions** | user_id PK, phone, uuid (device id sent to Levi), token (JWT, NULL until the SMS code is validated) — Levi Yitzhak login (`src/levi.py`) |
| **tickets**, **ticket_replies** | Support threads |
| **activity_log** | Audit log (event_type, user, description) |
| **sent_messages**, **broadcast_history** | Outbound DM / broadcast logs |
| **bot_settings** | key/value feature flags + config |

### bot_settings keys (defaults seeded in `init_db`)
| Key | Default | Purpose |
|-----|---------|---------|
| `maintenance` | 0 | Blocks lookups for non-admins when 1 (see Maintenance) |
| `welcome_premium_days` / `welcome_plan_id` | 7 / 0 | Trial days of a subscription plan (0 = default plan) a NEW user gets on join; 0 days = none. Replaces the old `free_searches` welcome quota |
| `referral_bonus` | 10 | Legacy, unused (referrals now give Premium days) |
| `referral_bonus_premium_days` | 7 | Premium days the referrer earns per new friend (any plan); 0 = no benefit. Referral rows store `bonus_days` |
| `referral_plan_id` | 0 | Plan the referrer's days belong to (0 = default plan) |
| `promo_searches` / `promo_plan_id` / `promo_duration_days` / `promo_is_subscriber` / `promo_label` / `promo_start` / `promo_end` | 0 / 0 / 30 / 0 / "" / "" / "" | Join promo. `promo_searches` is now only the on/off switch (0 = off); the benefit is `promo_duration_days` of plan `promo_plan_id` (0 days = permanent). Overrides the welcome trial while active |
| `global_unlimited_enabled` / `_start` / `_end` / `_label` | — | Admin's "unlimited for everyone" benefit (see VIP below) |
| `yad2_market_enabled` / `_public` / `_public_start` / `_public_end` / `_public_label` / `_groups` | 0 … [] | Market-price feature gate (see Feature access) |
| `yad2_watch_enabled` / `_public*` / `_groups` / `yad2_watch_max` | 0 … / 2 | New-listing alerts feature + default per-user limit |
| `pdf_report_enabled` / `pdf_report_public*` / `pdf_report_groups` | — | PDF report feature gate |
| `order_sequence` | 0 | Counter for order refs (`{member_id}-{seq:05d}`) |
| `test_reminders_enabled` | 0 | Daily 07:00 UTC job notifies 30/7/1/0 days before the test expires (`src/reminders.py`) for users who pressed the 🔔 button. Re-checks the registry before notifying and never notifies on unverified data; blocked-bot users are deactivated |
| `test_reminders_garage_sync` | 0 | Also auto-enrol every car in users' garages (no explicit consent, so off by default); reminders for sold/deleted cars are deactivated |
| `mirror_enabled` / `mirror_chat_id` / `mirror_thread_id` / `mirror_miniapp` | 0 / — / — / 1 | Activity mirror (`src/mirror.py`). Admin sends `/mirror_here` inside the target group topic → binds chat+topic and enables; `/mirror_off` disables; also a toggle in admin Settings / bot `/admin`. Never mirrors the admin's own chat or group chats; masks typed promo codes and delivered product content (`🔒 תוכן מוסתר`) |
| `insurance_enabled` / `insurance_public` / `_public_start` / `_public_end` / `_public_label` | 0 / 0 / "" / "" / "" | Result-card row "🛡 ביטוח צד ג׳ / מקיף" (insurer(s) where the car is insured today; `src/insurance.py` calls `INSURANCE_API_BASE`, default car-check-il.netlify.app) + button `ins|more|PLATE` for insurers not auto-checked. Same gate as Levi: `features.subscriber_feature_open` |
| `levi_enabled` / `levi_public` / `_public_start` / `_public_end` / `_public_label` | 0 / 0 / "" / "" / "" | Levi Yitzhak price check (admin → פיצ'רים card, same layout as the other features: master toggle → "פתוח לכולם" + label + dates → save). `levi_public` + date window opens it to non-subscribers too. For **subscribers** (quota −1 / מנויים / VIP; free users with searches left do NOT get it). Admin always. Gate = `features.levi_open` (not `feature_open`); toggle: admin → פיצ'רים card; `/api/user` returns `show_levi`. Result card (entitled users only): a "📗 מחירון לוי יצחק" row in the summary — verified → base price (6 s timeout) + button `levi|calc|PLATE` (שקלול מחיר: km → hands → ownership type per hand → `/main/get-price/`, payload mirrors the Android app; **verified 2026-11-04: the adjusted price matched the official Levi app** for the tested car (all hands incl. the current one in `ownersArr` as `id-2`, no time suffix)); not verified → "יש להתחבר" + button `levi|plate|PLATE` → intro + phone/SMS verification (`levi|go|PLATE`) → lookup; no search quota consumed |
| `rich_messages_enabled` | 0 | Send the lookup result card as a table via `sendRichMessage` (Bot API 10.1+, `src/rich.py`). Toggle: admin panel → Settings, or bot `/admin` → settings. Any API failure falls back to the classic HTML card |

---

## API Endpoints (api.py)

Auth: header `X-Init-Data` = Telegram WebApp initData, HMAC-validated with the bot token (`_get_user`, 401 if invalid). Admin = `user.id == ADMIN_TELEGRAM_ID` (`_require_admin`, 403). Handlers use lazy `from src.x import …`. The SPA catch-all must stay the **last** route; it returns JSON 404 for unknown `/api/*`, serves real files from `webapp/dist`, and an HTML 404 page (`_NOT_FOUND_HTML`) for any other path. In the app an unknown `?page=` shows the `notFound` screen.

### Public
`GET /health` (also HEAD) · `/api/version` (APP_VERSION, no-store) · `/api/packages` · `/api/payment-methods` · `/api/banners?page=` · `/api/products` · `GET /api/payment/cancel/{ref}` · `/yad2?secret=…&manufacturer=&model=&year=` (Yad2 proxy, secret-gated)

### User
| Area | Endpoints |
|------|-----------|
| Profile | `GET /api/user` (quota, flags `show_market_price/show_pdf_report/show_watch`, `is_subscriber`, `global_unlimited_active`, `watch_max`, labels…) · `/api/user/history` · `/api/user/orders` · `/api/user/referral` · `/api/user/referrals` |
| Vehicle | `GET /api/vehicle/{plate}` (logs a lookup, no quota, 404 not found) · `/api/vehicle/{plate}/pdf` · `/api/vehicle/{plate}/market-price` · `GET /api/vehicle/{plate}/levi` (+ `POST …/levi/calc`, `GET /api/levi/owners|status`, `POST /api/levi/send-sms|validate|logout`; gated by `levi_open` → 403 `locked`; `comparison` only for users who may see Yad2 market data) · `GET /api/vehicle/{plate}/insurance` (gated by `insurance_open`) · `GET/POST /api/notes/{plate}` |
| Payment | `POST /api/payment/initiate` (`package_id` XOR `product_id`, `quantity`, `intent_only`) · `POST /api/payment/promote` (intent→created + notify admin) |
| Garage | `GET/POST /api/user/garage` · `GET …/check/{plate}` · `PATCH/DELETE …/{id}` · `POST …/{id}/sell` · `POST …/{id}/expenses` · `DELETE …/{id}/expenses/{eid}` |
| Alerts | `GET /api/watches/makes`, `/api/watches/models` · `GET/POST /api/user/watches` · `DELETE …/{id}` · `PATCH …/{id}/toggle` · `GET/POST /api/user/plate-watches` · `DELETE …/{id}` (POST takes a plate or VIN) |
| Support | `POST/GET /api/tickets` · `GET /api/tickets/{id}` · `POST …/{id}/reply` · `POST /api/tickets/upload` (multipart `file`; png/jpg/webp/gif ≤5MB, magic-byte checked, no SVG → `{url:"/uploads/t….ext"}`; any signed-in user incl. admin). `create`/`reply` (user and admin) take an optional `image_url` (must be one of those uploads) and may be image-only; stored in `tickets.image_url` / `ticket_replies.image_url` |

### Admin (`/api/admin/…`)
stats · users (+`/{id}/grant`, `/block`, `/message`, `/watch-quota`, `/revoke-subscription`, `/broadcast-consent`, `/referrals`, `/history`, `/tickets` (the user's support tickets → admin user-edit modal tab 🎫 פניות, tap opens the ticket in the Tickets tab), `/sent-messages`) · settings (GET/POST) · groups (+members) · packages · products (+stock) · banners · payment-methods · grants (benefit presets) · payments (`/{ref}/approve|decline`) · orders (`/{ref}/approve|cancel|deliver`) · paypal/transactions · codes · broadcast (+history) · gift-all · referrals · activity · tickets (+reply/status) · watches (+makes/models/preview) · market-price · upload-logo. Lists with drag-order have `PUT …/reorder`.

---

## Frontend Navigation (App.jsx)

Screen state machine (`screen` + `screenStack`; `navigate()` / `goBack()`; Telegram BackButton wired to `goBack`). Deep links: `?plate=X` (report) and `?page=privacy|accessibility|howItWorks|history|ticket|referral|garage|garageHowItWorks|profile…`.

Screens: `loading`, `error`, `home`, `report`, `packages`, `payment`, `success`, `profile`, `orders`, `history`, `garage`, `garageHowItWorks`, `watches`, `referral`, `ticket`, `howItWorks`, `privacy`, `accessibility`, `notFound`, `admin` (lazy). Admin panel is reached via **Profile → "פאנל ניהול"** (only if `user.is_admin`). `BottomNav` tabs: בית / חיפושים שלי / רכבים שקניתי / אזור אישי. The client polls `/api/version` and hard-reloads on change.

---

## Key Business Logic

### Plans, not search counters (`users.searches_quota`, `users.plan_id`)
**There is no search counter any more.** Every non-blocked user may look up vehicles; `searches_done` is only a statistic. `searches_quota = -1` = a live subscription (with `quota_expires`, NULL = permanent), anything else = free plan. `users.plan_id` = the subscription plan (`packages.id` of an unlimited package) the grant belongs to; display label via `users.get_plan_label`. Options an admin picks from = active `searches=-1` packages (`GET /api/admin/plans`); NULL/0 = `users.default_plan_id()`. Everything that used to hand out searches now hands out **plan days**: `users.grant_plan_days(user_id, days, note, plan_id, permanent)` → `started` / `extended` (on top of the live expiry) / `permanent` / `none` — used by welcome trial, join promo, codes, admin benefits (`admin_grant`), gift-all, referrals and payments. After expiry `is_allowed()` / hourly `expire_subscriptions()` reset to free (`plan_id` cleared) and remove from "מנויים"; daily jobs send expiry reminders (30/7/1/0 days). Premium features are gated by `features.feature_open` (own subscription, subscriber group, global unlimited, groups, public window) — leftover searches no longer open anything. One-time migrations (flags in bot_settings): old search packs deactivated (`search_packs_retired`), old "+N searches" presets and unused search-count codes deleted (`search_counts_retired`). **Global unlimited** (`is_global_unlimited_active`) still opens everything for everyone and puts users in **VIP**.

### Subscriber status (group "מנויים")
`is_subscriber()` = member of "מנויים" **or "VIP"**. Granted by:
- Payment approval (`_grant_payment` → `admin_grant` + `add_to_subscribers`) for `searches`-type packages.
- `admin_grant` with `-2` (permanent plan), `-1` (30 days) or `>0` (that many DAYS) — **all add to "מנויים"**; `0` resets to free and removes.
- Join promo with `promo_is_subscriber=1`.
Revoked: expiry, `admin_grant(0)`, `POST /api/admin/users/{id}/revoke-subscription`. Promo **codes** and referral bonuses add searches but do not add to "מנויים".

### Payment flow (manual approval — no PayPal API/webhook)
1. `POST /api/payment/initiate` computes price/searches **server-side** (for the unlimited/Premium package `quantity` N = N months: price × N, `duration_months` × N, max 12) from the package/product row → `pending_payments` + `paypal_transactions` (`intent` or `created`), ref = `{member_id}-{seq:05d}`; returns `approval_url` built from the ACTIVE PayPal payment method (admin → אמצעי תשלום, matched by name via `payment_methods.is_paypal`, link + `/{price}ILS`; empty when PayPal is disabled/missing). The payment screen and the bot's pay buttons (`_paypal_keyboard`) list active methods only — disabling a method removes it everywhere; `PAYPAL_ME`/`PAYBOX_URL` env vars are no longer used for buttons.
2. User pays externally; UI calls `/api/payment/promote` → status `created`, admin notified through `notifier`.
3. Admin approves (`/api/admin/payments/{ref}/approve`) → `_grant_payment` by `package_type`:
   - `searches` → `admin_grant(-1, duration_months)` + subscriber (always time-based now)
   - `alerts` → raise `users.watch_quota` (cap 10)
   - `product` → auto: claim stock unit(s) and DM content; manual (or out of stock): status `pending_delivery`, admin delivers via `/orders/{ref}/deliver`
   Then status updated, user notified, activity logged.
4. Decline → status `declined`, user notified. API startup (only) expires `created/intent` rows older than 30 minutes and deletes stale `pending_payments`.
Bot also supports Telegram invoices (`PreCheckoutQueryHandler`, `PAYMENT_PROVIDER_TOKEN`) and `paid|`, `approve|`, `decline|`, `deliver|` callbacks.

### Crypto payments (`src/crypto_pay.py`) — paste the transaction id, automatic verification
Two methods on the Mini App payment screen: **Binance Pay** (buyer sends USDT to the admin's Pay ID) and **USDT TRC20** to one wallet address. There is NO background scanning and NO unique amount: nothing is credited before the buyer pastes the transaction id. `POST /api/payment/crypto/start {ref, method}` (order made with `intent_only`) creates a `crypto_payments` row: amount = ₪ price ÷ `crypto_fx_rate` rounded up to the cent (locked) + the destination. The buyer pays, pastes the Binance Pay Order ID / Transaction ID or the 64-hex TRC20 TX hash in `CryptoPayPanel`, and `POST /api/payment/crypto/verify {ref, tx_id}` → `verify_payment`: looks the exact transaction up (Binance Pay history by `transactionId`/`orderId`, signed with `BINANCE_API_KEY/SECRET` read-only; TronGrid `accounts/{addr}/transactions/trc20` by hash, `TRONGRID_API_KEY` optional), requires incoming + stable coin + amount ≥ locked amount (−0.01; more is accepted, big overpay alerts the admin) + happened after the request was opened (−5 min) + not used before (claim in `crypto_tx_used`, PRIMARY KEY, BEFORE approving) + order still `intent/created` + attempts left (8 per request; bad format doesn't count), then `api._approve_order(ref, "crypto_auto")` (same path as the admin's manual approval). Always answers 200 `{ok, error?}` (codes: bad_format, not_found, wrong_currency, amount_low, too_old, used, expired, order_closed, too_many_attempts, api_error, no_request, approve_failed) so the UI can explain. A request can be verified for 24 h; `crypto_expiry_minutes` is only the advertised rate-lock window. Known limitation: tx ids are not secret — someone could paste another person's public transfer made to the same wallet after opening a request (the real payer then gets "used" and should contact support). Settings: `crypto_binance_enabled`, `crypto_binance_id`, `crypto_trc20_enabled`, `crypto_trc20_address`, `crypto_fx_rate` (₪ per USDT, default 3.6), `crypto_expiry_minutes` (30), `crypto_*_name` / `crypto_*_logo` — admin → אמצעי תשלום → section "קריפטו · זיהוי אוטומטי" (one card per method with show/hide switch + edit sheet; shared FX rate; recent payments via `GET /api/admin/crypto/payments`). A method on but incomplete (no Pay ID / address / Binance key) is not offered. Admin alerts via `notifier.notify_admin_text`. Not wired into the Telegram bot's own buy flow (Mini App only).

### Consent & account deletion
Explicit consent: `users.consent_version` / `consent_at`; `users.CONSENT_VERSION` (bump it when the terms change → **every user, existing ones included, is re-asked on their next action**). `/start` creates the account but shows the consent screen (`M.consent_screen`, the four items are listed as text with ONE approve-all button `consent|ok|0|1111` (legacy `consent|t|…` toggles still handled); callback `handle_consent_callback` records it and sends the welcome). Gate: `bot._consent_gate` (handler group -2; admin exempt) → no account: "send /start"; account without current consent: consent screen. API: `_get_user` returns `403 consent_required` (exempt: `/api/user`, `/api/user/consent`, `/api/user/account`); `GET /api/user` returns `consent_required` + `consent_stage` (`none` = must /start, `pending` = the app shows `ConsentScreen` with 4 checkboxes → `POST /api/user/consent`). `DELETE /api/user/account` (`{"confirm":"DELETE"}`; admin cannot) → `users.delete_user_data`: erases the user from every table; `paypal_transactions` are kept anonymised (`user_id=0`), spent promo codes get `used_by=0`; Profile shows a confirmation card first. After deletion the user must /start and approve again. Keep `delete_user_data` in sync when adding tables with user data.

### Referral
Link `https://t.me/{BOT_USERNAME}?start=ref_{referrer_id}` → `/start ref_X` → for a **new** user the referrer ALWAYS earns `referral_bonus_premium_days` days of Premium (`users.grant_premium_days`: live plan → extended, free / search-pack → a new Premium plan starts for that many days and joins "מנויים", permanent Premium → no change; 0 = no reward). Referral rows store `bonus_days`. The old search bonus (`referral_bonus`) is no longer used. Admin: Settings → referral card (days only).

### Feature access (compare / PDF / alerts / market price)
**One rule for bot AND Mini App:** `src/features.py::feature_open(user_id, prefix)` (`pdf_report`, `yad2_watch`; market price has its own blurred-data gate). Used by `/api/user` (`show_*`), the PDF / watches endpoints, the bot's result-card buttons (locked ones are hidden), the PDF callback and the Yad2 watch job. Never re-implement the gate. Premium components in the Mini App live on the report's **Summary** tab (market price, alerts, PDF); a user who isn't entitled sees them **blurred** with a call-to-action. The Full tab only holds vehicle details. **Compare is NOT premium** — open to every user in bot and Mini App; `GET /api/vehicle/{a}/compare/{b}` costs 1 search (for b; none when unlimited).
`/api/user` computes `show_*` via `feature_open`: admin ✔ · quota −1 ✔ · subscriber (incl. VIP) ✔ · member of `{prefix}_groups` ✔ · quota left > 0 ✔ · else if `{prefix}_enabled != 0` and public mode active within its date window ✔. `public_label` fields are shown only while public mode is active.
`GET /api/vehicle/{plate}/market-price` uses its **own** gate: requires `yad2_market_enabled=1` (403 `disabled`), `authorized` = public-mode window **or** membership in `yad2_market_groups`; data is always returned and the UI blurs it when `authorized=false`. (These two gates differ — check both when changing access rules.) Anything derived from the market numbers (the Levi-vs-Yad2 comparison in the bot card, Mini App Levi card, calc result and PDF) uses `features.market_visible` = admin (if enabled) or `yad2_market_authorized`, i.e. exactly who sees the numbers unblurred.

### Report layout (admin-controlled)
`src/report_layout.py` — order + visibility of every component of the report's **Summary** and **Full** tabs (`bot_settings.report_layout`, normalised against the component catalogue so new components never break a saved layout). Public `GET /api/report-layout`; admin `GET/POST /api/admin/report-layout` (`{summary,full}` or `{reset:true}`); admin tab **סדר הדוח**. `ReportPage.jsx` renders sections from an id→element map in layout order (default order shown immediately). Add a component = add it to `COMPONENTS` in `report_layout.py` AND the ReportPage map.

### Plate watch + price trend + VIN (added 2026-12-28)
- **VIN lookup**: a 17-char chassis number is accepted everywhere a plate is (bot text, `/compare`, Mini App search, `/api/vehicle/{vin}` and sub-endpoints via `api._resolve_plate`). `gov_api.fetch_plate_by_vin` searches `misgeret` (main/inactive/motorcycle) and `mispar_shilda` (heavy) in parallel, uppercase only, and verifies the returned chassis matches.
- **Plate watch** (`src/plate_watch.py`): result-card button `pwatch|info|PLATE` (explanation + confirm/cancel, then `pwatch|add|PLATE`) (bot + Mini App alerts card + Watches page list), Premium via the `yad2_watch` gate, max 10. Daily 10:30 IL job fetches each watched plate once (shared across watchers), diffs `snapshot_of(record)`; unknown→known is not a change. Baseline is claimed before sending and restored on temporary send failure; blocked users are deactivated. Deleted with the account (`delete_user_data`).
- **Costs + sale ad** (`src/costs.py`): licence fee from the official Apr-2026 table (group from WLTP `kvuzat_agra_cd`, else importer price vs first-registration-year caps) + 135 ILS broadcast; energy cost/km from WLTP CO2 (petrol 23.2, diesel 26.5 g/km per L/100km), EV labelled estimate; dated fuel/electricity constants — update monthly. Shown on bot card + Mini App `costs` report component (`record._costs`); sale ad (`salead|PLATE` bot button, `GET /api/vehicle/{plate}/sale-ad`, Mini App copy button) is registry facts only, recommended price only for market-visible users.
- **Price trend** (`src/price_history.py`): `get_market_price_cached` records today's median on a fresh fetch (≥3 listings only). `/market-price` returns `trend` **only when authorized** (derived from market numbers — same leak rule); Mini App draws a sparkline + % vs ~30/90 days; bot card shows a trend line when the market was fetched. History starts empty — no backfill, trend appears after ~a week of lookups per model.
- **Error alerts** (`src/error_alerts.py`): bot `add_error_handler` + FastAPI exception handler DM the admin, throttled to 1/hour per signature, sanitised (no tracebacks/tokens).

### Alerts ("watches", Yad2)
Users watch make/model/year; `_yad2_watch_job` runs every 30 min and DMs new listings. Limit per user = `users.watch_quota` ▸ `yad2_watch_max` ▸ 5. More alerts are sold as `package_type='alerts'`.

### Vehicle lookup
`GET /api/vehicle/{plate}`: plate normalised (dashes/spaces removed) → `is_allowed` → `cache` (1h) → `gov_api.fetch_vehicle_data` (several data.gov.il resources: main, extended, history, ownership, WLTP, recalls, disability tag, inactive/scrapped, personal import, importer price list…) → `increment_search` + activity log. Quota is consumed only on success. There is currently **no stolen-vehicle lookup** in the code.

### Maintenance
`bot_settings.maintenance=1` (toggled in the bot admin menu / admin UI) blocks lookups for everyone except the admin:
- Bot: `handle_plate` replies "הבוט בתחזוקה".
- API: `_ensure_not_maintenance()` → `503 {"detail":"maintenance"}` on `GET /api/vehicle/{plate}`, `/pdf` and `/market-price` (checked **before** quota/user creation, so nothing is consumed). `/api/user` still works and returns `maintenance: true`.
- Web app: `fetchVehicle` maps 503 → `MAINTENANCE`; `ReportPage` shows "השירות בתחזוקה כרגע" with retry.
- Home screen: orange banner when `user.maintenance`; the search button is disabled for non-admins (admins see a note that search is still open for them).

---

## src/users.py — Key Functions

| Function | Purpose |
|----------|---------|
| `is_allowed(user_id, username, full_name)` | Creates user if new (welcome trial / promo, member_id, VIP), → `(allowed, -1 if subscribed else 0)`; blocked users only are refused |
| `increment_search(user_id, plate)` | History + lookup statistic only (nothing is consumed) |
| `admin_grant(admin_id, target_id, searches, note, duration_months, plan_id)` | `0` reset · `-2` permanent plan · `-1` N×30 days · `>0` that many DAYS (all via `grant_plan_days`) |
| `apply_code(user_id, code, username)` | Promo code |
| `add_to_subscribers` / `remove_from_subscribers` / `is_subscriber` | "מנויים" group (+VIP in `is_subscriber`) |
| `add_to_vip` / `add_all_to_vip` / `clear_vip_group` / `is_global_unlimited_active` | Global-unlimited benefit |
| `record_referral`, `get_referrals`, `get_referral_count` | Referrals |
| `expire_subscriptions`, `get_users_expiring_in_days` | Expiry jobs |
| `load_welcome_settings()` / `get_current_welcome_benefit()` / `is_promo_active()` | Module-level welcome/promo globals (`WELCOME_DAYS`, `PROMO_*`) loaded from DB |
| `admin_stats()`, `get_all_users()`, block/unblock, broadcast consent, sent-message log | Admin support |

## src/packages.py — Defaults
Plan-card feature lists: ONE shared list `PLAN_FEATURES` (`src/packages.py`, mirrored in `PackagesPage.jsx` and `DEFAULT_PKG_FEATURES` in AdminPage): the FREE and the Premium (`searches=-1`) card show the same lines in the same order; lines not in the plan are ✗ on FREE and ✓ on Premium. `_upgrade_default_features()` resets both cards to it once per `_PLAN_FEATURES_VERSION` (now "4": added the Levi Yitzhak and insurance lines; removed the "unlimited searches" line — searching is free for everyone) (setting `plan_features_version`); afterwards the admin may edit freely — bump the version to force another reset.
Seeded when table empty: ♾️ מנוי חודשי ₪25 (`searches=-1`), plus a FREE card (`searches=0`, ₪0) with default feature/chip lists. (Old 50/100/200-search packs are deactivated by a one-time migration.) Admin edits these live in the DB; defaults are not re-applied. Packages page colours cycle by index%3 (Silver `#1e40af→#0ea5e9`, Gold `#92400e→#f59e0b`, Platinum `#4c1d95→#a855f7`).

---

## Environment Variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `TELEGRAM_BOT_TOKEN` | — (required) | Bot token; also the initData HMAC key |
| `ADMIN_TELEGRAM_ID` | 594206475 | Admin user id |
| `ADMIN_USERNAME` | — | Admin handle (contact links) |
| `BOT_USERNAME` | israelcarinfobot | Referral links |
| `WEBAPP_URL` / `RENDER_EXTERNAL_URL` | onrender.com URL | Frontend URL / webhook host (`render.yaml` sets `WEBAPP_URL`) |
| `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN` | — | Turso (`file:` URL works locally) |
| `PAYPAL_ME`, `PAYBOX_URL` | paypal.me / PayBox link | Payment links |
| `PAYMENT_PROVIDER_TOKEN` | — | Telegram invoices |
| `BINANCE_API_KEY`, `BINANCE_API_SECRET` | — | Read-only Binance key for Binance Pay auto-detection (IP-restrict it to the server) |
| `TRONGRID_API_KEY` | — | Optional, raises TronGrid rate limits for TRC20 scanning |
| `YAD2_PROXY_URL`, `YAD2_PROXY_SECRET`, `YAD2_CF_WORKER_URL` | — | Israeli-IP proxy for Yad2 (secrets: set via env, don't commit) |
| `LEVI_API_BASE` | https://s.leviitzhak.xyz | Levi Yitzhak app API (override with an Israeli-IP proxy if it gets geo-blocked) |
| `INSURANCE_API_BASE` | https://car-check-il.netlify.app | Base URL of the Car check site whose `/api/property-insurance-check` the bot calls |
| `LEVI_ORIGIN` | https://localhost | `Origin` header sent to the Levi API (it answers "Origin required." without one; default = the Android app's WebView origin) |
| `PORT` | 8080 | Server port |
| `LOGO_PATH`, `COVER_PATH` | — | PDF assets |

`APP_VERSION` in `api.py` is a **hardcoded string** (comment about `RENDER_GIT_COMMIT` is outdated): bump it to force all clients to reload.

---

## Telegram Bot (bot.py)

Commands: `/start [ref_UID]`, `/help`, `/status`, `/code` (conversation), `/admin`, `/buy`, `/compare A B`, `/mirror_here` (admin, in the topic), `/mirror_set <t.me/c/… topic link>` (admin, anywhere; sends a test message first), `/mirror_off`, `/myid`, `/optout`, `/optin`, `/levi` + admin-menu button "📗 בדיקת מחירון לוי יצחק" (**admin only for now**; conversation: phone or shared contact → Levi Yitzhak SMS code → token in `levi_sessions` → plate lookup via `/main/new-get-by-licence-plate/`, shows base list price + a raw-JSON button; 10-min idle timeout; typed phone/code are masked in the mirror via `user_data["levi_step"]`), `/levi_logout`. Result card buttons: full report, `rem|add|PLATE` (test reminder), `cmp|start|PLATE` (compare), garage/alerts deep links, share.
Callbacks: `new_search`, `show_packages`, `pkg|`, `buy|`, `paid|`, `approve|`, `decline|`, `deliver|`, `history`/`hist_plate|`, `pdf_report`, `share_report`, `how_it_works`, `back_to_start`, `adm|`, `admpkg|`, `usr|`/`ugrant|`/`utoggle|`, `broadcast_optout|optin`, `chat_admin`, `admin_panel`. Telegram invoice payments handled via pre-checkout + successful-payment handlers. Any text → plate lookup (`handle_plate`).
Jobs (JobQueue): daily expiry reminders (09:00 IL), hourly `expire_subscriptions`, every 30 min Yad2 watch alerts, daily 10:00 IL test reminders, daily 10:30 IL plate-watch checks, every 3 s `mirror_flush` (sends ONE queued mirror op per tick to respect Telegram's ~20 msgs/min group limit).
The bot is built with `mirror.MirrorBot` (an `ExtBot` subclass): every `send_message` / `edit_message_text` / `send_photo` / `send_document` (and `delete_message`) is reported to the mirror, which re-sends the same HTML/photo/file/table to the group as a reply to the user's action header; buttons in the copy are inert (`mirror|noop`), URL buttons stay links; a blocking `TypeHandler` in group -1 records incoming updates first so the feed is in order. Mini App actions are mirrored as one 📱 header line each (no copy of the screen): a pure-ASGI middleware in `api.py` (`_MiniAppMirrorMiddleware`) reports authenticated, non-admin `/api/` calls after the response; `mirror.describe_api_call` maps them (lookups, PDF, market price, payment start/promote, garage, watches, tickets, notes, app open throttled to 1/30 min); page views are not shown. Sub-toggle `mirror_miniapp` (default 1, web admin only).
Scheduled broadcasts: admin panel → שידור → "תזמן לשעה מאוחרת" (`POST /api/admin/broadcast` with `send_at`; `GET/DELETE /api/admin/broadcast/scheduled[/id]`). Job `scheduled_broadcast` (every 30 s) sweeps (`missed` if >3 h late, `interrupted` if stuck sending >30 min — never auto-resent), claims due rows atomically (token UPDATE, no double sends) and sends via `_do_broadcast[_photo]`; the admin gets a DM report. Times stored UTC; the web UI sends ISO-UTC from the device's `datetime-local`. Bot-menu broadcast stays immediate-only.
Test reminders: `test_reminders` table (unique user+plate); stop with `rem|stop|ID`. `_lookup_flow` in `bot.py` is the shared lookup path (typed plates).
**Message style:** every bot message is sent with `ParseMode.HTML` (never Markdown/MarkdownV2). Copy lives in `src/messages.py`; builders take the user's first name (`M.first_name(...)`; `_first_name(tg_user)` / `await _name_of(user_id)` in `bot.py`) and escape every dynamic value with `M.esc`. Sent-message log stores `M.strip_html(text)`. Admin notifications keep an `ID: <code>…</code>` token — `handle_admin_message` parses it to route replies.
`src/notifier.py` lets `api.py` trigger bot messages (payments, tickets, grants, broadcasts, orders, product delivery) without importing `bot.py`; callbacks are registered in `bot.py`.

## Startup Sequence

1. `bot.main()` starts uvicorn thread (`api.api`) + cache cleanup thread.
2. Bot `_post_init`: `init_db()` → `load_welcome_settings()`. The core schema/seed part (`_init_core`, ~150 sequential Turso round trips) runs only when its source changed (hash in `bot_settings.schema_sig`) and then on a worker thread; the per-module inits (`_init_modules`) always run, concurrently. **When you add a table/column to `_init_core`, editing it is enough** — the signature changes automatically.
3. API `_startup()`: `load_welcome_settings()`, expire stale payment rows (>30 min), notify admin of expired orders.
4. Per-module `init_*` (packages, products, banners, …) create/migrate their tables.
5. Bot polling + JobQueue jobs start.

---

## AI Team (agents & skills) — `.claude/`

Specialised subagents (`.claude/agents/`) — delegate by area, and **always finish with `qa-agent`**:

| Agent | Owns |
|-------|------|
| `design-agent` | `webapp/` UI/UX, RTL/Hebrew, styles, screens, admin panel UI |
| `api-agent` | `api.py` routes/auth/contracts + `webapp/src/api.js` |
| `backend-agent` | `src/*`, `bot.py`: quota, payments, DB/schema, integrations, notifier |
| `sql-agent` | `src/db.py` + query code: query count, caching, indexes, migrations |
| `integration-agent` | gov.il / Yad2 / images / Telegram API specifics, mirror, rich, notifier, cache |
| `manager-agent` | Splits cross-cutting work by ownership, reviews every diff, gates to qa-agent |
| `qa-agent` | Quality gate for every change; PASS/FAIL verdict with evidence |

Skills (`.claude/skills/`): `qa-verify-change` (scripts: `local_api.py`, `sign_init_data.py`, `smoke_ui.mjs`), `add-api-endpoint`, `db-schema-change`, `add-webapp-screen`, `design-system-rtl`, `release-and-deploy`.

### Lessons / guardrails
- Never commit an emptied or truncated file: check `git diff --stat` before every push (`AdminPage.jsx` was once pushed empty → white admin screen).
- A `lazy()` page must `export default`.

### Rich-message tables (RTL)
Telegram Desktop ignores `is_rtl` for table column ORDER (first cell = leftmost) while the mobile apps mirror it, so `src/rich.py` sends `is_rtl=False` and every Hebrew table is authored in visual LTR order (value column first, label column last = rightmost) with `align='right'` cells; Hebrew paragraphs start with an RLM (`‏`). Keep that convention for any new table (`quick_summary_rich`, `compare_rich`, history table).

### Never block the event loop
Bot, API and DB replies share ONE asyncio loop. Anything blocking (`urllib`, `time.sleep`, big CPU work) must run via `asyncio.to_thread` / `run_in_executor`. The Yad2 watch job once called the blocking `fetch_listings` directly and froze the whole service for ~10 s every 30 min (a lookup showed `db-writes=13s`). The `api.vehicle` log line (`user/quota … registry … db-writes … total`) shows where a slow lookup spends its time.

### Turso / libsql performance notes
- `libsql_experimental.execute()` holds the **GIL for the whole network round trip** (`rt().block_on` without releasing it), so every Turso query freezes the entire process, event loop included; the worker pool does not give parallelism. Fewer round trips = the only lever. A normal Mini App lookup is ~6 statements, a bot lookup ~10.
- Connections use `isolation_level=None` (autocommit): the default sends BEGIN + stmt + COMMIT (3 round trips) for every write.
- Done (28/12/2026): `execute()` talks to Turso over its HTTP pipeline API (`POST /v2/pipeline`, `httpx.AsyncClient`, keep-alive, typed values) whenever a remote URL+token are configured; SQL errors raise with the server message, transport failures retry then fall back to libsql. `_init_core`/`next_counter` still use libsql directly (rare, sequential). Force the old path with `DB_TRANSPORT=libsql`.

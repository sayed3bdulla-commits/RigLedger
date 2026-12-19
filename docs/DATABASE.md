# Database schema

PostgreSQL 16, managed by Alembic (`backend/migrations`). Models: `backend/app/models/`.

```bash
cd backend
.venv/bin/alembic upgrade head            # uses DATABASE_URL from .env / environment
.venv/bin/alembic -x database_url=postgresql+psycopg://... upgrade head
.venv/bin/alembic check                   # fails if models and migrations differ
.venv/bin/alembic revision --autogenerate -m "describe change"   # then review the file
```

The installers run `alembic upgrade head` on every install and update.

## Conventions

- BIGINT identity keys; `timestamptz` in UTC; accounting days as `date` in the business time zone.
- Money: USD `NUMERIC(20,8)`, coin amounts and rates `NUMERIC(38,18)`, percent `NUMERIC(9,6)`.
- Enums are `VARCHAR` + named `CHECK` (adding a value = small migration, no PG enum DDL).
- Corrections are new rows (contributions) or voids with a reason (expenses, partner
  transactions, payments) — financial rows are never silently edited.
- Effective-dated tables (`ownership_shares`, `device_rates`, `electricity_tariffs`,
  `partner_electricity_prices`, `app_settings`, `fx_rates`): the value for a day is the latest row
  with `effective_from <= day`.
- Local-currency amounts carry their currency (`USD` or `LOCAL`), see [Local currency](#local-currency).

## Tables

Listed from `backend/app/models/` (one row per table).

| Area | Table | Holds |
|---|---|---|
| Users | `users` | accounts, role, the owner flag and the action-password hash |
| | `user_sessions` | server-side sessions (only the token's SHA-256) |
| | `login_attempts` | every sign-in attempt, for throttling |
| Partners | `partners` | partners (any number) |
| | `projects` | projects, archived or not |
| | `assets` | what can be owned: a device, a GPU card or a project's shared pool |
| | `contributions` | money each partner put into an asset |
| | `ownership_shares` | effective-dated ownership versions per asset |
| | `partner_electricity_prices` | a partner's own electricity price, per project or for all (USD or LOCAL) |
| Machines | `devices` | GPU machines and ASICs, their agent token hash and enrolment code hash |
| | `enroll_attempts` | failed enrolment codes per address, for throttling |
| | `device_gpus` | cards installed in a machine, over time |
| | `device_rates` | effective-dated prices, fees, rated power and recognition method per machine |
| | `gpu_models` | NVIDIA GeForce RTX catalog (reference specs) |
| | `reference_hashrates` | leftover of the removed hashrate calculator; nothing reads it |
| | `maintenance_logs` | maintenance periods |
| Platforms | `platforms` | clore, kryptex, salad, manual |
| | `integration_accounts` | each connection (a Kryptex coin and address, the Clore account) and its last result; the Clore key stays in the environment |
| | `device_platform_links` | which platform server or worker is which machine |
| | `sync_runs` | each sync pass and its outcome |
| | `platform_snapshots` | raw platform answers |
| | `device_status_snapshots` | observed state per machine (rented, running, offline) |
| Income | `rentals` | rental intervals from Clore readings or a CSV import |
| | `revenue_records` | rental and mining income, actual or estimate, with source |
| | `payouts` | payouts received in a wallet |
| | `fx_rates` | coin and currency rates to USD, effective-dated |
| | `wallet_sales`, `wallet_sale_parts` | coins sold from a wallet and how the sale splits |
| Salad | `salad_entries` | the owner's entries of Salad's lifetime earnings |
| | `salad_demand_samples` | Salad's public demand list, as read, kept 400 days |
| Market | `market_samples` | public GPU rental listings, as read |
| | `market_card_prices` | what the owner says a card costs to buy |
| Costs | `electricity_tariffs` | the panel's tariff per kWh, effective-dated |
| | `telemetry_readings` | measured power, temperatures and load from the agents |
| | `expenses` | expenses with their allocation rule |
| | `electricity_bills`, `electricity_bill_partners` | real electricity bills per project and the partners they are charged to |
| | `electricity_payments` | electricity paid, per project |
| Accounting | `daily_device_pnl` | one row per machine per day: hours, income, fees, kWh, costs, net |
| | `partner_allocations` | each partner's part of each asset's day (realized / estimated) |
| | `partner_transactions` | withdrawals, paid distributions, settlements, adjustments and monthly fees (voided, never deleted) |
| | `partner_invoices` | monthly invoices as issued |
| | `invoice_notes`, `invoice_note_images` | notes and pictures attached to invoices |
| System | `app_settings` | versioned key/value settings (time zone, local currency, dues, ...) |
| | `alert_rules`, `alerts` | alert rules and raised alerts |
| | `audit_log` | append-only record of every change (DB trigger) |
| | `backups` | backup runs |

Monthly dues have no table of their own: they are worked out from the allocations, payments and
bills each time (`services/dues.py`).

## Guarantees enforced by the database (tested in `tests/test_schema_constraints.py`)

- **No duplicate imports:** `UNIQUE(platform_id, source_record_id)` on `revenue_records`,
  `payouts`, `rentals`; `UNIQUE(integration_account_id, external_id, captured_at)` on
  status snapshots; `UNIQUE(device_id, day)` on `daily_device_pnl`.
- `net_amount = gross_amount - fee_amount` on every revenue record; fees ≥ 0.
- Estimate sources (`hashrate_estimate`, `rental_snapshot_estimate`) must have
  `nature='estimate'`; negative revenue only as `manual_adjustment`. (`hashrate_estimate` rows
  exist only on days booked before the hashrate estimate was removed.)
- A USD value on a non-USD record requires the FX rate row it was converted with.
- A rental price must carry its period (hour/day) — prevents per-day/per-hour confusion.
- Active rental ⇔ no end time; `ended_at >= started_at`.
- Ownership percent within 0–100 (sum = 100 per asset version is checked by the service).
- Asset kind must match its target (device / card / none).
- Daily rental + mining + downtime hours ≤ 25 (DST day).
- One open alert per `dedupe_key` (partial unique index).
- `audit_log` rejects UPDATE, DELETE and TRUNCATE; users referenced by it cannot be deleted.

## Seed data

- Platforms: `clore`, `kryptex`, `manual` (migration 0002), `salad` (0042).
- 27 NVIDIA GeForce RTX models from RTX 3060 to RTX 5090 (VRAM, memory type, reference
  board power, architecture, year), each with `spec_source` and `spec_as_of`. Values are
  NVIDIA reference specs; partner cards differ. **No hashrates are seeded.**
- Default settings: time zone from `DEFAULT_TIMEZONE` (UTC unless the installer wrote the machine's
  zone), day start 00:00, USD base, half-up rounding, loss policy `allocate`.

## Local currency

USD is the base currency. The one other currency the books know is "the local currency" (any
currency, or none: USD only), used for electricity tariffs and bills, partners' prices and coin
sales:

- Whatever it really is, the database stores it under the token **`LOCAL`** in every currency
  column and in `fx_rates`, so choosing or renaming it never rewrites stored money.
- What it is lives in `app_settings` key `local_currency`: code, English and Arabic names and signs,
  decimals (0-3) and sub-unit. Its rate is the newest `fx_rates` row `LOCAL → USD` (USD for one
  unit), typed in Settings › General or, when `local_currency_auto_rate` is on, read once a day from
  open.er-api.com by the sync pass (a failed reading keeps the last rate).
- Code and decimals lock once an amount or a rate is stored in it.
- Seeding (migration 0045): a new, empty database takes `LOCAL_CURRENCY*` from the environment if
  set (with no rate: you enter one), else starts with USD only. A database upgraded from a version
  before 0045 keeps the currency its stored amounts were entered in.

Code: `backend/app/services/local_currency.py`.

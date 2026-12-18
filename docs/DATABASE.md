# Database schema

PostgreSQL 16, managed by Alembic (`backend/migrations`). Models: `backend/app/models/`.

```bash
cd backend
.venv/bin/alembic upgrade head            # uses DATABASE_URL from .env / environment
.venv/bin/alembic -x database_url=postgresql+psycopg://... upgrade head
.venv/bin/alembic check                   # fails if models and migrations differ
.venv/bin/alembic revision --autogenerate -m "describe change"   # then review the file
```

## Conventions

- BIGINT identity keys; `timestamptz` in UTC; accounting days as `date` in the business TZ.
- Money: USD `NUMERIC(20,8)`, coin amounts and rates `NUMERIC(38,18)`, percent `NUMERIC(9,6)`.
- Enums are `VARCHAR` + named `CHECK` (adding a value = small migration, no PG enum DDL).
- Corrections are new rows (contributions) or voids with a reason (expenses, partner
  transactions) — financial rows are never silently edited.
- Effective-dated tables (`ownership_shares`, `device_rates`, `electricity_tariffs`,
  `app_settings`, `fx_rates`): the value for a day is the latest row with
  `effective_from <= day`.

## GPU.md §16 table map

| GPU.md requirement        | Table(s) |
|---------------------------|----------|
| Users                     | `users`, `user_sessions`, `login_attempts` |
| Partners                  | `partners` |
| Financial contributions   | `contributions` (per `assets` row) |
| Ownership / shares        | `assets` (device · gpu_card · shared_pool), `ownership_shares` |
| Devices                   | `devices`, `device_gpus`, `maintenance_logs` |
| Device specs              | `gpu_models` (catalog), `reference_hashrates` (source + date), `device_rates` (prices, fees, power, target hashrate, recognition method — effective-dated) |
| Platforms                 | `platforms` |
| API integrations          | `integration_accounts`, `device_platform_links` |
| Rentals                   | `rentals` (+ `device_status_snapshots` for observed intervals) |
| Mining records            | `revenue_records` with `stream='mining'` |
| Payment records           | `payouts` |
| Prices & FX               | `fx_rates` |
| Electricity               | `electricity_tariffs`, `telemetry_readings` (measured power), `daily_device_pnl` (kWh measured vs estimated) |
| Expenses                  | `expenses` (+ allocation rule) |
| Daily profits             | `daily_device_pnl` |
| Profit distributions      | `partner_allocations` |
| Withdrawals & settlements | `partner_transactions` |
| Alerts                    | `alert_rules`, `alerts` |
| Sync logs                 | `sync_runs`, `platform_snapshots` (raw payloads) |
| Audit log                 | `audit_log` (append-only, DB trigger) |
| Backups                   | `backups` |
| Settings                  | `app_settings` (versioned key/value) |

## Guarantees enforced by the database (tested in `tests/test_schema_constraints.py`)

- **No duplicate imports:** `UNIQUE(platform_id, source_record_id)` on `revenue_records`,
  `payouts`, `rentals`; `UNIQUE(integration_account_id, external_id, captured_at)` on
  status snapshots; `UNIQUE(device_id, day)` on `daily_device_pnl`.
- `net_amount = gross_amount - fee_amount` on every revenue record; fees ≥ 0.
- Estimate sources (`hashrate_estimate`, `rental_snapshot_estimate`) must have
  `nature='estimate'`; negative revenue only as `manual_adjustment`.
- A USD value on a non-USD record requires the FX rate row it was converted with.
- A rental price must carry its period (hour/day) — prevents per-day/per-hour confusion.
- Active rental ⇔ no end time; `ended_at >= started_at`.
- Ownership percent within 0–100 (sum = 100 per asset version is checked by the service).
- Asset kind must match its target (device / card / none).
- Daily rental + mining + downtime hours ≤ 25 (DST day).
- One open alert per `dedupe_key` (partial unique index).
- `audit_log` rejects UPDATE, DELETE and TRUNCATE; users referenced by it cannot be deleted.

## Seed data (migration 0002)

- Platforms: `clore`, `kryptex`, `manual`.
- 27 NVIDIA GeForce RTX models from RTX 3060 to RTX 5090 (VRAM, memory type, reference
  board power, architecture, year), each with `spec_source` and `spec_as_of`. Values are
  NVIDIA reference specs; partner cards differ. **No hashrates are seeded.**
- Default settings: timezone from `DEFAULT_TIMEZONE` (else Asia/Bahrain), day start 00:00, USD base, half-up rounding,
  60-minute sync, loss policy `allocate`.
- FX: 1 BHD = 1/0.376 USD (peg), editable. The `BHD` row is the local currency's rate: another
  currency is used by editing that rate and setting `LOCAL_CURRENCY` (its name on invoices).

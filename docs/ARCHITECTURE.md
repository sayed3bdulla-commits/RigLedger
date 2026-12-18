# Architecture

## Components

```
                 Internet (HTTPS 443)
                        │
                 ┌──────▼──────┐   TLS via Let's Encrypt (certbot)  — or Cloudflare Tunnel
                 │    Nginx    │   when inbound ports are not available (CGNAT).
                 └──┬───────┬──┘
        static SPA  │       │ /api/*
        (React/TS)  │       │
                    │  ┌────▼─────┐        ┌────────────┐
                    │  │ FastAPI  │◄──────►│ PostgreSQL │  (bound to the docker network only,
                    │  │  (api)   │        │     16     │   never published to the host/internet)
                    │  └──────────┘        └─────▲──────┘
                    │                            │
                    │  ┌──────────┐              │
                    │  │  worker  │──────────────┘  hourly sync (APScheduler, Postgres
                    │  └────┬─────┘                  advisory lock = single runner)
                    │       │ outbound HTTPS only
                    │       ▼
                    │  api.clore.ai · pool.kryptex.com · price sources
                    │
   rigs ── optional telemetry agent (nvidia-smi) ──► POST /api/telemetry (device token)
```

| Concern            | Choice                                   | Why |
|--------------------|------------------------------------------|-----|
| Backend            | Python 3.12 + FastAPI + SQLAlchemy 2     | Requested stack; OpenAPI built in. Python 3.12 = Ubuntu 24.04 system Python and Docker base. |
| DB                 | PostgreSQL 16                            | Ubuntu 24.04 ships PG16; NUMERIC for exact money; advisory locks. |
| Migrations         | Alembic                                  | Versioned, reversible schema. |
| Background jobs    | Separate `worker` process with APScheduler | Runs independently of browsers; no Redis/Celery needed for an hourly cadence at 3-user scale. Advisory lock prevents overlapping runs if two workers start. |
| Money              | `decimal.Decimal` everywhere, NUMERIC in DB | No float drift. Rounding only for display, largest-remainder allocation so partner shares sum exactly. |
| Time               | `timestamptz` (UTC) in DB, display in configured TZ (default Asia/Bahrain) | Correct cross-platform comparison; accounting days computed in the business timezone. |
| Auth               | Argon2id hashes, server-side sessions in DB, HttpOnly+Secure+SameSite cookies, CSRF header, login throttling | Revocable sessions, no tokens in JS storage. |
| Frontend           | React + TypeScript + Vite, Mantine UI, Recharts, react-i18next | Mantine has first-class RTL; Arabic default with English toggle. |
| Deployment         | Docker Compose (db, api, worker, nginx) + systemd unit for boot | Survives reboot (`restart: unless-stopped` + enabled docker service). |

## Backend layout (`backend/app`)

```
core/        config, money (Decimal/rounding/allocation), units (hashrate, price period),
             energy, timeutil (accounting days, interval splitting/merging)
db/          engine/session, declarative base
models/      SQLAlchemy models (Phase 2)
api/         FastAPI routers
services/    accounting engine, reports, comparison (Phase 4–5)
integrations/ one package per platform implementing a common connector interface (Phase 6)
worker/      scheduler entrypoint + jobs (Phase 7)
```

## Accounting principles (binding for all later phases)

1. **Facts vs estimates are separate rows, never summed.** Every revenue record has
   `nature ∈ {actual, estimate}` and a `source` (`platform_reported`, `wallet_payout`,
   `hashrate_estimate`, `manual_adjustment`, `rental_snapshot_estimate`, `csv_import`).
2. **One recognition method per device per period.** Mining revenue is recognised from
   exactly one of: pool-reported earnings, confirmed wallet payouts, hashrate estimate,
   documented manual adjustment. Others are kept for reconciliation only.
3. **Idempotent imports.** Every external record carries `(platform, source_record_id)`
   with a UNIQUE constraint; derived IDs are deterministic hashes when the platform gives
   none. Re-running a sync can only insert-or-update, never duplicate.
4. **Rental time is interval-based.** A rental is `[start, end)`; revenue per day is
   computed from the overlap of the interval with that accounting day. Overlapping
   intervals for the same device are merged before hours are counted.
5. **Effective-dated settings.** Ownership shares, contributions, tariffs, FX rates and
   fee rates are versioned with `effective_from`; historical days are computed with the
   values in force on that day. Changes are written to the audit log (old → new).
6. **Ownership is per asset.** A partner's share applies only to the device/asset (or the
   shared-capital pool) they contributed to. Shared expenses use their own allocation rule.
7. **Electricity is deducted once.** If a source amount is already net of electricity,
   the device is flagged and electricity is not deducted again.
8. **Exact internal precision, rounded display.** Allocation uses largest remainder at the
   currency quantum so Σ partner shares == distributable amount.

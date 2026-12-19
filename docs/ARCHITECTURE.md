# Architecture

## Components

```
            Internet (HTTPS 443)
                   │
   HTTPS front: a reverse proxy with a certificate (Caddy, nginx + certbot)
   or a tunnel (Cloudflare Tunnel, Tailscale Funnel)
                   │
            ┌──────▼──────┐  127.0.0.1:8080 only
            │    nginx    │  static SPA · /api/* · /agent/* · rate limits on sign-in,
            └──┬───────┬──┘  enrolment and telemetry
   static SPA  │       │ /api/*, /agent/*
   (React/TS)  │  ┌────▼─────┐        ┌────────────┐
               │  │ FastAPI  │◄──────►│ PostgreSQL │  (never published)
               │  │  (api)   │        │     16     │
               │  └──────────┘        └─────▲──────┘
               │                            │
               │  ┌──────────────────┐      │
               │  │ sync pass        │──────┘  every 15 min; a Postgres advisory lock
               │  │ (app.worker)     │         keeps two passes from overlapping
               │  │ ASIC reader      │         every minute (app.cli read-machines)
               │  └────┬─────────────┘
               │       │ outbound HTTPS / LAN
               │       ▼
               │  api.clore.ai · pool.kryptex.com · public market and price sources ·
               │  Salad's public demand list · open.er-api.com · ASICs on the LAN
               │
   GPU machines ── agent (nvidia-smi, every minute) ──► POST /api/telemetry (machine token)
```

How the scheduled work runs:

| | Native install (systemd) | Docker Compose |
|---|---|---|
| API | `gpu-platform-api.service` (uvicorn on 127.0.0.1:8001) | `api` container |
| nginx | site `gpu-platform` on 127.0.0.1:8080 | `web` container on 127.0.0.1:8080 |
| Sync pass | `gpu-platform-sync.timer`, every 15 min | `worker` container, a loop |
| ASICs on the LAN | `gpu-platform-machines.timer`, every minute | `worker` container, a loop |
| Agent on the panel's machine | `gpu-platform-agent.timer`, every minute | — (machines use the install command) |
| Backups | `gpu-platform-backup.timer`, daily 03:30 | yours to schedule (docs/INSTALL.md) |
| Legacy miner control | `gpu-platform-miner-control.timer` (only with Docker and a miners.list) | — |

| Concern            | Choice                                   | Why |
|--------------------|------------------------------------------|-----|
| Backend            | Python 3.12 + FastAPI + SQLAlchemy 2     | OpenAPI built in. Python 3.12 = Ubuntu 24.04 system Python and the Docker base. |
| DB                 | PostgreSQL 16                            | Ubuntu 24.04 ships PG16; NUMERIC for exact money; advisory locks. |
| Migrations         | Alembic                                  | Versioned schema; they run on every install and update. |
| Background jobs    | One-shot commands run by systemd timers (or a loop in the `worker` container) | No scheduler process, Redis or Celery to keep alive; a database advisory lock means an overlapping run exits instead of doubling the work. |
| Money              | `decimal.Decimal` everywhere, NUMERIC in DB | No float drift. Rounding only for display; largest-remainder allocation so partner shares sum exactly. |
| Time               | `timestamptz` (UTC) in DB; accounting days in the panel's time zone (any IANA zone, UTC on a new install) | Correct cross-platform comparison; accounting days computed in the business time zone. |
| Auth               | Argon2id hashes, server-side sessions in DB, HttpOnly+Secure+SameSite cookies, CSRF header, login throttling, one action password | Revocable sessions, no tokens in JS storage. See SECURITY.md. |
| Frontend           | React + TypeScript + Vite, Mantine UI, Recharts, react-i18next | Mantine has first-class RTL; English by default, Arabic built in. |
| Deployment         | Native systemd services (recommended), or Docker Compose (db, migrate, api, worker, web) | Both come back by themselves after a reboot. |

## Backend layout (`backend/app`)

```
core/         config, money (Decimal/rounding/allocation), units, energy, timeutil
              (accounting days, interval splitting/merging), security (hashing, permissions)
db/           engine/session, declarative base
models/       SQLAlchemy models (tables: docs/DATABASE.md)
schemas/      request/response models
api/          FastAPI routers
services/     accounting engine, distribution, partners, dues, invoices, electricity, sync, ...
integrations/ one module per outside source (Clore, Kryptex, Salad, market, prices, ASICs on the LAN)
worker.py     one sync pass (python -m app.worker)
cli.py        create-admin, set-owner, read-machines, add-miner
```

## Accounting principles

1. **Facts vs estimates are separate rows, never summed.** Every revenue record has
   `nature ∈ {actual, estimate}` and a `source` (`platform_reported`, `wallet_payout`,
   `manual_adjustment`, `rental_snapshot_estimate`, `csv_import`; `hashrate_estimate` only on days
   booked before the hashrate estimate was removed).
2. **One recognition method per device per period.** Mining revenue is recognised from
   exactly one of: pool-reported earnings, confirmed wallet payouts, documented manual
   adjustment. Others are kept for reconciliation only.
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

The detailed rules are in [ACCOUNTING.md](ACCOUNTING.md).

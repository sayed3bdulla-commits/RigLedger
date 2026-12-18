# RigLedger

A self-hosted panel for people who run graphics cards and ASIC miners together with partners.
It follows what each machine earns from GPU rental (Clore.ai, Salad) and mining (Kryptex pool,
ASICs on the local network), what it costs in electricity, and splits the result between any
number of partners: daily shares, monthly dues, payments and PDF invoices.

Arabic (right-to-left) is the default interface language; English is built in.

> Status: used in production by its first owner. Expect rough edges; issues and pull requests are
> welcome.

## Features

- **Partners and projects**: any number of partners and projects; each partner's share comes from
  what they put in, per machine or per card, with history kept when shares change.
- **Accounting**: daily profit per machine (rental, mining, platform fees, electricity, expenses),
  split by ownership to the cent (largest remainder), money as exact decimals end to end.
- **Monthly dues and invoices**: each month paid on its own, part payments, loss months, late
  adjustments, real electricity bills, and a bilingual PDF invoice per partner.
- **Earnings & machines**: live card telemetry from a small agent (Ubuntu, HiveOS, Windows),
  uptime, rented / mining / idle time, and mining control (the agent keeps one miner running).
- **Platforms**: Clore.ai (read-only API key), Kryptex pool (public wallet addresses), ASICs read
  on the LAN (cgminer, IceRiver), Salad (you type the app's lifetime earnings; see below).
- **Market**: public GPU rental prices and Salad's public demand list, to compare rental and mining.
- **Security**: Argon2 passwords, an action password for every change, CSRF protection, login
  throttling, an append-only audit log, undo for payments, daily backups.

## Screenshots

_Coming soon._ <!-- docs/screenshots/overview.png, earnings.png, market.png -->

## Quick start

You need a machine that stays on (Ubuntu 24.04 recommended) and a public HTTPS address in front
of the panel: a reverse proxy with a certificate, or a tunnel such as Tailscale Funnel or
Cloudflare Tunnel. The panel itself listens on `127.0.0.1:8080` only.

### Docker

```bash
git clone <this repository> gpu-platform && cd gpu-platform
PANEL_TIMEZONE=Asia/Riyadh bash scripts/setup-env.sh panel.example.com   # writes .env with fresh secrets
docker compose up -d --build
docker compose exec api python -m app.cli create-admin --username admin  # asks for a password
```

Then point your HTTPS proxy or tunnel at `http://127.0.0.1:8080` and open `https://panel.example.com`.

### Native Ubuntu (no Docker)

Use this on a machine that is rented on Clore, where Docker images may be removed by the host
service. Build the release on any machine with Node.js 22, copy it over, and install:

```bash
bash scripts/make-release.sh                        # builds the frontend, packs release/gpu-platform.tar.gz
scp release/gpu-platform.tar.gz <user>@<ubuntu-host>:~/
# on the Ubuntu machine:
mkdir ~/gpu-platform && tar -xzf ~/gpu-platform.tar.gz -C ~/gpu-platform && cd ~/gpu-platform
sudo PANEL_TIMEZONE=Asia/Riyadh bash scripts/install-native.sh panel.example.com
sudo bash scripts/create-admin.sh admin
```

After installing, add machines from the panel's «Add machine» button: a GPU machine gets a code and
one terminal command (Linux/HiveOS or Windows) and its agent finds the cards; an ASIC needs only its
LAN IP. Optional: `miners.list.example` → `miners.list` links pool workers to machines at install.
The step-by-step guide, including Tailscale Funnel and off-machine backups, is in
[docs/INSTALL_UBUNTU.md](docs/INSTALL_UBUNTU.md) (Arabic).

### Development

```bash
docker compose -f docker-compose.dev.yml up -d --wait     # PostgreSQL 16 on 127.0.0.1:5433
cd backend && python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/alembic -x database_url=postgresql+psycopg://gpu:gpu@127.0.0.1:5433/gpu_dev upgrade head
.venv/bin/python -m app.cli create-admin --username admin
.venv/bin/pytest && .venv/bin/ruff check app tests migrations
.venv/bin/uvicorn app.main:app --reload                   # API on :8000
cd ../frontend && npm ci && npm test && npm run dev       # UI on http://localhost:5173
python3 -m unittest deploy/native/test_gpu_agent.py       # the machine agent
```

## Configuration

All settings are environment variables (`.env` for Docker, `/etc/gpu-platform/env` for a native
install). [.env.example](.env.example) lists every one with a placeholder. Business settings
(tariffs, exchange rates, shares, fees) are kept in the database and edited in the panel.

| Variable | Default | What it does |
|---|---|---|
| `APP_ENV` | `development` | `production` turns on HTTPS-only cookies, HSTS and the checks below |
| `SECRET_KEY` | — (required) | 32+ random characters; signs sessions |
| `PUBLIC_BASE_URL` | `http://localhost:8000` | The panel's public address (`https://` in production); install commands for new machines use it |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | Host names the panel answers to, comma separated |
| `DATABASE_URL` | local dev database | PostgreSQL URL (`postgresql+psycopg://…`) |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `gpu` / — / `gpu` | Docker only: the database container |
| `DEFAULT_TIMEZONE` | `Asia/Bahrain` | Accounting timezone of a new install (IANA name); later changed in Settings |
| `LOCAL_CURRENCY` | `BHD` | Code of the local currency electricity is priced in, beside USD |
| `LOCAL_CURRENCY_LABEL_AR` | `د.ب` | Its short Arabic label |
| `LOCAL_CURRENCY_NAME_EN` / `_AR` | Bahraini dinars / الدينار البحريني | Its name on invoices |
| `LOCAL_CURRENCY_SUBUNIT_EN` / `_AR` | fils / فلس | A thousandth of it; empty hides it |
| `CLORE_API_KEY` | empty | Clore.ai API key, used read-only, never sent to the browser |
| `KRYPTEX_ADDRESSES` | empty | `coin:address` pairs of public wallet addresses (also addable in the panel) |
| `MARKET_ENABLED` | `true` | Read public GPU rental prices and Salad's public demand list hourly |
| `CORS_ORIGINS` | empty | Only if the frontend is served from another origin |
| `ENABLE_API_DOCS` | `true` (`false` in the templates) | Swagger UI at `/api/docs` |
| `REQUIRE_ACTION_PASSWORD` | `true` | Every change asks for the user's action password |
| `SESSION_IDLE_MINUTES` / `SESSION_ABSOLUTE_HOURS` / `SESSION_REMEMBER_DAYS` | 720 / 168 / 90 | Session lifetimes |
| `LOGIN_WINDOW_MINUTES` / `LOGIN_MAX_FAILURES_PER_USER` / `_PER_IP` | 15 / 5 / 20 | Login throttling |
| `PASSWORD_MIN_LENGTH` | 12 | Minimum password length |
| `PDF_FONT_PATH` | found automatically | A TTF font with Arabic glyphs for invoice PDFs |
| `LOCAL_AGENT_TOKEN_FILE` | empty | Native install: where the worker leaves the token for an agent on the same machine |
| `WEB_PORT` | 8080 | Docker only: loopback port of the web container |

The local currency's exchange rate to USD is the editable `BHD` row under Settings → exchange
rates (seeded at the Bahraini dinar peg). To use another currency, add a new rate for that row and
set the `LOCAL_CURRENCY*` names; stored history keeps the `BHD` code.

## Salad

The panel **never signs in to Salad**, keeps no Salad cookie and calls no account endpoint: Salad's
terms forbid automated use of the site. What Salad paid you is your own entry of the app's lifetime
earnings, for the account or for one machine. The only call is Salad's public demand monitor
(`GET https://app-api.salad.com/api/v2/demand-monitor/gpu`, no login, nothing about you), read at
most once an hour when `MARKET_ENABLED=true`. Set it to `false` to make no outside market calls.

## Repository layout

```
backend/     FastAPI + SQLAlchemy + Alembic (Python 3.12+), tests against a real PostgreSQL
frontend/    React + TypeScript + Mantine (Arabic RTL first, English)
deploy/      native services, nginx, the machine agent and its installers
scripts/     setup, install, backup and restore helpers (Linux and Windows)
docs/        architecture, accounting rules, database, security, integration notes
```

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Licensed under the
[MIT License](LICENSE).

---

## بالعربية

**RigLedger** لوحة تُشغَّل على جهازك لمن يدير كروت شاشة وأجهزة ASIC مع شركاء. تتابع ما يربحه كل جهاز
من التأجير (Clore.ai وSalad) والتعدين (مجمّع Kryptex وأجهزة ASIC على الشبكة المحلية)، وتكلفة الكهرباء،
وتوزّع النتيجة على **أي عدد من الشركاء**: حصص يومية، ومستحقات شهرية، ودفعات، وفواتير PDF.

**المزايا:** شركاء ومشاريع بلا حد، حصة كل شريك حسب مساهمته مع حفظ التاريخ، محاسبة دقيقة إلى السنت،
مستحقات شهرية ودفعات جزئية وفواتير بالعربية والإنجليزية، قراءة الكروت من وكيل صغير (Ubuntu وHiveOS
وWindows)، أسعار التأجير في السوق، وحماية بكلمة سر للإجراءات وسجل تدقيق ونسخ احتياطي يومي.

**التشغيل السريع:**

- **Docker:** `bash scripts/setup-env.sh panel.example.com` ثم `docker compose up -d --build` ثم
  `docker compose exec api python -m app.cli create-admin --username admin`.
- **Ubuntu بدون Docker:** `sudo bash scripts/install-native.sh panel.example.com` من الحزمة، ثم
  `sudo bash scripts/create-admin.sh admin`. الدليل الكامل: [docs/INSTALL_UBUNTU.md](docs/INSTALL_UBUNTU.md).
- ضع عنوان HTTPS عامًا أمام `127.0.0.1:8080` (وكيل عكسي أو نفق مثل Tailscale Funnel).

**الإعدادات:** كلها متغيرات بيئة، وكل متغير موجود في [.env.example](.env.example). المنطقة الزمنية
(`DEFAULT_TIMEZONE`) والعملة المحلية (`LOCAL_CURRENCY` وأسماؤها) قابلة للتغيير؛ الافتراضي البحرين
والدينار البحريني.

**Salad:** اللوحة لا تسجّل الدخول إلى Salad أبدًا، لأن شروطهم تمنع الاستخدام الآلي للموقع. أنت تكتب إجمالي
أرباح التطبيق بنفسك. الطلب الوحيد هو قائمة الطلب العامة (بدون تسجيل دخول)، مرة كل ساعة على الأكثر، ويمكن
إيقافه بـ `MARKET_ENABLED=false`.

الرخصة: MIT.

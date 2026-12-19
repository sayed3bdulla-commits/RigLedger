# Authentication & access control

Code: `backend/app/core/security.py`, `backend/app/services/auth.py`, `backend/app/api/deps.py`,
`backend/app/api/auth.py`, `backend/app/api/users.py`, `backend/app/services/enrolment.py`.
Tests: `backend/tests/test_security.py`, `backend/tests/test_auth_api.py` and the API tests.

## Accounts, roles and the owner

| Role              | view | edit_operations | manage_partners | admin |
|-------------------|:----:|:---------------:|:---------------:|:-----:|
| `viewer`          |  ✓   |                 |                 |       |
| `editor`          |  ✓   |        ✓        |                 |       |
| `partner_manager` |  ✓   |                 |        ✓        |       |
| `admin`           |  ✓   |        ✓        |        ✓        |   ✓   |

- `view`: every page and figure. `edit_operations`: machines, expenses, tariffs, imports.
  `manage_partners`: partners, contributions, ownership, payments, invoices. `admin`: settings,
  platform links, the rest.
- **The owner** is one admin account: the first one created (`python -m app.cli create-admin
  --username <name>`; the password is prompted and not echoed, or read with `--password-stdin`,
  never a command-line argument). `python -m app.cli set-owner --username <name>`, run on the
  server, moves the role to another account. The CLI refuses a second admin unless you pass
  `--allow-additional`. Use your own user name, not a guessable one like `admin`.
- **Only the owner manages users**: creating accounts, resetting passwords, changing roles and
  switching accounts on or off. Other admins see the list only.
- The last active admin cannot be deactivated or demoted, and the owner cannot be removed from
  admin. Users who appear in the audit log can only be deactivated, never deleted.
- **Partners see every partner.** Accounts made for partners are admins: each partner sees all
  partners' figures, shares, payments and invoices, by design, because the books are shared. Give
  an account a lower role, or no account, if that is not wanted.

## The action password

- One password for every change in the panel, set and changed only by the owner (Settings ›
  General), with their sign-in password. It may not be the same as the owner's sign-in password.
  The owner can lend it to a partner and change it again at any time.
- Every POST/PUT/PATCH/DELETE asks for it (`X-Action-Password`), checked after the account's own
  permission. Exempt: signing out; changing a password (which takes the current password instead);
  previews that store nothing (a CSV import's column preview); and «Refresh data» (a sync pass
  now), which changes no figure by hand. `REQUIRE_ACTION_PASSWORD=false` turns it off; keep it on
  in production.
- Wrong action passwords, and wrong current passwords where a change asks for one, are counted
  in the sign-in window: 5 per account (`LOGIN_MAX_FAILURES_PER_USER`) or 10 per address, then
  `429` with `Retry-After`. Each failure is written to the audit log (`action_password_failed`,
  `own_password_failed`).
- «Refresh data» (`POST /api/sync/run`) takes the same database lock as the scheduled pass
  (`409` while one runs) and refuses a repeat within 60 seconds (`429`), so the platforms are never
  asked in bursts.

## Passwords

- Hashed with Argon2id (argon2-cffi defaults: RFC 9106 low-memory profile). Hashes are
  re-hashed automatically on login if the parameters change. At most two hashes run at once; a
  request that gets no turn within a few seconds is answered `503 busy`, so a burst of sign-ins
  can't exhaust memory.
- Policy: at least 12 characters (`PASSWORD_MIN_LENGTH`), must not contain the username,
  and at least 5 distinct characters.
- An unknown username is checked against a dummy hash, so response time doesn't reveal
  which accounts exist. Wrong password, unknown user and deactivated account all return
  the same `401 invalid_credentials`.

## Sessions

- A random 256-bit token is stored in an HttpOnly, SameSite=Strict cookie. In production
  the cookie is `__Host-gpu_session` with `Secure`, so it is HTTPS-only, has no Domain and
  uses Path=/. The database stores only the token's SHA-256 hash. A new token is issued at every
  sign-in.
- A normal session ends after 12 h without activity (`SESSION_IDLE_MINUTES`) and after 7 days
  in any case (`SESSION_ABSOLUTE_HOURS`).
- **"Stay signed in"** makes a session that lasts `SESSION_REMEMBER_DAYS` (90) and is renewed
  while the device is used, with no idle limit, but never beyond 180 days from its sign-in (or the
  remember period, if set longer). Don't tick it on a shared device.
- Server-side revocation: signing out ends the session. A role change, deactivation or a
  password reset by the owner ends all of that user's sessions. Changing your own password ends
  every session except the current one.

## CSRF and cross-site requests

- Every POST/PUT/PATCH/DELETE from a signed-in user must carry `X-CSRF-Token`. The token
  is `HMAC-SHA256(SECRET_KEY, session token hash)`. It stays the same for the session
  (several tabs work), it can't be forged without `SECRET_KEY`, and it is useless without
  the cookie. The SPA gets it from `/api/auth/login` or `/api/auth/me`.
- An origin guard rejects state-changing `/api/*` requests whose `Origin` header isn't
  `PUBLIC_BASE_URL` (or `CORS_ORIGINS`), and any request marked `Sec-Fetch-Site: cross-site`.
  CORS is off unless `CORS_ORIGINS` is set.

## Brute-force protection

- Every sign-in attempt is recorded in `login_attempts`.
- 20 failures from one address within 15 minutes stop that address (`429 too_many_attempts`
  with `Retry-After`), whatever name it tries. 5 failures for one username stop the addresses
  that took part in them, but not an address with no failure in the window, so nobody can keep
  the owner out by typing wrong passwords for their name. Configure with
  `LOGIN_MAX_FAILURES_PER_USER`, `LOGIN_MAX_FAILURES_PER_IP` and `LOGIN_WINDOW_MINUTES`.
- nginx also limits sign-in and enrolment to 10 requests a minute per address (bursts of 10),
  and telemetry to 300 a minute (`deploy/native/gpu-platform.nginx.conf`,
  `frontend/deploy/nginx.conf`).
- The client address: nginx takes the last `X-Forwarded-For` value (the one the HTTPS front
  added) and overwrites the header to uvicorn, which trusts only nginx. The HTTPS front must pass
  the visitor's address (docs/INSTALL.md shows how to check).

## Endpoints that need no sign-in

| Endpoint | What protects it |
|---|---|
| `POST /api/auth/login` | throttling above, the hashing limit, nginx rate limit |
| `POST /api/agent/enroll` | a one-time 192-bit code, stored as a hash, used once; a wrong, used or replaced code gets the same answer; 10 failures per address in 15 minutes stop that address; nginx rate limit. Codes don't expire: make a new one to cancel an unused one. |
| `POST /api/telemetry` | the machine's own 256-bit token (stored as a hash) as a Bearer token; archived machines are refused; bounded payload (64 GPUs, limited string lengths); the reply never carries a command; nginx rate limit |
| `GET /agent/{name}` | four fixed files only (install scripts and agents, no secret), nothing from the request joined to a path, plain text with `nosniff`, unknown names `404` |
| `GET /api/health`, `/api/health/ready` | says only whether the API and database answer |

## Audit

- `services/audit.record()` writes to `audit_log` in the same transaction as the change.
  Each row holds the acting user, action, entity, old and new values (only the fields
  that changed; password hashes and other secrets stripped), address and request id.
- Nearly every change is recorded: users and passwords, sign-in and sign-out, failed action and
  current passwords, partners and shares, money (payments, bills, prices, sales, expenses),
  machines and enrolment, settings, imports and undo.
- `audit_log` is append-only, enforced by a database trigger.
- The request id is always made by the server and returned as `X-Request-ID`; it groups an
  action's rows for «undo». An id the client sends is kept apart (`X-Client-Request-ID`).

## Response hardening

`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`,
`Permissions-Policy`, `Cross-Origin-Opener-Policy`, and `Cache-Control: no-store` on
`/api/*`. In production also `Strict-Transport-Security` and a Host allow-list
(`ALLOWED_HOSTS`). The SPA is served with a Content-Security-Policy (`default-src 'self'`, no
inline scripts, `frame-ancestors 'none'`; `frontend/deploy/static-headers.conf`).

## ASICs on the local network

Adding an ASIC by IP (admin and the action password) only accepts private LAN addresses: loopback,
link-local and metadata addresses, the Docker bridge, Tailscale's `100.100.100.100` and the
panel machine's own addresses are refused. The panel only asks the cgminer API (TCP 4028) or the
IceRiver status page (HTTP 80), and a cgminer reply is cut off at 1 MiB.

## Services (native install)

The API, sync and ASIC reader run as the unprivileged `gpupanel` user under systemd sandboxing
(read-only system, no home directories, private `/tmp` and devices, no capabilities, a system-call
filter that answers `EPERM`; see `deploy/native/*.service`). The agent on the panel's machine
loads only its own small env files, never the panel's secrets. The backup runs as root (it hands
the dump from `postgres` to the `gpubackup` group) without sandboxing, like the legacy miner control.
The settings file `/etc/gpu-platform/env` is `640 root:gpupanel`; backups are `640
root:gpubackup`, and the SSH key that pulls them can only list and fetch them.

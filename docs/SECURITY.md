# Authentication & access control

Implemented in Phase 3. Code: `backend/app/core/security.py`, `backend/app/services/auth.py`,
`backend/app/api/deps.py`, `backend/app/api/auth.py`, `backend/app/api/users.py`.
Tests: `backend/tests/test_security.py`, `backend/tests/test_auth_api.py`.

## Accounts and roles

| Role              | view | edit_operations | manage_partners | admin |
|-------------------|:----:|:---------------:|:---------------:|:-----:|
| `viewer`          |  ✓   |                 |                 |       |
| `editor`          |  ✓   |        ✓        |                 |       |
| `partner_manager` |  ✓   |                 |        ✓        |       |
| `admin`           |  ✓   |        ✓        |        ✓        |   ✓   |

- `view`: dashboards and reports. `edit_operations`: devices, expenses, tariffs, manual
  revenue. `manage_partners`: partners, contributions, ownership, withdrawals. `admin`:
  users, settings, API keys, backups.
- The first admin is created on the server: `python -m app.cli create-admin --username <name>`
  (the password is prompted and not echoed, or read with `--password-stdin`; it is never a
  command-line argument). The CLI refuses to create a second admin unless you pass
  `--allow-additional`.
- The last active admin cannot be deactivated or demoted (HTTP 409).
- Users who appear in the audit log can only be deactivated, never deleted.

## Passwords

- Hashed with Argon2id (argon2-cffi defaults: RFC 9106 low-memory profile). Hashes are
  re-hashed automatically on login if the parameters change.
- Policy: at least 12 characters (`PASSWORD_MIN_LENGTH`), must not contain the username,
  and at least 5 distinct characters.
- An unknown username is checked against a dummy hash, so response time doesn't reveal
  which accounts exist. Wrong password, unknown user and deactivated account all return
  the same `401 invalid_credentials`.

## Sessions

- A random 256-bit token is stored in an HttpOnly, SameSite=Strict cookie. In production
  the cookie is `__Host-gpu_session` with `Secure`, so it is HTTPS-only, has no Domain and
  uses Path=/. The database stores only the token's SHA-256 hash.
- A session expires after 12 h without activity (`SESSION_IDLE_MINUTES`) and after 7 days
  in any case (`SESSION_ABSOLUTE_HOURS`).
- Server-side revocation: logout ends the session. A role change, deactivation or admin
  password reset ends all of that user's sessions. Changing your own password ends every
  session except the current one.

## CSRF and cross-site requests

- Every POST/PUT/PATCH/DELETE from a signed-in user must carry `X-CSRF-Token`. The token
  is `HMAC-SHA256(SECRET_KEY, session token hash)`. It stays the same for the session
  (several tabs work), it can't be forged without `SECRET_KEY`, and it is useless without
  the cookie. The SPA gets it from `/api/auth/login` or `/api/auth/me`.
- An origin guard rejects state-changing `/api/*` requests whose `Origin` header isn't
  `PUBLIC_BASE_URL` (or `CORS_ORIGINS`), and any request marked `Sec-Fetch-Site: cross-site`.

## Brute-force protection

- Every attempt is recorded in `login_attempts`.
- After 5 failures for one username, or 20 from one IP, within 15 minutes, login answers
  `429 too_many_attempts` with `Retry-After`, even when the password is correct.
  Configure with `LOGIN_MAX_FAILURES_PER_USER`, `LOGIN_MAX_FAILURES_PER_IP` and
  `LOGIN_WINDOW_MINUTES`.
- The client IP is `request.client.host`. In production uvicorn must run with
  `--proxy-headers --forwarded-allow-ips=<nginx address>` so this is the real client and
  not Nginx (configured in Phase 8).

## Audit

- `services/audit.record()` writes to `audit_log` in the same transaction as the change.
  Each row holds the acting user, action, entity, old and new values (only the fields
  that changed; secrets stripped), IP and request id.
- Logged so far: user create/update, password changes, login and logout.
- `audit_log` is append-only, enforced by a database trigger.
- Every response carries `X-Request-ID` (reused from the request if it is well-formed),
  so audit rows can be matched to server logs.

## Response hardening

`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`,
`Permissions-Policy`, `Cross-Origin-Opener-Policy`, and `Cache-Control: no-store` on
`/api/*`. In production also `Strict-Transport-Security` and a Host allow-list.
A Content-Security-Policy will be set in Nginx (Phase 8).

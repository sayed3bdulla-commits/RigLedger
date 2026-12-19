# Security policy

## Reporting a vulnerability

Please report security problems privately, through GitHub's **Report a vulnerability** button
(Security tab → Advisories) on this repository. Do not open a public issue for them.

Include what you found, how to reproduce it, and the version (commit) you tested. You should get
an answer within a week. Fixes are released as soon as they are ready, and reporters are credited
unless they ask not to be.

## Supported versions

Only the latest commit on the default branch is supported.

## Running the panel safely

- Keep `.env` / `/etc/gpu-platform/env` private: they hold `SECRET_KEY`, the database password and
  platform keys. Never commit them; only `.env.example` (placeholders) belongs in the repository.
- Serve the panel over HTTPS only (`APP_ENV=production` enforces an `https://` `PUBLIC_BASE_URL`).
- Keep `REQUIRE_ACTION_PASSWORD=true` and `ENABLE_API_DOCS=false` in production. The action
  password is the owner's; lending it lets the borrower make changes (not manage users), so
  change it when the loan is over.
- Partner accounts see every partner's figures by design (the books are shared); give an account
  a lower role, or none, where that is not wanted.
- Don't tick "Stay signed in" on a shared device: such a session lasts up to 90 days.
- Backups contain accounting data and password hashes: store them encrypted or offline.

How the panel protects sessions, passwords, the action password, the public endpoints and the
audit log is described in [docs/SECURITY.md](docs/SECURITY.md).

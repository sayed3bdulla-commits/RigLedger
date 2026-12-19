# Installing RigLedger

This guide installs the panel on Ubuntu 24.04 and puts it on a public HTTPS address. Two ways:

- **Native** (recommended): system services, no Docker. Includes the sync, the ASIC reader, the
  sensor agent for the panel's own machine and daily backups. Use it on a machine rented out on
  Clore: Clore's hosting service may remove Docker images.
- **Docker Compose**: the panel, the sync and the ASIC reader in containers; backups are yours to
  schedule (see [Backups](#backups)).

Either way the panel listens on `127.0.0.1:8080` only. Something in front of it gives the public
HTTPS address: see [Public HTTPS address](#public-https-address).

The Arabic guide is [INSTALL_UBUNTU.md](INSTALL_UBUNTU.md).

## 1. Native install

The installer adds its own user (`gpupanel`), folder (`/opt/gpu-platform`), PostgreSQL database
and role (`gpu_platform`). It doesn't touch other databases, programs or the firewall, and keeps
secrets and data when run again.

Build the release on any machine with Node.js 22 and copy it over:

```bash
bash scripts/make-release.sh
scp release/gpu-platform.tar.gz <user>@<ubuntu-host>:~/
```

On the Ubuntu machine:

```bash
rm -rf ~/gpu-platform && mkdir ~/gpu-platform && tar -xzf ~/gpu-platform.tar.gz -C ~/gpu-platform && cd ~/gpu-platform
sudo PANEL_TIMEZONE=Europe/Berlin bash scripts/install-native.sh panel.example.com
```

- `panel.example.com` is the public host name the panel will be reached at.
- `PANEL_TIMEZONE` is optional: any IANA zone; by default the machine's own zone, else UTC. It can
  be changed later in Settings › General.
- `PANEL_CJK_FONTS=1` (optional) also installs Chinese/Japanese/Korean fonts for the PDFs.

It takes about a minute and ends with a line starting `ready:`. Then create your account. Pick
your own user name (not `admin`); the password needs 12+ characters and is typed only in the
terminal:

```bash
sudo bash scripts/create-admin.sh <your-user-name>
```

The first account is the **owner**: the only one who sets the action password (Settings ›
General) that every change in the panel asks for. Sign in and set it before anything else.

The settings file is `/etc/gpu-platform/env` (readable by root and the panel only). After editing
it: `sudo systemctl restart gpu-platform-api`.

## 2. Docker Compose

```bash
git clone https://github.com/sayed3bdulla-commits/RigLedger.git rigledger && cd rigledger
PANEL_TIMEZONE=Europe/Berlin bash scripts/setup-env.sh panel.example.com
docker compose up -d --build
docker compose exec api python -m app.cli create-admin --username <your-user-name>
```

`setup-env.sh` writes `.env` with fresh secrets (it never overwrites one). Every variable in
[.env.example](../.env.example) can be added to `.env`; the containers read all of it. Add
`EXTRA_FONTS=fonts-noto-cjk` before building for Chinese/Japanese/Korean names in PDFs.
After changing `.env`: `docker compose up -d`.

Services: `db`, `migrate` (runs the migrations, then stops), `api`, `worker` (the sync every 15
minutes and the ASICs every minute) and `web` (nginx on `127.0.0.1:8080`, serving the app, `/api/`
and `/agent/`).

## Public HTTPS address

Pick one. In every case the front must pass the client's address in `X-Forwarded-For` (all three
below do), so the login throttling sees real visitors.

**A reverse proxy with a certificate** (any server with ports 80/443 open). With Caddy, which
gets the certificate itself, `/etc/caddy/Caddyfile`:

```
panel.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

nginx with certbot works the same way: a server block for the host name with
`proxy_pass http://127.0.0.1:8080;` and `proxy_set_header X-Forwarded-For $remote_addr;`.

**Cloudflare Tunnel** (no open ports; the domain is on Cloudflare): create a tunnel in the
Cloudflare dashboard (Zero Trust › Networks › Tunnels), install `cloudflared` with the command it
shows, and add a public hostname `panel.example.com` → `http://127.0.0.1:8080`.

**Tailscale Funnel** (no open ports, no domain needed; the address is `<machine>.<tailnet>.ts.net`):

1. In the Tailscale admin console rename the machine to a name without personal data (for example
   `gpu-panel`): the name is published in a public certificate log once HTTPS is on.
2. Under DNS, turn on MagicDNS, then Enable HTTPS.
3. Install with that name (`install-native.sh <machine>.<tailnet>.ts.net`), then:

   ```bash
   sudo tailscale funnel --bg 8080
   tailscale funnel status          # to stop: sudo tailscale funnel reset
   ```

   Public DNS can take about 10 minutes. Check your Tailscale plan's terms before publishing
   a project that earns money.

`PUBLIC_BASE_URL` must be the address your machines reach the panel at: the install commands the
panel shows use it.

### Check from outside your network

Open the address from a phone on mobile data (Wi-Fi and any VPN off) and sign in. Then type a wrong
password once and look at the recorded addresses (native install):

```bash
sudo -u postgres psql -d gpu_platform -Atc "select host(ip_address), count(*) from login_attempts group by 1"
```

Your phone's public address should appear. If you see only `127.0.0.1`, the real address isn't
passed through and every visitor shares one login limit: fix the front before going on.

## 3. Platforms

- **Clore.ai**: put the API key (Clore dashboard › API) after `CLORE_API_KEY=` in the settings file
  and restart. Then press «Refresh data» in the header and link the server to its machine in
  Settings › Platforms. The key is only used to read.
- **Kryptex pool**: Settings › Platforms › add a Kryptex account (coin and wallet address or mining
  e-mail), then link each worker to its machine. After any refusal from Kryptex that account rests
  6 hours, so your address isn't banned.
- **Salad**: type the app's lifetime earnings for the account or a machine; the panel never signs
  in to Salad.
- Clore earnings history can be imported from the dashboard's CSV export.

## 4. Adding machines

On **Earnings & machines** press «Add machine».

- **GPU machine** (Linux, HiveOS or Windows): an optional name, then copy the one command shown and
  run it in the machine's terminal (Linux/HiveOS with sudo, Windows in PowerShell). The code in it
  works until it is used or replaced by a new one. The agent finds the cards (`nvidia-smi`) and
  sends temperatures, power and load every minute; it never changes fan, power or clock settings.
  To replace a machine's token, make a new code for it and run the new command.
- **The panel's own machine** (native install, with NVIDIA cards): nothing to do when it is the only
  machine or the Clore server — the sync gives the agent that came with the panel its token. Otherwise
  add it the same way and run the command on it; the installer sees the panel is there and only gives
  that agent its token.
- **ASIC**: its name (optional) and LAN IP. The panel asks it for its status over the cgminer API
  (port 4028) or IceRiver's web page, every minute.

Optional on a native install: `deploy/native/miners.list.example` → `miners.list` ties pool workers
to machines at install time; `machines.list.example` → `machines.list` adds ASICs from a file.

## Backups

**Native:** a dump is made every day at 03:30 in `/var/backups/gpu-platform` (the 14 newest, plus
one per month for 12 months). To also keep them on a Windows PC, run in PowerShell inside the
project folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\setup-backup-pull.ps1 -SshHost <ubuntu-host>
```

Copy the line starting with `ssh-ed25519` and authorise it on the Ubuntu machine (that key can only
download backups):

```bash
sudo bash ~/gpu-platform/scripts/add-backup-key.sh "ssh-ed25519 ..."
```

Backups go to `C:\GPU-Backups`, outside any folder synced to the cloud: they hold the accounts.
Try one pull, then read `C:\GPU-Backups\pull.log`:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\pull-backups.ps1 -SshHost <ubuntu-host>
```

To restore (a safety dump of the current state is taken first):

```bash
sudo bash ~/gpu-platform/scripts/restore-backup.sh /var/backups/gpu-platform/<file>.dump
```

**Docker:** schedule a dump yourself, for example from cron on the host:

```bash
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > rigledger-$(date +%F).dump
```

Keep backups encrypted or offline: they hold accounting data and password hashes.

## Daily running (native)

| What | Command |
|---|---|
| Status | `systemctl status gpu-platform-api nginx postgresql` |
| Logs | `journalctl -u gpu-platform-api -n 100 -f` |
| Restart the panel | `sudo systemctl restart gpu-platform-api` |
| Update | Copy the new release over, unpack it, run the install command again. Secrets and data stay; migrations run by themselves. |
| Sync log | `journalctl -u gpu-platform-sync -n 50` |
| Sync now | `sudo systemctl start gpu-platform-sync.service` (or «Refresh data» in the panel) |
| Timers | `systemctl list-timers 'gpu-platform-*' --no-pager` |
| Will it all come back after a reboot? | `sudo bash scripts/check-boot.sh` |

Two read-only reports, safe to share (no keys, tokens, wallet addresses or renter details):
`sudo bash scripts/diagnose.sh` shows what the panel last received from Clore (server state,
prices, hours, balances); `sudo bash scripts/diagnose-stats.sh` shows the figures behind the pages
(machines, cards and projects, the last 8 days per machine, today's arrivals, latest readings).

Legacy: a machine set up with a miner before the panel dropped its mining switch keeps
`gpu-platform-miner-control.timer` (native) or the agent's miner settings; they keep the miner
running and need nothing from you. New installs don't use them.

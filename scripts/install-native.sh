#!/usr/bin/env bash
# Installs or updates the panel as system services, without Docker. Run from the unpacked release:
#   sudo bash scripts/install-native.sh panel.example.com
# Optional, on the same line before "bash":
#   PANEL_TIMEZONE=Area/City  the accounting timezone of a first install (default: this machine's,
#                             else UTC); later changed in Settings.
#   PANEL_CJK_FONTS=1         also install fonts-noto-cjk, so Chinese/Japanese/Korean names print
#                             in the PDFs (about 60 MB).
# The local currency is chosen in the panel (Settings > General); a new install starts in USD only.
#
# Additive on a shared machine: it creates its own user, directory, database and role, and doesn't
# touch other databases, programs or the firewall. Existing secrets and data are kept on re-runs.
set -euo pipefail
cd "$(dirname "$0")/.."
SRC="$PWD"

host="${1:-}"
if [[ ! "$host" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]]; then
  echo "usage: sudo bash scripts/install-native.sh <public host name, without https://>" >&2
  exit 2
fi
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 2; }
[[ -f frontend/dist/index.html ]] || { echo "frontend/dist is missing from this release" >&2; exit 1; }

APP=/opt/gpu-platform
ENV_FILE=/etc/gpu-platform/env
DB=gpu_platform
export DEBIAN_FRONTEND=noninteractive

# Our port must be free unless a previous install of ours holds it.
for port in 8080 8001; do
  if ss -tln | awk '{print $4}' | grep -qE "[:.]${port}\$" \
      && [[ ! -f /etc/nginx/sites-enabled/gpu-platform ]]; then
    echo "port $port is already in use; nothing was changed" >&2
    exit 1
  fi
done

echo "==> packages"
nginx_was_installed=yes; command -v nginx >/dev/null || nginx_was_installed=no
apt-get update -qq
apt-get install -y -qq nginx python3-venv fonts-noto-core postgresql curl openssl >/dev/null
if [[ ${PANEL_CJK_FONTS:-} == 1 ]]; then
  apt-get install -y -qq fonts-noto-cjk >/dev/null
fi
# A fresh nginx serves its welcome page on port 80; this panel doesn't need that.
if [[ $nginx_was_installed == no ]]; then
  rm -f /etc/nginx/sites-enabled/default
fi

echo "==> files"
id gpupanel >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin gpupanel
mkdir -p "$APP/backend" "$APP/web" /etc/gpu-platform
rm -rf "${APP:?}/backend/app" "${APP:?}/backend/migrations" "${APP:?}/web/"*
cp -r backend/app backend/migrations backend/alembic.ini backend/pyproject.toml \
      backend/requirements.lock "$APP/backend/"
cp -r frontend/dist/. "$APP/web/"
# What new machines download from /agent/: the API finds them at the same places under $APP as in
# the release (app/api/agent_files.py). No secrets in them.
install -D -m 644 deploy/agent/install.sh "$APP/deploy/agent/install.sh"
install -D -m 644 deploy/agent/install.ps1 "$APP/deploy/agent/install.ps1"
install -D -m 644 deploy/native/gpu-agent.py "$APP/deploy/native/gpu-agent.py"
install -D -m 644 scripts/windows/gpu-agent.ps1 "$APP/scripts/windows/gpu-agent.ps1"
chmod -R a+rX "$APP"

echo "==> python environment"
[[ -x $APP/venv/bin/python ]] || python3 -m venv "$APP/venv"
# The package was called gpu-platform before it was renamed rigledger; both install the same files.
"$APP/venv/bin/pip" uninstall -y -q --disable-pip-version-check gpu-platform >/dev/null 2>&1 || true
# requirements.lock holds only what the panel runs on (the test tools are in requirements-dev.lock).
"$APP/venv/bin/pip" install -q --no-cache-dir --disable-pip-version-check \
  -r "$APP/backend/requirements.lock"
"$APP/venv/bin/pip" install -q --no-cache-dir --disable-pip-version-check --no-deps \
  --no-build-isolation "$APP/backend" 2>/dev/null \
  || "$APP/venv/bin/pip" install -q --no-cache-dir --disable-pip-version-check --no-deps "$APP/backend"
rm -rf "$APP/backend/build" "$APP/backend/"*.egg-info

echo "==> secrets"
timezone="${PANEL_TIMEZONE:-$(timedatectl show -p Timezone --value 2>/dev/null || true)}"
timezone="${timezone:-UTC}"
if [[ ! -f $ENV_FILE ]]; then
  ( umask 027
    cat > "$ENV_FILE" <<EOF
APP_ENV=production
SECRET_KEY=$(openssl rand -hex 48)
DATABASE_URL=postgresql+psycopg://$DB:$(openssl rand -hex 32)@127.0.0.1:5432/$DB
PUBLIC_BASE_URL=https://$host
ALLOWED_HOSTS=$host
DEFAULT_TIMEZONE=$timezone
ENABLE_API_DOCS=false
CLORE_API_KEY=
KRYPTEX_ADDRESSES=
EOF
  )
else
  sed -i "s|^PUBLIC_BASE_URL=.*|PUBLIC_BASE_URL=https://$host|; s|^ALLOWED_HOSTS=.*|ALLOWED_HOSTS=$host|" "$ENV_FILE"
fi
chown root:gpupanel "$ENV_FILE"
chmod 640 "$ENV_FILE"
# The sensor agent on this machine gets only the host name it posts under, never the panel's
# secrets (gpu-platform-agent.service). Its token goes to agent.env, from the panel's
# "Add machine" command run on this machine.
printf 'PANEL_URL=http://127.0.0.1:8080\nPANEL_HOST=%s\n' "$host" > /etc/gpu-platform/local-agent.env
chown root:gpupanel /etc/gpu-platform/local-agent.env
chmod 640 /etc/gpu-platform/local-agent.env

echo "==> database"
systemctl start postgresql
pg_password="$(sed -n "s|^DATABASE_URL=postgresql+psycopg://$DB:\([^@]*\)@.*|\1|p" "$ENV_FILE")"
[[ -n $pg_password ]] || { echo "DATABASE_URL in $ENV_FILE has an unexpected form" >&2; exit 1; }
as_pg() { (cd / && sudo -u postgres psql -v ON_ERROR_STOP=1 -Atq "$@"); }
echo "    PostgreSQL $(as_pg -c 'show server_version')"
if [[ -z $(as_pg -c "select 1 from pg_roles where rolname='$DB'") ]]; then
  # Through stdin, so the password never appears in a process listing.
  as_pg <<<"create role $DB login password '$pg_password';"
fi
if [[ -z $(as_pg -c "select 1 from pg_database where datname='$DB'") ]]; then
  as_pg -c "create database $DB owner $DB"
fi
unset pg_password

echo "==> migrations"
run_as_app() {
  sudo -u gpupanel bash -c "set -a; . '$ENV_FILE'; set +a; cd '$APP/backend'; exec \"\$@\"" _ "$@"
}
run_as_app "$APP/venv/bin/alembic" upgrade head

echo "==> services"
cp "$SRC/deploy/native/gpu-platform-api.service" /etc/systemd/system/
cp "$SRC/frontend/deploy/static-headers.conf" /etc/nginx/snippets/gpu-platform-headers.conf
cp "$SRC/deploy/native/gpu-platform.nginx.conf" /etc/nginx/sites-available/gpu-platform
ln -sf /etc/nginx/sites-available/gpu-platform /etc/nginx/sites-enabled/gpu-platform
nginx -t -q
systemctl daemon-reload
systemctl enable -q postgresql nginx gpu-platform-api
systemctl restart gpu-platform-api
systemctl reload-or-restart nginx

echo "==> backups"
id gpubackup >/dev/null 2>&1 || useradd --system --home-dir /var/lib/gpubackup --create-home \
  --shell /bin/sh gpubackup
install -d -m 755 "$APP/bin"
install -m 755 "$SRC/deploy/native/gpu-backup.sh" "$SRC/deploy/native/gpu-backup-serve.sh" "$APP/bin/"
install -d -m 750 -o root -g gpubackup /var/backups/gpu-platform
cp "$SRC"/deploy/native/gpu-platform-backup.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q --now gpu-platform-backup.timer

echo "==> sync and telemetry"
install -m 755 "$SRC/deploy/native/gpu-agent.py" "$SRC/deploy/native/gpu-miner-control.sh" "$APP/bin/"
# Your own lists (copied from the .example files); without one, the empty example is used.
own_list() { if [[ -f $SRC/deploy/native/$1 ]]; then echo "$SRC/deploy/native/$1";
             else echo "$SRC/deploy/native/$1.example"; fi; }
install -m 644 "$(own_list miners.list)" "$APP/bin/miners.list"
# machines.list is optional now (ASICs are added on the panel by their IP); one already installed
# is kept when this release has none of its own, so an update never drops a line not yet read.
if [[ -f $SRC/deploy/native/machines.list || ! -f $APP/bin/machines.list ]]; then
  install -m 644 "$(own_list machines.list)" "$APP/bin/machines.list"
fi
cp "$SRC"/deploy/native/gpu-platform-sync.{service,timer} \
   "$SRC"/deploy/native/gpu-platform-agent.{service,timer} \
   "$SRC"/deploy/native/gpu-platform-miner-control.{service,timer} \
   "$SRC"/deploy/native/gpu-platform-machines.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q --now gpu-platform-sync.timer
systemctl restart gpu-platform-sync.timer  # an update may have changed its schedule
# Legacy: keeps carrying out a mining choice for a miner container on this machine (installs set up
# with one before the panel dropped its mining switch). Nothing happens without docker and miners.list.
if command -v docker >/dev/null; then systemctl enable -q --now gpu-platform-miner-control.timer; fi
# The sync gives the agent its token once this machine is a device (the only one, or the Clore
# server); the panel's "Add machine" command run here also works (it only writes agent.env).
if command -v nvidia-smi >/dev/null || [[ -f /etc/gpu-platform/agent.env ]]; then
  systemctl enable -q --now gpu-platform-agent.timer
fi
# The rental server must be linked before a worker can be tied to its machine.
systemctl start gpu-platform-sync.service || echo "    the first sync reported a problem; see the panel"
echo "==> ASICs on the network"
systemctl enable -q --now gpu-platform-machines.timer
systemctl start gpu-platform-machines.service || true
# Not finding the line isn't worth stopping an install for: the machines page shows the real state.
journalctl -u gpu-platform-machines.service -n 6 -o cat --no-pager | grep '^{' | tail -1 | sed 's/^/    /' || true
echo "==> miners"
while IFS='|' read -r coin address worker device watts card; do
  [[ -z $coin || $coin == \#* ]] && continue
  run_as_app "$APP/venv/bin/python" -m app.cli add-miner --coin "$coin" --address "$address" \
    --worker "$worker" --device "$device" ${watts:+--watts "$watts"} ${card:+--card "$card"} </dev/null \
    || echo "    $worker wasn't linked; it can be linked on the integrations page"
done < "$(own_list miners.list)"
# Read the pool now rather than at the next timer.
systemctl start --no-block gpu-platform-sync.service
if systemctl is-enabled -q gpu-platform-agent.timer 2>/dev/null; then
  echo "==> sensors"
  systemctl restart gpu-platform-agent.timer
  systemctl start gpu-platform-agent.service || true
  journalctl -u gpu-platform-agent.service -n 1 -o cat --no-pager | sed 's/^/    /'
fi

echo "==> health"
for _ in $(seq 1 30); do
  if curl -fsS -H "Host: $host" http://127.0.0.1:8080/api/health/ready >/dev/null 2>&1; then
    echo "ready: the panel answers on 127.0.0.1:8080 for https://$host"
    exit 0
  fi
  sleep 1
done
echo "the API did not become ready; see: journalctl -u gpu-platform-api -n 50" >&2
exit 1

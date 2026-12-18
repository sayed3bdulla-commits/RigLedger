#!/usr/bin/env bash
# Creates .env for docker-compose.yml with freshly generated secrets. Prints no secret.
#   bash scripts/setup-env.sh panel.example.com
# PANEL_TIMEZONE=Area/City sets the accounting timezone (default: this machine's, else UTC).
set -euo pipefail
cd "$(dirname "$0")/.."

host="${1:-}"
if [[ ! "$host" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]]; then
  echo "usage: bash scripts/setup-env.sh <public host name, without https://>" >&2
  exit 2
fi
if [[ -e .env ]]; then
  echo ".env already exists; not overwriting it (its secrets protect the database)" >&2
  exit 1
fi

timezone="${PANEL_TIMEZONE:-$(timedatectl show -p Timezone --value 2>/dev/null || true)}"
timezone="${timezone:-UTC}"
umask 077
cat > .env <<EOF
SECRET_KEY=$(openssl rand -hex 48)
POSTGRES_USER=gpu
POSTGRES_PASSWORD=$(openssl rand -hex 32)
POSTGRES_DB=gpu
PUBLIC_BASE_URL=https://$host
ALLOWED_HOSTS=$host
DEFAULT_TIMEZONE=$timezone
CLORE_API_KEY=
KRYPTEX_ADDRESSES=
EOF
echo "created .env for https://$host (readable by this user only)"

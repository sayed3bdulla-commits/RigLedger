#!/usr/bin/env bash
# Replaces the panel database with a backup. Takes a safety backup of the current one first.
#   sudo bash scripts/restore-backup.sh /path/to/gpu-platform-YYYYMMDD-HHMMSS.dump
set -euo pipefail
file="${1:-}"
DB=gpu_platform
APP=/opt/gpu-platform
ENV_FILE=/etc/gpu-platform/env

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 2; }
[[ -f $file ]] || { echo "usage: sudo bash scripts/restore-backup.sh <dump file>" >&2; exit 2; }
pg_restore --list "$file" > /dev/null || { echo "not a readable backup: $file" >&2; exit 1; }
if [[ -f $file.sha256 && $(sha256sum "$file" | cut -d' ' -f1) != "$(cat "$file.sha256")" ]]; then
  echo "checksum mismatch: $file" >&2
  exit 1
fi

echo "This replaces ALL current panel data with: $(basename "$file")"
read -r -p 'Type RESTORE to continue: ' answer
[[ $answer == RESTORE ]] || { echo "cancelled; nothing changed"; exit 1; }

as_pg() { (cd / && runuser -u postgres -- "$@"); }

echo "==> safety backup of the current data"
"$APP/bin/gpu-backup.sh"

echo "==> restoring"
systemctl stop gpu-platform-api
trap 'echo "failed; the safety backup above holds the previous data. API left stopped." >&2' ERR
as_pg psql -v ON_ERROR_STOP=1 -q -d postgres \
  -c "select pg_terminate_backend(pid) from pg_stat_activity where datname='$DB'" > /dev/null
as_pg dropdb --if-exists "$DB"
as_pg createdb --owner="$DB" "$DB"
# Through stdin: the postgres user needn't be able to read the file.
as_pg pg_restore --no-owner --role="$DB" --exit-on-error --single-transaction --dbname="$DB" < "$file"

echo "==> migrations"
# An older backup may predate the installed code.
sudo -u gpupanel bash -c "set -a; . '$ENV_FILE'; set +a; cd '$APP/backend'; exec '$APP/venv/bin/alembic' upgrade head"

systemctl start gpu-platform-api
trap - ERR
host="$(sed -n 's/^ALLOWED_HOSTS=\([^,]*\).*/\1/p' "$ENV_FILE")"
for _ in $(seq 1 30); do
  if curl -fsS -H "Host: $host" http://127.0.0.1:8080/api/health/ready > /dev/null 2>&1; then
    echo "restored; the panel is ready"
    exit 0
  fi
  sleep 1
done
echo "restored, but the API isn't ready; see: journalctl -u gpu-platform-api -n 50" >&2
exit 1

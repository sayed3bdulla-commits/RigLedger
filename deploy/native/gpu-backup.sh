#!/usr/bin/env bash
# Dumps the panel database to /var/backups/gpu-platform and applies retention: the 14 newest
# dumps, plus the newest dump of each of the 12 most recent older months. Secrets aren't included.
set -euo pipefail
DIR=/var/backups/gpu-platform
DB=gpu_platform
KEEP_RECENT=14
KEEP_MONTHS=12

cd "$DIR"
name="gpu-platform-$(date +%Y%m%d-%H%M%S).dump"
tmp=".$name.tmp"
trap 'rm -f "$tmp"' EXIT
(umask 027; : > "$tmp")
chgrp gpubackup "$tmp"

(cd / && runuser -u postgres -- pg_dump --format=custom --dbname="$DB") > "$tmp"
# A dump that can't be listed can't be restored; never let it replace a good one.
pg_restore --list "$tmp" > /dev/null
[[ $(pg_restore --list "$tmp" | grep -c 'TABLE DATA') -gt 0 ]]

hash="$(sha256sum "$tmp" | cut -d' ' -f1)"
printf '%s\n' "$hash" > "$name.sha256"
chgrp gpubackup "$name.sha256"
chmod 640 "$name.sha256"
mv "$tmp" "$name"
echo "backup $name $(stat -c %s "$name") bytes sha256=$hash"

count=0
kept_months=()
while IFS= read -r file; do
  count=$((count + 1))
  [[ $count -le $KEEP_RECENT ]] && continue
  month="${file:13:6}"
  if [[ " ${kept_months[*]-} " != *" $month "* && ${#kept_months[@]} -lt $KEEP_MONTHS ]]; then
    kept_months+=("$month")
    continue
  fi
  rm -f -- "$file" "$file.sha256"
  echo "removed $file"
done < <(find . -maxdepth 1 -name 'gpu-platform-[0-9]*.dump' -printf '%f\n' | sort -r)

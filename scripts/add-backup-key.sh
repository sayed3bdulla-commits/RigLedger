#!/usr/bin/env bash
# Authorises one SSH public key to fetch backups, and nothing else.
#   sudo bash scripts/add-backup-key.sh "ssh-ed25519 AAAA... gpu-backup"
set -euo pipefail
key="${1:-}"
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 2; }
if [[ ! "$key" =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+(\ [A-Za-z0-9@._-]+)?$ ]]; then
  echo "usage: sudo bash scripts/add-backup-key.sh \"ssh-ed25519 AAAA...\"" >&2
  exit 2
fi
home=/var/lib/gpubackup
install -d -m 700 -o gpubackup -g gpubackup "$home/.ssh"
auth="$home/.ssh/authorized_keys"
touch "$auth"
line="restrict,command=\"/opt/gpu-platform/bin/gpu-backup-serve.sh\" $key"
grep -qxF "$line" "$auth" || printf '%s\n' "$line" >> "$auth"
chown gpubackup:gpubackup "$auth"
chmod 600 "$auth"
echo "key added: it can only list and download backups"

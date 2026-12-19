#!/usr/bin/env bash
# Creates the administrator on a native install; the password is asked for and not echoed.
#   sudo bash scripts/create-admin.sh <username>   (pick your own name, not "admin")
set -euo pipefail
username="${1:?usage: sudo bash scripts/create-admin.sh <username>}"
exec sudo -u gpupanel bash -c 'set -a; . /etc/gpu-platform/env; set +a; cd /opt/gpu-platform/backend
exec /opt/gpu-platform/venv/bin/python -m app.cli create-admin --username "$1" --display-name "Owner" "${@:2}"' \
  _ "$username" "${@:2}"

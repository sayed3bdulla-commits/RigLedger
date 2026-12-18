#!/usr/bin/env bash
# Ties a pool worker to its machine on a native install, making the machine and account if missing.
#   sudo bash scripts/add-miner.sh --coin <coin> --address <public address> --worker worker-1 --device "miner-1" --watts 130
set -euo pipefail
exec sudo -u gpupanel bash -c 'set -a; . /etc/gpu-platform/env; set +a; cd /opt/gpu-platform/backend
exec /opt/gpu-platform/venv/bin/python -m app.cli add-miner "$@"' _ "$@"

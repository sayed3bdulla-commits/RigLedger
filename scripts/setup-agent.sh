#!/usr/bin/env bash
# Turns on the telemetry agent. The token is asked for, so it stays out of shell history.
#   sudo bash scripts/setup-agent.sh
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 2; }
command -v nvidia-smi >/dev/null || { echo "nvidia-smi was not found" >&2; exit 1; }
read -r -s -p 'Agent token from the Monitoring page: ' token
echo
[[ $token =~ ^[A-Za-z0-9_-]{20,}$ ]] || { echo "that isn't a valid token" >&2; exit 2; }
host="$(sed -n 's/^ALLOWED_HOSTS=\([^,]*\).*/\1/p' /etc/gpu-platform/env)"
( umask 027
  cat > /etc/gpu-platform/agent.env <<EOF
PANEL_URL=http://127.0.0.1:8080
PANEL_HOST=$host
AGENT_TOKEN=$token
EOF
)
chown root:gpupanel /etc/gpu-platform/agent.env
chmod 640 /etc/gpu-platform/agent.env
systemctl enable -q --now gpu-platform-agent.timer
systemctl start gpu-platform-agent.service
journalctl -u gpu-platform-agent -n 1 --no-pager -o cat

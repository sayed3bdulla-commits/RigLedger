#!/usr/bin/env bash
# Read-only: will everything come back by itself after a reboot, and is it working now?
#   sudo bash scripts/check-boot.sh
set -u
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 2; }
problems=0
line() { printf '%-34s %-12s %s\n' "$1" "$2" "$3"; }

line "SERVICE" "AT BOOT" "NOW"
for unit in postgresql nginx gpu-platform-api gpu-platform-sync.timer gpu-platform-agent.timer \
            gpu-platform-backup.timer gpu-platform-miner-control.timer gpu-platform-machines.timer \
            tailscaled docker; do
  boot="$(systemctl is-enabled "$unit" 2>/dev/null || true)"
  now="$(systemctl is-active "$unit" 2>/dev/null || true)"
  line "$unit" "${boot:-missing}" "${now:-missing}"
  [[ $boot == enabled && $now == active ]] || problems=$((problems + 1))
done

echo; echo "Clore's own service:"
systemctl list-units --all --no-legend --plain '*clore*' 2>/dev/null | sed 's/^/    /'
pgrep -af 'clore-hosting|hosting.py' | grep -v pgrep | sed 's/^/    /'

echo; echo "Public link (Tailscale Funnel):"
tailscale funnel status 2>/dev/null | sed 's/^/    /' || { echo "    not available"; problems=$((problems + 1)); }

echo; echo "Panel:"
host="$(sed -n 's/^ALLOWED_HOSTS=//p' /etc/gpu-platform/env | cut -d, -f1)"
if curl -fsS -m 10 -H "Host: $host" http://127.0.0.1:8080/api/health/ready; then echo; else
  echo "    not answering"; problems=$((problems + 1)); fi

echo; echo "Last sensor reading:"
journalctl -u gpu-platform-agent.service -n 1 -o cat --no-pager | sed 's/^/    /'
echo "Last sync:"
systemctl show gpu-platform-sync.service -p Result -p ExecMainExitTimestamp --no-pager | sed 's/^/    /'
echo "Mining choice on the panel: $(cat /var/lib/gpu-platform/mining.wanted 2>/dev/null || echo 'not set yet')"

echo
if [[ $problems -eq 0 ]]; then echo "OK: everything is set to start at boot and running now."; else
  echo "PROBLEMS: $problems of the items above aren't set to start at boot or aren't running."; fi

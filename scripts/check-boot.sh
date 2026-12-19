#!/usr/bin/env bash
# Read-only: will everything come back by itself after a reboot, and is it working now?
#   sudo bash scripts/check-boot.sh
# For a native install (scripts/install-native.sh). Optional pieces (the sensor agent, the legacy
# miner control, a tunnel, Docker) are listed only when this machine has them.
set -u
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 2; }
problems=0
line() { printf '%-36s %-12s %s\n' "$1" "$2" "$3"; }
check() {
  local unit=$1 boot now
  boot="$(systemctl is-enabled "$unit" 2>/dev/null || true)"
  now="$(systemctl is-active "$unit" 2>/dev/null || true)"
  line "$unit" "${boot:-missing}" "${now:-missing}"
  [[ $boot == enabled && $now == active ]] || problems=$((problems + 1))
}
installed() { [[ -n $(systemctl list-unit-files --no-legend "$1" 2>/dev/null) ]]; }

line "SERVICE" "AT BOOT" "NOW"
for unit in postgresql nginx gpu-platform-api gpu-platform-sync.timer gpu-platform-backup.timer \
            gpu-platform-machines.timer; do
  check "$unit"
done
# Optional: only checked when this machine uses them.
if command -v nvidia-smi >/dev/null || [[ -f /etc/gpu-platform/agent.env ]]; then
  check gpu-platform-agent.timer
fi
if command -v docker >/dev/null; then
  check docker
  if installed gpu-platform-miner-control.timer; then check gpu-platform-miner-control.timer; fi
fi
for unit in tailscaled cloudflared caddy; do
  if installed "$unit.service"; then check "$unit"; fi
done

echo; echo "Panel on this machine:"
host="$(sed -n 's/^ALLOWED_HOSTS=//p' /etc/gpu-platform/env | cut -d, -f1)"
if curl -fsS -m 10 -H "Host: $host" http://127.0.0.1:8080/api/health/ready; then echo; else
  echo "    not answering"; problems=$((problems + 1)); fi

echo; echo "Public address:"
public="$(sed -n 's/^PUBLIC_BASE_URL=//p' /etc/gpu-platform/env | tr -d '"'"'")"
if [[ -z $public ]]; then
  echo "    PUBLIC_BASE_URL is not set"; problems=$((problems + 1))
elif curl --proto '=https' --tlsv1.2 -fsS -m 15 -o /dev/null "${public%/}/healthz"; then
  echo "    $public answers"
else
  # From inside its own network a machine can't always reach its public address (no hairpin);
  # check from a phone on mobile data before treating this as a problem.
  echo "    $public did not answer from this machine"; problems=$((problems + 1))
fi

if [[ -f /etc/gpu-platform/agent.env ]]; then
  echo; echo "Last sensor reading:"
  journalctl -u gpu-platform-agent.service -n 1 -o cat --no-pager | sed 's/^/    /'
fi
echo "Last sync:"
systemctl show gpu-platform-sync.service -p Result -p ExecMainExitTimestamp --no-pager | sed 's/^/    /'

echo
if [[ $problems -eq 0 ]]; then echo "OK: everything is set to start at boot and running now."; else
  echo "PROBLEMS: $problems of the items above aren't set to start at boot, aren't running or" \
       "don't answer."; fi

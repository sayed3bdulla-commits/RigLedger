#!/usr/bin/env bash
# Stops or resumes this machine's own idle mining, as chosen on the panel. Pausing the container keeps
# Clore's job in place, so resuming needs nothing else. It acts only on a container whose miner uses
# one of our wallet addresses: a renter's containers are never touched, whatever they run.
set -u
STATE="${MINING_STATE_FILE:-/var/lib/gpu-platform/mining.wanted}"
WALLETS="${MINERS_LIST:-/opt/gpu-platform/bin/miners.list}"

command -v docker >/dev/null || exit 0
[[ -f $STATE && -f $WALLETS ]] || exit 0
wanted="$(tr -d '[:space:]' < "$STATE")"
[[ $wanted == on || $wanted == off ]] || exit 0
pattern="$(awk -F'|' '!/^#/ && NF>1 {printf "%s%s", sep, $2; sep="|"}' "$WALLETS")"
[[ -n $pattern ]] || exit 0

for id in $(docker ps -q); do
  docker top "$id" -eo args 2>/dev/null | grep -E 'SRBMiner-MULTI' | grep -qE "$pattern" || continue
  paused="$(docker inspect -f '{{.State.Paused}}' "$id" 2>/dev/null)"
  if [[ $wanted == off && $paused == false ]]; then
    docker pause "$id" >/dev/null && echo "paused mining container ${id:0:12}"
  elif [[ $wanted == on && $paused == true ]]; then
    docker unpause "$id" >/dev/null && echo "resumed mining container ${id:0:12}"
  fi
done
exit 0

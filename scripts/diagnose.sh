#!/usr/bin/env bash
# Read-only summary of what the panel has received from Clore, safe to share: no keys, wallet
# addresses or renter details, only state, prices, hours and balances.
#   sudo bash scripts/diagnose.sh
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 2; }
q() { (cd / && sudo -u postgres psql -d gpu_platform -P pager=off "$@"); }

echo "== what Clore said in the latest reading"
q -c "select captured_at,
             s->>'name' as server, s->>'online' as online, s->>'visibility' as visibility,
             s->>'rental_state' as rental_state, s->>'rented_gpus' as rented_gpus,
             s->>'total_gpus' as total_gpus, s->'rented_price_by_currency' as rented_price,
             s->'pricing' as pricing
      from platform_snapshots p, jsonb_array_elements(p.payload->'servers') s
      where p.endpoint = 'my_servers'
        and p.captured_at = (select max(captured_at) from platform_snapshots where endpoint = 'my_servers')"

echo "== state per hour, last 24 hours"
q -c "select date_trunc('hour', captured_at) as hour, external_id, state, count(*)
      from device_status_snapshots where captured_at > now() - interval '24 hours'
      group by 1, 2, 3 order by 1 desc, 2 limit 48"

echo "== rentals"
q -c "select id, device_id, external_server_id, started_at, ended_at, last_seen_at, status, currency,
             round(price, 2) as price
      from rentals order by started_at desc limit 20"

echo "== wallet readings"
q -c "select captured_at, w->>'name' as wallet, w->>'balance' as balance
      from platform_snapshots p, jsonb_array_elements(p.payload->'wallets') w
      where p.endpoint = 'wallets' and (w->>'balance')::numeric > 0
      order by captured_at desc limit 24"

echo "== money counted as received"
q -c "select period_end, device_id, currency, round(net_amount, 4) as amount,
             round(usd_net_amount, 4) as usd, superseded_by_id is not null as excluded
      from revenue_records where nature = 'actual' order by period_end desc limit 20"

echo "== daily results"
q -c "select day, device_id, rental_hours, round(rental_revenue_actual, 4) as received,
             round(rental_revenue_estimate, 4) as expected, energy_kwh_measured as kwh,
             round(electricity_cost, 4) as electricity, round(net_profit_actual, 4) as net
      from daily_device_pnl where day > current_date - 7 order by day desc, device_id"

echo "== sensor agent"
systemctl is-active gpu-platform-agent.timer || true
journalctl -u gpu-platform-agent.service -n 4 -o short --no-pager || true
q -c "select device_id, count(*) as readings, max(measured_at) as latest
      from telemetry_readings group by 1 order by 1"

echo "== last syncs"
q -c "select started_at, job, status, left(error, 120) as error
      from sync_runs order by started_at desc limit 6"

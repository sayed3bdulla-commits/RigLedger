#!/usr/bin/env bash
# Read-only figures behind the dashboard, safe to share: no keys, tokens, wallet addresses or
# renter details. Machines, cards and their projects; the last 8 days per machine; what arrived
# today; the latest readings; and the panel's own dashboard answer for both sides.
#   sudo bash scripts/diagnose-stats.sh
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 2; }
q() { (cd / && sudo -u postgres psql -d gpu_platform -P pager=off "$@"); }

echo "== machines"
q -c "select d.id, d.name, d.device_type, d.archived_at is not null as archived,
             (select p.name from assets a join projects p on p.id = a.project_id
              where a.device_id = d.id and a.archived_at is null limit 1) as whole_in_project
      from devices d order by d.id"

echo "== cards (every row, also removed ones)"
q -c "select g.id, g.device_id, g.slot, m.model_name, m.vram_gb, left(g.uuid, 12) as uuid,
             g.installed_on, g.removed_on, g.last_seen_at, p.name as project, a.notes
      from device_gpus g left join gpu_models m on m.id = g.gpu_model_id
      left join assets a on a.device_gpu_id = g.id left join projects p on p.id = a.project_id
      order by g.device_id, g.id"

echo "== projects"
q -c "select p.id, p.name, p.kind, p.archived_at is not null as archived,
             (select count(*) from contributions c join assets a on a.id = c.asset_id
              where a.project_id = p.id) as contributions
      from projects p order by p.id"

echo "== last 8 days per machine (money in USD)"
q -c "select day, device_id,
             round(rental_revenue_actual, 2) as rental, round(mining_revenue_actual, 2) as mining,
             round(mining_revenue_unconfirmed, 2) as unconfirmed, round(fees, 2) as fees,
             round(energy_kwh_measured + energy_kwh_estimated, 2) as kwh,
             round(electricity_cost, 2) as electricity, round(net_profit_actual, 2) as net,
             rental_hours, mining_hours, mining_recognition
      from daily_device_pnl where day > current_date - 8 order by day desc, device_id"

echo "== money that arrived in the last 30 hours"
q -c "select period_end, device_id, stream, nature, currency, round(net_amount, 6) as amount,
             round(usd_net_amount, 4) as usd, superseded_by_id is not null as excluded
      from revenue_records where period_end > now() - interval '30 hours'
      order by period_end desc limit 40"

echo "== latest reading per machine and sensor"
q -c "select distinct on (device_id, gpu_index) device_id, gpu_index, measured_at, source,
             power_w, gpu_temp_c, utilization_percent
      from telemetry_readings order by device_id, gpu_index, measured_at desc"

echo "== latest state per machine"
q -c "select distinct on (device_id) device_id, captured_at, state, online, hashrate
      from device_status_snapshots order by device_id, captured_at desc"

echo "== tariffs"
q -c "select kind, effective_from, usd_per_kwh from electricity_tariffs order by kind, effective_from"

echo "== the dashboard's own answer"
cd /opt/gpu-platform/backend
set -a; . /etc/gpu-platform/env; set +a
sudo -E -u gpupanel /opt/gpu-platform/venv/bin/python - <<'PY'
from app.core.timeutil import utcnow
from app.db.session import get_sessionmaker
from app.services import home

db = get_sessionmaker()()
for kind in ("gpu", "asic"):
    v = home.view(db, kind, 7, utcnow())
    print(f"-- {kind}")
    print("today", v["today"]); print("yesterday", v["yesterday"]); print("month", v["month"])
    print("expected_day", v["expected_day"])
    print("series", [(s["key"], s["name"]) for s in v["series"]])
    for d in v["daily"][-3:]:
        print(d["day"], {k: str(x) for k, x in d["values"].items()})
    print("power", [(c["name"], c["watts"], c["kwh_today"], c["cost_today"], c["stopped_since"])
                    for c in v["power"]["cards"]], v["power"]["watts_now"])
PY

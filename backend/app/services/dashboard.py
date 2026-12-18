"""Dashboard data (GPU.md §9): summary cards and chart series from stored results.

Device states come from the latest status snapshot; a device with no snapshot is "unknown",
never assumed to be running. `last_successful_sync` is null until a sync has really run.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.core.timeutil import utcnow
from app.models import (
    Contribution,
    DailyDevicePnl,
    Device,
    RevenueRecord,
    SyncRun,
)
from app.models.common import OperatingState, RevenueNature, SyncStatus
from app.services import devices as device_service
from app.services import distribution, reports

STALE_AFTER = timedelta(hours=3)  # a snapshot older than this no longer describes "now"


def _period_totals(db: Session, start: date, end: date) -> dict[str, Decimal]:
    # The panel's measured figures: a real electricity bill's gap is in the partners' figures and
    # the reports, not here.
    rep = reports.daily_rows(db, start, end, bills=False)["totals"]
    return {
        "revenue": (rep["rental_revenue_actual"] + rep["mining_revenue_actual"]
                    + rep["mining_revenue_unconfirmed"]),
        "net_profit": rep["net_profit_actual"], "electricity": rep["electricity_cost"],
        "rental_hours": rep["rental_hours"], "mining_hours": rep["mining_hours"],
    }


def device_states(db: Session) -> dict[str, int]:
    """Counts by what each active device is doing, from its latest fresh observation."""
    counts = {"available": 0, "rented": 0, "mining": 0, "problem": 0, "unknown": 0}
    now = utcnow()
    for d in db.scalars(select(Device).where(Device.archived_at.is_(None))):
        snap = device_service.current_snapshot(db, d.id)
        if snap is None or now - snap.captured_at > STALE_AFTER:
            counts["unknown"] += 1
        elif snap.online is False or snap.state is OperatingState.STOPPED:
            counts["problem"] += 1
        elif snap.state is OperatingState.RENTED:
            counts["rented"] += 1
        elif snap.state is OperatingState.RUNNING:
            counts["mining"] += 1
        elif snap.state in (OperatingState.AVAILABLE, OperatingState.LISTED):
            counts["available"] += 1
        else:
            counts["unknown"] += 1
    return counts


def summary(db: Session) -> dict[str, Any]:
    today = reports.business_today(db)
    devices = db.scalars(select(Device).where(Device.archived_at.is_(None))).all()
    last_sync = db.scalar(select(func.max(SyncRun.finished_at)).where(
        SyncRun.status == SyncStatus.SUCCESS))
    balances = distribution.partner_balances(db, today)
    return {
        "as_of": today,
        "today": _period_totals(db, today, today),
        "month": _period_totals(db, today.replace(day=1), today),
        "devices": device_states(db),
        "invested_capital_usd": db.scalar(
            select(func.coalesce(func.sum(Contribution.amount_usd), 0))),
        "device_cost_usd": sum((device_service.total_cost(db, d) for d in devices), ZERO),
        "partners": [{k: b[k] for k in ("partner_id", "code", "name", "balance_usd")}
                     for b in balances],
        "last_successful_sync": last_sync,
        "has_estimates": db.scalar(select(func.count()).select_from(RevenueRecord).where(
            RevenueRecord.nature == RevenueNature.ESTIMATE)) > 0,
    }


def charts(db: Session, preset: str | None, start: date | None, end: date | None) -> dict[str, Any]:
    first, last = reports.resolve_period(db, preset, start, end)
    rep = reports.daily_rows(db, first, last, bills=False)
    names = dict(db.execute(select(Device.id, Device.name)).all())

    per_day: dict[date, dict[int, Decimal]] = defaultdict(dict)
    device_net: dict[int, Decimal] = defaultdict(lambda: ZERO)
    device_revenue: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for p in db.scalars(select(DailyDevicePnl).where(
            DailyDevicePnl.day >= first, DailyDevicePnl.day <= last)):
        # at the coins' worth now, as the reports (services/coin_value.py)
        per_day[p.day][p.device_id] = p.net_value
        device_net[p.device_id] += p.net_value
        device_revenue[p.device_id] += (p.rental_value + p.mining_value
                                        + p.mining_revenue_unconfirmed)

    days = [{
        "day": r["day"], "computed": r["computed"],
        "rental": r["rental_revenue_actual"],
        "mining": r["mining_revenue_actual"] + r["mining_revenue_unconfirmed"],
        "electricity": r["electricity_cost"], "net": r["net_profit_actual"],
        "estimate": r["revenue_estimate"],
        "devices": {str(k): v for k, v in per_day.get(r["day"], {}).items()},
    } for r in rep["rows"]]
    partners = {p["id"]: p for p in rep["partners"]}
    return {
        "from": first, "to": last, "days": days,
        "devices": [{"id": i, "name": names.get(i, str(i)), "net": device_net[i],
                     "revenue": device_revenue[i]} for i in sorted(device_net)],
        "partners": [{"id": i, "code": partners[i]["code"], "name": partners[i]["name"], "net": v}
                     for i, v in sorted(rep["totals"]["partners"].items()) if i in partners],
        "has_data": any(d["computed"] for d in days),
        "totals": {k: rep["totals"][k] for k in ("rental_revenue_actual", "mining_revenue_actual",
                                                 "electricity_cost", "net_profit_actual")},
    }

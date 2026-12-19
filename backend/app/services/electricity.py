"""The electricity page (panel redesign) for one side of the panel (gpu or asic).

Nothing here is reckoned afresh; every figure is one another page already shows:
- Now, the month's projection, each machine's draw and average day, the tariff and the local
  currency's rate come from the electricity summary (`api.project.electricity_summary`), passed in.
- kWh and cost per machine and day, the month's and today's figures and each machine's income add
  up the side's `daily_device_pnl` rows, the rows the dashboard and the reports page read. Income is
  rental + mining + unconfirmed mining, as `distribution._device_components` counts revenue.
- The bill rows are the partners page's electricity statement from the start ("all"): cost, paid
  and still owed per project, and its "paid" button records against the same project. Where a real
  bill (`electricity_bill`) covers a period the cost is that bill: the panel's figure plus the gap
  that landed on the partners. `bills` lists the entered bills.
- Local currency figures divide by its stored rate (USD per unit), to its decimals; with no rate
  there is none (services/local_currency.py).
- Machines keep the order and so the colours of the dashboard's ASIC series: ascending device id,
  over the machines with a row in the chart's range plus every machine not archived.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.models import DailyDevicePnl, Device
from app.services import accounting, distribution, electricity_bill, local_currency, reports

WINDOWS = (1, 7, 30, 90)
ALL = "all"  # the chart from the side's first day with a row
PCT_QUANTUM = Decimal("0.1")


def _kwh(p: DailyDevicePnl) -> Decimal:
    return p.energy_kwh_measured + p.energy_kwh_estimated


def _income(p: DailyDevicePnl) -> Decimal:
    return distribution._device_components(p)["revenue"]  # noqa: SLF001


def _local(db: Session, usd: Decimal | None, rate: Decimal | None) -> Decimal | None:
    return local_currency.to_local(db, usd, rate)


def _share(cost: Decimal, income: Decimal) -> Decimal | None:
    """Electricity as a percentage of income; None when there was no income to set it against."""
    return (cost * 100 / income).quantize(PCT_QUANTUM) if income > 0 else None


def _figures(rows: list[DailyDevicePnl]) -> dict[str, Decimal]:
    kwh = sum((_kwh(p) for p in rows), ZERO)
    cost = sum((p.electricity_cost for p in rows), ZERO)
    income = sum((_income(p) for p in rows), ZERO)
    return {"kwh": kwh, "kwh_estimated": sum((p.energy_kwh_estimated for p in rows), ZERO),
            "cost_usd": cost, "income_usd": income, "share_pct": _share(cost, income)}


def month_and_due(db: Session, kind: str) -> dict[str, Any]:
    """This month's figures and what is still owed for electricity: `overview`'s "month" and
    "bill_due_usd", without the rest of the page (the earnings page shows only these)."""
    from app.services import project  # project imports home, which this side need not

    today = accounting.business_today(db)
    rows = db.scalars(select(DailyDevicePnl).where(
        DailyDevicePnl.device_id.in_(distribution.kind_device_ids(db, kind) or [-1]),
        DailyDevicePnl.day >= today.replace(day=1), DailyDevicePnl.day <= today,
    ).order_by(DailyDevicePnl.day, DailyDevicePnl.device_id)).all()
    due = ZERO
    for p in project.book_projects(db, kind):  # an archived project's electricity is still due
        # The statement's own figure (project.partners_statement's "due_usd").
        fixed = project._whole(db, p, today)  # noqa: SLF001
        due += fixed["whole"]["electricity"] + fixed["gap"] - fixed["settled"]
    return {"month": _figures(list(rows)), "bill_due_usd": due}


def bill(db: Session, kind: str) -> list[dict[str, Any]]:
    """The partners page's electricity rows from the start: what it cost, what was paid, what is
    still owed, per project."""
    from app.services import project  # project imports home, which this side need not

    first, last = reports.resolve_period(db, "all", None, None)
    statement = project.partners_statement(db, kind, first, last)
    partners = {p["id"]: p["partners"] for p in statement["projects"]}
    return [
        {"project_id": e["project_id"], "project": e["project"], "kwh": e["kwh"],
         "cost_usd": e["cost_usd"], "panel_cost_usd": e["panel_cost_usd"],
         "gap_usd": e["gap_usd"], "paid_usd": e["paid_usd"], "due_usd": e["due_usd"],
         # who a real bill's gap can be split across, ticked by default
         "partners": [{"id": x["id"], "name": x["name"], "percent": x["percent"]}
                      for x in partners.get(e["project_id"], [])]}
        for e in statement["electricity"]
    ]


def overview(db: Session, kind: str, days: int | str, summary: dict[str, Any]
             ) -> dict[str, Any]:
    """`days`: one of WINDOWS, the last days up to today, or ALL, from the side's first day."""
    if days != ALL and days not in WINDOWS:
        raise ValueError("days must be 1, 7, 30, 90 or all")
    today = accounting.business_today(db)
    month_start = today.replace(day=1)
    device_ids = sorted(distribution.kind_device_ids(db, kind))
    if days == ALL:
        start = db.scalar(select(func.min(DailyDevicePnl.day)).where(
            DailyDevicePnl.device_id.in_(device_ids or [-1]), DailyDevicePnl.day <= today))
        count = (today - start).days + 1 if start else 1
    else:
        count = int(days)
    chart_days = [today - timedelta(days=i) for i in range(count - 1, -1, -1)]
    first = min(chart_days[0], month_start)

    devices = {d.id: d for d in db.scalars(select(Device).where(Device.id.in_(device_ids or [-1])))}
    rows = db.scalars(select(DailyDevicePnl).where(
        DailyDevicePnl.device_id.in_(device_ids or [-1]),
        DailyDevicePnl.day >= first, DailyDevicePnl.day <= today,
    ).order_by(DailyDevicePnl.day, DailyDevicePnl.device_id)).all()
    by_day: dict[date, dict[int, DailyDevicePnl]] = defaultdict(dict)
    by_device: dict[int, list[DailyDevicePnl]] = defaultdict(list)
    for p in rows:
        by_day[p.day][p.device_id] = p
        if p.day >= month_start:
            by_device[p.device_id].append(p)

    in_chart = {d for day in chart_days for d in by_day.get(day, {})}
    live = {d for d in device_ids if devices[d].archived_at is None}
    ordered = sorted(in_chart | live)
    key = {d: f"device:{d}" for d in ordered}
    rate = summary.get("local_usd")

    daily = []
    for day in chart_days:
        own = by_day.get(day, {})
        daily.append({
            "day": day,
            "kwh": {key[d]: _kwh(own[d]) if d in own else ZERO for d in ordered},
            "cost": {key[d]: own[d].electricity_cost if d in own else ZERO for d in ordered},
        })
    totals = {
        unit: {key[d]: sum((row[unit][key[d]] for row in daily), ZERO) for d in ordered}
        for unit in ("kwh", "cost")
    }

    from_summary = {m["id"]: m for m in summary.get("machines") or []}
    machines = []
    for d in sorted(live | set(by_device)):
        month = _figures(by_device.get(d, []))
        today_row = by_day.get(today, {}).get(d)
        s = from_summary.get(d, {})
        machines.append({
            "key": f"device:{d}", "id": d, "name": devices[d].name,
            "index": ordered.index(d) if d in ordered else len(ordered),
            "now_w": s.get("now_w"),
            "today_kwh": _kwh(today_row) if today_row else ZERO,
            "today_cost_usd": today_row.electricity_cost if today_row else ZERO,
            "month_kwh": month["kwh"], "month_kwh_estimated": month["kwh_estimated"],
            "month_cost_usd": month["cost_usd"], "month_income_usd": month["income_usd"],
            "share_pct": month["share_pct"],
            "avg_kwh_per_day": s.get("avg_kwh_per_day"),
            "measured_hours_today": s.get("measured_hours_today"),
            "first_reading_at": s.get("first_reading_at"),
        })

    month = _figures([p for p in rows if p.day >= month_start])
    today_rows = list(by_day.get(today, {}).values())
    projected = summary.get("projected_month_usd")
    bill_rows = bill(db, kind)
    return {
        "as_of_day": today,
        "window": days,  # which choice these days answer, so a label never names another
        "now_w": summary.get("now_w"),
        "today": {"kwh": sum((_kwh(p) for p in today_rows), ZERO),
                  "cost_usd": sum((p.electricity_cost for p in today_rows), ZERO)},
        "month": {**month, "cost_local": _local(db, month["cost_usd"], rate)},
        "projection": {"kwh": summary.get("projected_month_kwh"), "usd": projected,
                       "local": _local(db, projected, rate)},
        "local_usd": rate,
        "tariff_usd_per_kwh": summary.get("tariff_usd_per_kwh"),
        "series": [{"key": key[d], "name": devices[d].name, "index": i}
                   for i, d in enumerate(ordered)],
        "daily": daily,
        "period_totals": totals,
        "machines": machines,
        "bill": bill_rows,
        "bill_due_usd": sum((b["due_usd"] for b in bill_rows), ZERO),
        "bills": electricity_bill.listing(db, [b["project_id"] for b in bill_rows]),
    }

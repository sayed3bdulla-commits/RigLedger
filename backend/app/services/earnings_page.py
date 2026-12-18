"""The earnings and machines page (spec.md, page 2) for one side of the panel (gpu or asic).

Nothing is reckoned afresh; every figure is one another page already shows:
- The chart, the totals, the 30-day figures of each machine and the consistency grid are the
  dashboard's chart (`home.wide_view`) over the range, and never fewer than WINDOW days: per series
  and day `net` is the chart's value (the shared-pool expenses are its last series, "pool", as on
  the dashboard), `gross` its income before electricity (rental, Salad's actual money included,
  + mining + unconfirmed mining, at the coins' worth now, as the reports count revenue). A day's
  series add up to the side's figures of that day.
- "all" starts at the side's first day with a machine row (the electricity page's "all").
- kpis: income before electricity over the last 24 hours (`overview.last_24h`), 7 and 30 days, and
  from the start (`home.all_time`, the reports page's "all"); `net_per_day` is all_time's net per
  recorded day (after electricity). `per_hour` is the overview's pace (busy Salad machines at their
  rate now, an estimate).
- projections.current: the pace a day before electricity, and after a day of electricity at the
  current draw (`home._expected_net`'s figure), times 1, 7, 30 and 365. projections.recent: the
  average of the completed days (before today) of the last PROJECTION_DAYS that have rows.
- Machines: one row per series but "pool"; kWh and electricity over 30 days are the chart's split
  of each machine-day (for an ASIC, its rows: the electricity page's figures); uptime over the same
  30 days from the machine's own readings (`uptime.device_uptime`); state and $/hour now as on the
  overview.
- electricity: the electricity page's month (kWh, cost) and bill still due
  (`electricity.month_and_due`, the same figures as `electricity.overview`), and the tariff.
- devices (R4-H): a choice of machines (series keys, `?devices=a,b`); every figure above is then
  theirs alone, the month's kWh and cost the chart's split of their days; the bill due stays the
  side's (`side_wide`) and "pool" shows only with all of them. A key the page does not know is
  refused (UnknownDevice, 422 `unknown_device`); all of the keys is the same as none.
- consistency.days: the last 30 days, oldest first, {day, net, gross, state} with state profit,
  loss, empty (no rows) or today.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.core.timeutil import accounting_day_bounds
from app.models import Device
from app.services import earnings as mining_earnings
from app.services import electricity, home, overview, uptime
from app.services import settings as cfg_service

RANGES: tuple[int | str, ...] = (7, 30, 90, 365, "all")
ALL = "all"
WINDOW = 30  # the machines' figures and the consistency grid
PROJECTION_DAYS = overview.RECENT_DAYS  # a running machine with no rate is paced on these
YEAR = 365
Q = overview.Q
PCT = Decimal("0.1")


def parse_range(value: str) -> int | str:
    """"7", "30", "90", "365" or "all"; ValueError otherwise."""
    known = {str(r): r for r in RANGES}
    if value not in known:
        raise ValueError("range must be 7, 30, 90, 365 or all")
    return known[value]


def _sum(rows: list[dict[str, Any]], key: str) -> Decimal:
    return sum((r["values"].get(key, ZERO) for r in rows), ZERO)


def _pair(gross: Decimal, net: Decimal, times: int) -> dict[str, Decimal]:
    return {"gross": (gross * times).quantize(Q), "net": (net * times).quantize(Q)}


def _pairs(gross: Decimal, net: Decimal) -> dict[str, dict[str, Decimal]]:
    return {"d1": _pair(gross, net, 1), "d7": _pair(gross, net, 7),
            "d30": _pair(gross, net, 30), "year": _pair(gross, net, YEAR)}


def _coin(db: Session, device_id: int, today: date) -> str | None:
    """The coin a mining machine's pool account mines, as the pool accounts list shows it."""
    coins = [str((a.config or {}).get("coin") or "").upper()
             for a, _code in mining_earnings._links(db, device_id, today)]  # noqa: SLF001
    return next((c for c in coins if c), None)


class UnknownDevice(ValueError):
    """A key in `devices` that is no machine of the side."""


def parse_devices(value: str | None) -> list[str] | None:
    """"card:row1,device:7" -> the keys, in order, once each; absent or empty: None (all)."""
    if value is None:
        return None
    keys = list(dict.fromkeys(k.strip() for k in value.split(",") if k.strip()))
    return keys or None


def _state(day: date, today: date, net: Decimal | None) -> str:
    if day == today:
        return "today"
    if net is None:
        return "empty"
    return "loss" if net < 0 else "profit"


def earnings(db: Session, kind: str, span: int | str, now: datetime,
             devices: list[str] | None = None) -> dict[str, Any]:
    """`devices`: the series keys of the machines to show (`series[].key`), None for all. Every
    figure is then those machines' only; the shared-pool series is in only when all are chosen,
    and the bill still due is the side's (`electricity.side_wide`)."""
    if kind not in overview.KINDS:
        raise ValueError("kind must be gpu or asic")
    if span not in RANGES:
        raise ValueError("range must be 7, 30, 90, 365 or all")
    today = overview.today_of(db, now)
    if span == ALL:
        start = overview.side_first_day(db, kind, today)
        count = (today - start).days + 1 if start else 1
    else:
        count = int(span)
    # The month to date is always inside, for its electricity.
    view = home.wide_view(db, kind, max(count, WINDOW, today.day), now)
    detail = view["detail"]
    machine_keys = [s["key"] for s in view["series"] if s["key"] != home.POOL]
    ever_view = home.all_time(db, kind, now, item_days=devices is not None)
    chosen: set[str] | None = None
    if devices is not None:
        known = set(machine_keys) | {i["key"] for i in ever_view["items"]}
        for key in devices:
            if key != home.POOL and key not in known:
                raise UnknownDevice(key)
        picked = {k for k in devices if k != home.POOL}
        if not set(machine_keys) <= picked:
            chosen = picked
    whole = chosen is None

    def wanted(key: str) -> bool:
        return whole or key in chosen  # type: ignore[operator]

    keys = [s["key"] for s in view["series"] if wanted(s["key"])]
    gross_days, net_days = detail["gross"], view["daily"]
    days = detail["days"]
    present = detail["keys_by_day"]
    shown = slice(len(days) - count, None)
    last = {n: slice(len(days) - n, None) for n in (1, 2, 7, WINDOW)}

    def day_sum(rows: list[dict[str, Any]], i: int) -> Decimal:
        return sum((rows[i]["values"].get(k, ZERO) for k in keys), ZERO)

    # Per day of the view: income before electricity, net after it (the pool's part when all are
    # chosen) and whether a chosen machine had a row; the side's own figures when all are chosen.
    gross_of = [d["revenue"] if whole else day_sum(gross_days, i) for i, d in enumerate(days)]
    net_of = [d["net"] if whole else day_sum(net_days, i) for i, d in enumerate(days)]
    rows_of = [d["rows"] if whole else bool(present[i] & chosen)  # type: ignore[operator]
               for i, d in enumerate(days)]
    index = range(len(days))

    pace = overview.machines_now(db, view, now)
    part = overview.last_24h_part(db, now)
    mine = [m for m in pace.machines if wanted(m.key)]

    def d1(key: str) -> Decimal:
        today_row, yesterday_row = gross_days[-1]["values"], gross_days[-2]["values"]
        return overview.last_24h(today_row.get(key, ZERO), yesterday_row.get(key, ZERO), part)

    ever = ever_view["totals"]
    if whole:
        per_day, lifetime, net_per_day = pace.per_day, ever["rental"] + ever["mining"], \
            ever["net_per_day"]
    else:
        figures = [m.per_day for m in mine if m.per_day is not None]
        per_day = sum(figures, ZERO) if figures else None
        items = [i for i in ever_view["items"] if i["key"] in chosen]  # type: ignore[operator]
        lifetime = sum((i["rental"] + i["mining"] for i in items), ZERO)
        recorded_days = set().union(*(ever_view["item_days"].get(i["key"], set())
                                      for i in items))
        net_per_day = ((sum((i["net"] for i in items), ZERO) / len(recorded_days))
                       .quantize(home.PER_DAY_QUANTUM) if recorded_days else None)
    # A day of electricity for the machines that have a pace only: never a running machine's
    # electricity without its income (`overview.pace_electricity`).
    electricity_day = overview.pace_electricity(db, kind, view, mine)
    unpriced = [k for k in pace.unpriced if wanted(k)]
    per_hour = pace.per_hour if whole else (
        (per_day / 24).quantize(Q) if per_day is not None else None)
    pace_gross = per_day if per_day is not None else ZERO
    recent = [i for i in index[-PROJECTION_DAYS - 1:-1] if rows_of[i]]
    recent_gross = (sum((gross_of[i] for i in recent), ZERO) / len(recent)).quantize(Q) \
        if recent else ZERO
    recent_net = (sum((net_of[i] for i in recent), ZERO) / len(recent)).quantize(Q) \
        if recent else ZERO

    grid = [{"day": days[i]["day"], "net": net_of[i] if rows_of[i] else None,
             "gross": gross_of[i] if rows_of[i] else None} for i in index[last[WINDOW]]]
    for g in grid:
        g["state"] = _state(g["day"], today, g["net"])
    recorded = [g for g in grid if g["net"] is not None]
    best = max(reversed(recorded), key=lambda g: g["net"], default=None)

    config = cfg_service.accounting_config(db, now)
    window_start = accounting_day_bounds(days[last[WINDOW]][0]["day"], config.timezone,
                                         config.day_start_hour)[0]
    uptimes: dict[int, Decimal | None] = {}
    machines = []
    for m in mine:
        if m.live and m.device_id not in uptimes:
            device = db.get(Device, m.device_id)
            pct = uptime.device_uptime(db, device, window_start, now, now)["percent"]
            uptimes[m.device_id] = Decimal(str(pct)).quantize(PCT) if pct is not None else None
        machines.append({
            "key": m.key, "device_id": m.device_id, "name": m.name, "source": m.source,
            "coin": _coin(db, m.device_id, today) if m.source == "mining" else None,
            "state": m.state, "per_hour": m.per_hour, "estimate": m.estimate,
            "d1": d1(m.key),
            "d7": _sum(gross_days[last[7]], m.key),
            "d30": _sum(gross_days[last[WINDOW]], m.key),
            "kwh_30": _sum(detail["kwh"][last[WINDOW]], m.key),
            "electricity_30": _sum(detail["electricity"][last[WINDOW]], m.key),
            "net_30": _sum(net_days[last[WINDOW]], m.key),
            "uptime_pct": uptimes[m.device_id] if m.live else None,
        })

    tariff = cfg_service.tariff_on(db, today, kind)
    power = electricity.month_and_due(db, kind)
    if whole:
        month_kwh, month_cost = power["month"]["kwh"], power["month"]["cost_usd"]
    else:
        month = [i for i in index if days[i]["day"] >= today.replace(day=1)]
        month_kwh = sum((day_sum(detail["kwh"], i) for i in month), ZERO)
        month_cost = sum((day_sum(detail["electricity"], i) for i in month), ZERO)
    sources = {m.key: m.source for m in pace.machines}

    return {
        "kind": kind, "as_of": now, "range": span,
        "from": days[shown][0]["day"], "to": today,
        # The machines chosen (series keys), null for all.
        "devices": None if whole else [k for k in keys],
        "kpis": {
            "per_hour": per_hour,
            # The pace holds an estimate (a Salad rate, a hashrate, a recent days' average).
            "estimate": pace.estimate if whole else any(m.estimate for m in mine if m.live),
            "d1": overview.last_24h(gross_of[-1], gross_of[-2], part),
            "d7": sum((gross_of[i] for i in index[last[7]]), ZERO),
            "d30": sum((gross_of[i] for i in index[last[WINDOW]]), ZERO),
            "lifetime": lifetime,
            "net_per_day": net_per_day,
        },
        "series": [{**s, "source": sources.get(s["key"], "none")} for s in view["series"]
                   if wanted(s["key"])],
        "daily": [{"day": g["day"], "gross": {k: g["values"].get(k, ZERO) for k in keys},
                   "net": {k: n["values"].get(k, ZERO) for k in keys}}
                  for g, n in zip(gross_days[shown], net_days[shown], strict=True)],
        "totals": {"gross": {k: _sum(gross_days[shown], k) for k in keys},
                   "net": {k: _sum(net_days[shown], k) for k in keys}},
        "projections": {
            # `unpriced`: running machines with no pace, out of its income and electricity.
            "current": {**_pairs(pace_gross, pace_gross - electricity_day),
                        "unpriced": unpriced},
            "recent": {"days": len(recent), **_pairs(recent_gross, recent_net)},
        },
        "consistency": {
            "days": grid,
            "best": {"day": best["day"], "net": best["net"]} if best else None,
            "average": ((sum((g["net"] for g in recorded), ZERO) / len(recorded)).quantize(Q)
                        if recorded else None),
            "earning_days": sum(1 for g in recorded if g["net"] > 0),
            "recorded_days": len(recorded),
        },
        "machines": machines,
        "electricity": {
            "month_kwh": month_kwh, "month_cost": month_cost,
            "bill_due": power["bill_due_usd"],
            "tariff_usd_per_kwh": tariff.usd_per_kwh if tariff else None,
            # The bill still due and the tariff are the side's, whatever machines are chosen.
            "side_wide": True,
        },
    }

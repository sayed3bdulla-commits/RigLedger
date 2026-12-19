"""One partner over one period: the figures behind the partner details window and the monthly
invoice (owner's request of 2026-11-28).

Money comes from `project.partners_statement` for the same days, so revenue, fees, electricity,
expenses, net and the capital recovery are the partners page's own figures, to the cent. What this
module adds is worked out along the path `distribution.distribute_day` takes, from the same
`daily_device_pnl` rows:

- **KWH on the partner:** each device-day's kWh goes to its assets by `weights_by_row`; each asset's
  part is split equally over the partners who own it that day (the electricity rule since
  2026-11-27). A day whose electricity was already netted by the platform has no kWh, as there.
- **Rental against mining income:** the device-day's rental income goes to the assets the same way
  and to the partner by their ownership that day. Mining is the rest of their revenue, so the two
  add up to the statement's revenue exactly.
- **Days rented, mining and stopped:** from each device-day's recorded work (`inputs.work_hours`:
  rentals and the platform's word on rented, running or busy). They only grow while the card is seen
  renting or mining: a card that stops (offline, idle, no rental) adds nothing until it is seen
  working again. A card in a machine shared with other projects counts for its part of the machine.
  Each is its share of the observed time x the days gone in the period (today only as far as it has
  gone), so rented + mining + stopped = the period's days, however many cards the partner owns a
  part of. Days worked = rented + mining; active days = days with any work.
- **Tariff:** what the partner pays per kWh in each project on the period's last day (their own
  price, their price for all projects, or the panel's tariff), in the local currency at the rate
  stored at the period's end (services/local_currency.py), and the rate they effectively paid
  (their electricity ÷ their kWh). Every local figure of the period uses that one rate.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.money import ZERO, cents
from app.core.timeutil import accounting_day_bounds, utcnow
from app.models import DailyDevicePnl, Expense, Partner
from app.models.common import ExpenseAllocation
from app.services import (
    accounting,
    distribution,
    local_currency,
    ownership,
    partner_price,
    project,
)
from app.services import settings as cfg_service

DAY_HOURS = Decimal(24)
KWH_Q = Decimal("0.001")
HOUR_Q = Decimal("0.01")
PCT_Q = Decimal("0.1")
RATE_Q = Decimal("0.000001")
SIDE_WIDE = (ExpenseAllocation.EQUAL_PER_DEVICE, ExpenseAllocation.BY_DEVICE_COST,
             ExpenseAllocation.CUSTOM)


def _pct(part: Decimal, whole: Decimal) -> Decimal | None:
    return (part * 100 / whole).quantize(PCT_Q) if whole > 0 else None


def _local(db: Session, usd: Decimal | None, rate: Decimal | None, q: Decimal | None = None
           ) -> Decimal | None:
    """In the local currency at `rate`, to its decimals (or `q`, for a price per kWh)."""
    return local_currency.to_local(db, usd, rate, q)


def _tariff_local(db: Session, tariff: cfg_service.TariffDay | None, rate: Decimal | None
                  ) -> Decimal | None:
    """The tariff per kWh in the local currency: as entered when it was entered in it."""
    if tariff is None:
        return None
    if tariff.currency == local_currency.LOCAL:
        return tariff.amount
    return _local(db, tariff.usd_per_kwh, rate, RATE_Q)


def _work_hours(row: DailyDevicePnl) -> tuple[Decimal, Decimal]:
    """(rented, mining) hours of a device-day, together at most 24: the day's recorded work
    (`inputs.work_hours`, which also has rentals the platform only reported and busy hours valued
    by hashrate), else, for a day computed before it was recorded, its rental and mining hours."""
    work = (row.inputs or {}).get("work_hours")
    if isinstance(work, dict):
        rented, mined = Decimal(str(work.get("rental", 0))), Decimal(str(work.get("mining", 0)))
    else:
        rented, mined = row.rental_hours, row.mining_hours
    rented = min(max(rented, ZERO), DAY_HOURS)
    return rented, min(max(mined, ZERO), DAY_HOURS - rented)


def elapsed_days(first: date, end: date, today: date, today_hours: Decimal) -> Decimal:
    """The days of [first, end] gone so far: today counts only as far as it has gone."""
    if end < first:
        return ZERO
    days = Decimal((end - first).days + 1)
    return days - (DAY_HOURS - today_hours) / DAY_HOURS if first <= today <= end else days


def _days(rental: Decimal, mining: Decimal, span: Decimal, elapsed: Decimal) -> dict[str, Any]:
    """Rented, mining and stopped as days (their share of the observed time x the days gone) and
    as percentages; the three add up to the days gone."""
    elapsed_q = elapsed.quantize(HOUR_Q)
    if span <= 0:
        return {"rental_days": ZERO, "mining_days": ZERO, "worked_days": ZERO,
                "idle_days": elapsed_q, "elapsed_days": elapsed_q,
                "rental_pct": None, "mining_pct": None, "idle_pct": None}
    idle = max(span - rental - mining, ZERO)
    rental_d = (rental / span * elapsed).quantize(HOUR_Q)
    mining_d = (mining / span * elapsed).quantize(HOUR_Q)
    return {
        "rental_days": rental_d, "mining_days": mining_d, "worked_days": rental_d + mining_d,
        "idle_days": max(elapsed_q - rental_d - mining_d, ZERO), "elapsed_days": elapsed_q,
        "rental_pct": _pct(rental, span), "mining_pct": _pct(mining, span),
        "idle_pct": _pct(idle, span),
    }


class _Owners:
    """Ownership of an asset on a day, read once per (asset, day)."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.cache: dict[tuple[int, date], dict[int, Decimal]] = {}

    def __call__(self, asset_id: int, day: date) -> dict[int, Decimal]:
        key = (asset_id, day)
        if key not in self.cache:
            self.cache[key] = {s.partner_id: s.percent
                               for s in ownership.ownership_on(self.db, asset_id, day)}
        return self.cache[key]


def _project_work(db: Session, partner_id: int, project_id: int, first: date, end: date,
                  owners: _Owners, today: date, today_hours: Decimal) -> dict[str, Any]:
    """The project's machines over [first, end] and the partner's part of them. Today counts only
    the hours gone so far (`today_hours`), so the time still to come isn't counted as stopped."""
    assets = distribution.project_asset_ids(db, project_id)
    devices = distribution.project_device_ids(db, project_id)
    rows = db.scalars(select(DailyDevicePnl).where(
        DailyDevicePnl.device_id.in_(devices or [-1]),
        DailyDevicePnl.day >= first, DailyDevicePnl.day <= end,
    ).order_by(DailyDevicePnl.day, DailyDevicePnl.device_id)).all()
    by_row = distribution.weights_by_row(db, rows) if rows else {}
    hours = dict.fromkeys(("rental", "mining", "span"), ZERO)
    active: set[date] = set()
    kwh_mine = kwh_all = rental_usd = ZERO
    for row in rows:
        weights = by_row[row.id]
        total = sum(weights.values(), ZERO)
        if total <= 0:
            continue
        mine = {int(t.split(":")[1]): w for t, w in weights.items()
                if t != "device" and int(t.split(":")[1]) in assets}
        frac = sum(mine.values(), ZERO) / total
        if frac <= 0:
            continue
        rented, mined = _work_hours(row)
        hours["rental"] += rented * frac
        hours["mining"] += mined * frac
        span = today_hours if row.day == today else DAY_HOURS
        hours["span"] += max(span, rented + mined) * frac
        if rented + mined > 0:
            active.add(row.day)
        kwh = ZERO if row.electricity_already_netted else (
            row.energy_kwh_measured + row.energy_kwh_estimated)
        for asset_id, w in mine.items():
            part = w / total
            kwh_all += kwh * part
            shares = owners(asset_id, row.day)
            if partner_id not in shares:
                continue
            equal = [p for p, pct in shares.items() if pct > 0] or list(shares)
            if partner_id in equal:
                kwh_mine += kwh * part / len(equal)
            weight_sum = sum(shares.values(), ZERO)
            if weight_sum > 0:
                rental_usd += row.rental_value * part * shares[partner_id] / weight_sum
    return {
        "kwh": kwh_mine.quantize(KWH_Q),
        "project_kwh": kwh_all.quantize(KWH_Q),
        "rental_usd": rental_usd,
        **_days(hours["rental"], hours["mining"], hours["span"],
                elapsed_days(first, end, today, today_hours)),
        "active_days": len(active),
        "active": active,
        "hours": hours,
        "devices": sorted(devices),
        "assets": assets,
    }


def _price_view(db: Session, partner_id: int, project_id: int, day: date, kind: str,
                rate: Decimal | None) -> dict[str, Any]:
    """What they pay per kWh in this project on `day`, where it comes from, in the local currency
    and USD."""
    row, source = partner_price.applies_on(db, partner_id, day, project_id)
    if row is not None and row.amount is not None:
        usd = partner_price.in_usd(db, partner_id, day, row.amount, row.currency)
        local = (row.amount if row.currency == local_currency.LOCAL
                 else _local(db, row.amount, rate, RATE_Q))
    else:
        tariff = cfg_service.tariff_on(db, day, kind)
        usd = tariff.usd_per_kwh if tariff else None
        local = _tariff_local(db, tariff, rate)
    return {"source": source, "usd_per_kwh": usd, "local_per_kwh": local}


def _expenses(db: Session, kind: str, first: date, end: date, devices: set[int],
              assets: set[int]) -> list[dict[str, Any]]:
    """The period's expenses that reach the partner's projects: on one of their machines, on one
    of their pools, or split over this side's machines."""
    out = []
    for x in db.scalars(select(Expense).where(
            Expense.incurred_on >= first, Expense.incurred_on <= end,
            Expense.voided_at.is_(None)).order_by(Expense.incurred_on, Expense.id)):
        side = (x.allocation_detail or {}).get("kind", "gpu")
        if not ((x.device_id is not None and x.device_id in devices)
                or (x.asset_id is not None and x.asset_id in assets)
                or (x.allocation in SIDE_WIDE and side == kind)):
            continue
        out.append({"id": x.id, "day": x.incurred_on, "category": x.category.value,
                    "description": x.description, "amount_usd": x.amount_usd})
    return out


def rate_at_end(db: Session, end: date) -> Decimal | None:
    """USD for one local unit as stored at the end of business day `end` (now, for today): a
    period's local figures are at the rate in force when it closed, so they don't move when the
    rate does later. A day before any stored rate takes the earliest; None: no rate at all."""
    config = cfg_service.accounting_config(db, utcnow())
    close = accounting_day_bounds(end, config.timezone, config.day_start_hour)[1]
    rate = local_currency.usd_per_unit(db, min(close, utcnow()))
    return rate if rate is not None else local_currency.earliest_rate(db)


def partner_period(db: Session, kind: str, partner_id: int, first: date, last: date,
                   rate: Decimal | None = None) -> dict[str, Any]:
    """Everything one partner's details window and invoice show for [first, last]. Local figures
    are at `rate` (a paid invoice keeps the one it was made at), else at the rate in force at the
    period's end (`rate_at_end`). LookupError when there is no such partner."""
    partner = db.get(Partner, partner_id)
    if partner is None:
        raise LookupError("partner_not_found")
    today = accounting.business_today(db)
    end = min(last, today)
    statement = project.partners_statement(db, kind, first, last)
    row = next((r for r in statement["partners"] if r["id"] == partner_id), None)
    rate = rate if rate is not None else rate_at_end(db, end)
    tariff = cfg_service.tariff_on(db, end, kind)
    owners = _Owners(db)
    config = cfg_service.accounting_config(db, utcnow())
    start_today = accounting_day_bounds(today, config.timezone, config.day_start_hour)[0]
    today_hours = min(max(Decimal((utcnow() - start_today).total_seconds()) / 3600, ZERO),
                      DAY_HOURS)
    capitals = {p["id"]: p["capital_usd"] for p in statement["projects"]}  # archived: 0

    projects, devices, assets = [], set(), set()
    sums = dict.fromkeys(("kwh", "rental_usd"), ZERO)
    hours = dict.fromkeys(("rental", "mining", "span"), ZERO)
    active: set[date] = set()
    for share in row["projects"] if row else []:
        work = _project_work(db, partner_id, share["id"], first, end, owners, today,
                             today_hours)
        devices |= set(work.pop("devices"))
        assets |= work.pop("assets")
        active |= work.pop("active")
        for key, value in work.pop("hours").items():
            hours[key] += value
        revenue = share["revenue"]
        rental = cents(min(max(work.pop("rental_usd"), ZERO), max(revenue, ZERO)))
        sums["kwh"] += work["kwh"]
        sums["rental_usd"] += rental
        electricity = share["electricity"]
        effective = (electricity / work["kwh"]).quantize(RATE_Q) if work["kwh"] > 0 else None
        projects.append({
            "id": share["id"], "name": share["name"], "percent": share["percent"],
            "deleted": share.get("deleted_at") is not None,  # «(محذوف)» on the invoice
            "contributed": share["contributed"], "capital_usd": capitals.get(share["id"], ZERO),
            "revenue": revenue, "rental_usd": rental, "mining_usd": revenue - rental,
            "fees": share.get("fees", ZERO), "electricity": electricity,
            "electricity_local": _local(db, electricity, rate),
            "expenses": share.get("expenses", ZERO), "net": share["net"],
            "electricity_bill": share.get("electricity_bill", ZERO),
            "owed": share["owed"], "paid_total": share["paid_total"],
            "recovery": share["recovery"],
            **work,
            "price": _price_view(db, partner_id, share["id"], end, kind, rate),
            "effective_usd_per_kwh": effective,
            "effective_local_per_kwh": _local(db, effective, rate, RATE_Q),
        })

    totals = {k: row[k] if row else ZERO for k in (
        "revenue", "fees", "electricity", "expenses", "net", "paid", "owed", "contributed",
        "price_diff", "electricity_bill", "estimated")}
    kwh = sums["kwh"].quantize(KWH_Q)
    days = (end - first).days + 1 if end >= first else 0
    effective = (totals["electricity"] / kwh).quantize(RATE_Q) if kwh > 0 else None
    rental_total = min(sums["rental_usd"], max(totals["revenue"], ZERO))
    return {
        "partner": {"id": partner.id, "name": partner.name, "code": partner.code},
        "kind": kind, "from": first, "to": last, "as_of": end, "today": today,
        "running": last >= today, "days": days,
        "totals": {
            **totals,
            "rental_usd": rental_total, "mining_usd": totals["revenue"] - rental_total,
            "electricity_local": _local(db, totals["electricity"], rate),
            "expenses_total": totals["fees"] + totals["electricity"] + totals["expenses"],
        },
        "electricity": {
            "kwh": kwh,
            "project_kwh": sum((p["project_kwh"] for p in projects), ZERO),
            "cost_usd": totals["electricity"],
            "cost_local": _local(db, totals["electricity"], rate),
            "tariff_usd_per_kwh": tariff.usd_per_kwh if tariff else None,
            "tariff_local_per_kwh": _tariff_local(db, tariff, rate),
            "effective_usd_per_kwh": effective,
            "effective_local_per_kwh": _local(db, effective, rate, RATE_Q),
            "local_usd": rate,
        },
        # All their projects together: each weighs by its share of machines and time observed.
        "work": {
            **_days(hours["rental"], hours["mining"], hours["span"],
                    elapsed_days(first, end, today, today_hours)),
            "active_days": len(active),  # days on which any of their projects worked
        },
        "recovery": row["recovery"] if row else project._recovery(  # noqa: SLF001
            ZERO, ZERO, ZERO, 0),
        "projects": projects,
        "expenses": _expenses(db, kind, first, end, devices, assets),
    }

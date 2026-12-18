"""Mining vs rental comparison per device (GPU.md §7).

Everything is normalised to USD per *hour in that mode*, after platform fees and that
mode's electricity, so the two figures are comparable. Fixed costs (maintenance, cooling)
are not per-mode and are subtracted per day in the scenarios instead.

Each per-hour figure says where it came from:
  actual     - actual revenue over hours really spent in that mode in the period
  estimate   - estimate records (never realised money) over those hours
  configured - the device's configured price / estimated rate
  contract   - the latest contract's price on the platform
  listing    - the price this machine is offered at on the platform
  none       - nothing to compare

Scenarios are projections from assumptions the user can edit; they are never profit.
Occupancy is never assumed to be 100%: a rental-only day earns only for rented hours.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO, divide, to_decimal
from app.core.timeutil import utcnow
from app.core.units import PricePeriod, price_per_hour
from app.models import DailyDevicePnl, Device, DeviceStatusSnapshot, Rental, TelemetryReading
from app.models.common import DeviceType, PricePeriodDb, RevenueSource
from app.services import accounting, coin_value
from app.services import settings as cfg

HUNDRED = Decimal(100)
HOURS_PER_DAY = Decimal(24)
DAYS_PER_MONTH = Decimal(30)
MIN_ACTUAL_HOURS = Decimal(24)


class ComparisonError(ValueError):
    pass


@dataclass(frozen=True)
class Assumptions:
    occupancy_percent: Decimal  # share of available hours actually rented
    uptime_percent: Decimal  # share of the day the machine is available at all
    rental_price_factor: Decimal  # multiplier on the rental rate per hour
    mining_factor: Decimal  # multiplier on the mining rate per hour
    fixed_costs_usd_per_day: Decimal  # maintenance, cooling... not tied to a mode

    def validated(self) -> Assumptions:
        for name in ("occupancy_percent", "uptime_percent"):
            if not 0 <= getattr(self, name) <= 100:
                raise ComparisonError(f"{name} must be between 0 and 100")
        for name in ("rental_price_factor", "mining_factor", "fixed_costs_usd_per_day"):
            if getattr(self, name) < 0:
                raise ComparisonError(f"{name} cannot be negative")
        return self


def default_scenarios(actual_occupancy: Decimal | None, fixed_costs: Decimal
                      ) -> dict[str, Assumptions]:
    """Starting points only, shown next to the results and editable."""
    medium_occupancy = actual_occupancy if actual_occupancy is not None else Decimal(50)
    return {
        "conservative": Assumptions(min(medium_occupancy, Decimal(30)), Decimal(90),
                                    Decimal("0.9"), Decimal("0.85"), fixed_costs),
        "medium": Assumptions(medium_occupancy, Decimal(95), Decimal(1), Decimal(1), fixed_costs),
        "optimistic": Assumptions(max(medium_occupancy, Decimal(80)), Decimal(98),
                                  Decimal("1.05"), Decimal("1.1"), fixed_costs),
    }


def _observed_hours(db: Session, device: Device, start: date, end: date) -> Decimal:
    """Hours the machine's state is known for, including time it sat listed with no renter."""
    first = accounting.make_day_context(db, start)
    last = accounting.make_day_context(db, end)
    horizon = min(last.end, utcnow())
    snaps = list(db.scalars(select(DeviceStatusSnapshot).where(
        DeviceStatusSnapshot.device_id == device.id,
        DeviceStatusSnapshot.captured_at >= first.start,
        DeviceStatusSnapshot.captured_at < last.end,
    ).order_by(DeviceStatusSnapshot.captured_at)))
    spans = accounting._snapshot_intervals(snaps, first.start, horizon)  # noqa: SLF001
    return accounting._hours([iv for ivs in spans.values() for iv in ivs])  # noqa: SLF001


def _measured_watts(db: Session, device: Device, start: date, end: date) -> Decimal | None:
    """What the machine really draws on average: the cards' sensors plus the rest of the machine."""
    first = accounting.make_day_context(db, start)
    last = accounting.make_day_context(db, end)
    per_card = db.execute(select(func.avg(TelemetryReading.power_w)).where(
        TelemetryReading.device_id == device.id,
        TelemetryReading.measured_at >= first.start,
        TelemetryReading.measured_at < last.end,
        TelemetryReading.power_w.is_not(None),
    ).group_by(TelemetryReading.gpu_index)).scalars().all()
    if not per_card:
        return None
    try:
        overhead = Decimal(str(cfg.setting_at(db, "system_overhead_watts", utcnow())))
    except KeyError:
        overhead = ZERO
    return sum(per_card, ZERO) + overhead


def _market_rental_price(db: Session, device: Device, fee_pct: Decimal
                         ) -> tuple[str, Decimal] | None:
    """USD per hour after fees from what the platform shows: the latest contract, else the price
    this machine is listed at."""
    rental = db.scalars(select(Rental).where(
        Rental.device_id == device.id, Rental.price.is_not(None), Rental.currency.is_not(None),
    ).order_by(Rental.started_at.desc()).limit(1)).first()
    now = utcnow()
    if rental is not None:
        conv = cfg.to_usd(db, rental.price, rental.currency, now)
        if conv:
            per_day = conv[0] if rental.price_period is PricePeriodDb.DAY else conv[0] * 24
            return "contract", per_day / HOURS_PER_DAY * (1 - fee_pct / HUNDRED)
    snap = db.scalars(select(DeviceStatusSnapshot).where(
        DeviceStatusSnapshot.device_id == device.id,
        DeviceStatusSnapshot.price_per_day.is_not(None),
    ).order_by(DeviceStatusSnapshot.captured_at.desc()).limit(1)).first()
    prices = snap.price_per_day if snap else None
    for currency in sorted(prices or {}, key=lambda c: (c != "CLORE", c != "USD", c)):
        conv = cfg.to_usd(db, to_decimal(prices[currency]), currency, now)
        if conv and conv[0] > 0:
            return "listing", conv[0] / HOURS_PER_DAY * (1 - fee_pct / HUNDRED)
    return None


def _per_hour_rates(db: Session, device: Device, start: date, end: date) -> dict[str, Any]:
    rows = db.scalars(select(DailyDevicePnl).where(
        DailyDevicePnl.device_id == device.id,
        DailyDevicePnl.day >= start, DailyDevicePnl.day <= end)).all()
    rental_h = sum((r.rental_hours for r in rows), ZERO)
    mining_h = sum((r.mining_hours for r in rows), ZERO)
    down_h = sum((r.downtime_hours for r in rows), ZERO)
    expenses = sum((r.other_expenses for r in rows), ZERO)
    observed = max(rental_h + mining_h + down_h, _observed_hours(db, device, start, end))

    rate = cfg.device_rate_on(db, device.id, end)
    tariff = cfg.tariff_on(db, end, "asic" if device.device_type is DeviceType.ASIC else "gpu")
    measured = _measured_watts(db, device, start, end)
    flags: list[str] = []
    netted = bool(rate and rate.revenue_net_of_electricity)
    if tariff is None and not netted:
        flags.append("missing_tariff")

    def electricity_per_hour(watts: int | None, mode: str) -> Decimal:
        if netted or tariff is None:
            return ZERO
        drawn = Decimal(watts) if watts is not None else measured
        if drawn is None:
            flags.append(f"no_rated_power_{mode}")
            return ZERO
        return drawn / 1000 * tariff.usd_per_kwh

    def mode(hours: Decimal, actual_gross: Decimal, actual_fee: Decimal, est_gross: Decimal,
             est_fee: Decimal, configured: Decimal | None, fee_pct: Decimal,
             watts: int | None, name: str, market: tuple[str, Decimal] | None = None,
             lumpy: bool = False) -> dict[str, Any]:
        # Wallet money arrives in lumps: over a few hours it says nothing about an hourly rate.
        if hours > 0 and actual_gross > 0 and (not lumpy or hours >= MIN_ACTUAL_HOURS):
            source, net = "actual", divide(actual_gross - actual_fee, hours)
        elif hours > 0 and est_gross > 0:
            source, net = "estimate", divide(est_gross - est_fee, hours)
        elif configured is not None:
            source, net = "configured", configured * (1 - fee_pct / HUNDRED)
        elif market is not None:
            source, net = market
        else:
            return {"source": "none", "hours": hours, "revenue_net_of_fees_per_hour": None,
                    "electricity_per_hour": None, "net_per_hour": None}
        power = electricity_per_hour(watts, name)
        return {"source": source, "hours": hours, "revenue_net_of_fees_per_hour": net,
                "electricity_per_hour": power, "net_per_hour": net - power}

    configured_rental = None
    if rate and rate.rental_price is not None and rate.rental_price_period:
        per_hour = price_per_hour(rate.rental_price, PricePeriod(rate.rental_price_period.value))
        conv = cfg.to_usd(db, per_hour, rate.rental_price_currency or "USD", utcnow())
        if conv is None:
            flags.append("missing_fx_rate")
        else:
            configured_rental = conv[0]

    def sum_of(attr: str) -> Decimal:
        return sum((getattr(r, attr) for r in rows), ZERO)

    # `fees` is not split by stream in daily P&L: attribute it by each stream's share of revenue.
    # At the coins' worth now (services/coin_value.py).
    rental_gross, mining_gross = sum_of("rental_value"), sum_of("mining_value")
    # What was in the wallet before the panel was watching wasn't earned in the hours it counted.
    book = coin_value.ledger(db)

    def opening_now(entry: dict[str, Any]) -> Decimal:
        found = book.entry(entry)
        return Decimal(entry["gross_usd"]) + (found[2] if found else ZERO)

    rental_gross -= sum((opening_now(e) for r in rows
                         for e in (r.inputs or {}).get("revenue", []) if e.get("opening")), ZERO)
    total_gross = rental_gross + mining_gross
    fees = sum_of("fees")
    rental_fee = divide(fees * rental_gross, total_gross) if total_gross else ZERO
    rental_est, mining_est = sum_of("rental_revenue_estimate"), sum_of("mining_revenue_estimate")
    rental_est_fee = (divide(sum_of("fees_estimate") * rental_est, rental_est + mining_est)
                      if rental_est + mining_est else ZERO)
    rental = mode(rental_h, rental_gross, rental_fee, rental_est, rental_est_fee,
                  configured_rental, rate.rental_fee_percent if rate else ZERO,
                  rate.power_w_rental if rate else None, "rental",
                  _market_rental_price(db, device, rate.rental_fee_percent if rate else ZERO),
                  lumpy=any(e.get("source") == RevenueSource.PLATFORM_REPORTED.value
                            and e.get("counted_as") == "rental_actual"
                            for r in rows for e in (r.inputs or {}).get("revenue", [])))
    mining = mode(mining_h, mining_gross, fees - rental_fee, mining_est,
                  sum_of("fees_estimate") - rental_est_fee,
                  rate.mining_estimate_usd_per_hour if rate else None,
                  rate.mining_fee_percent if rate else ZERO,
                  rate.power_w_mining if rate else None, "mining")
    return {
        "rental": rental, "mining": mining, "flags": sorted(set(flags)),
        "idle_electricity_per_hour": (Decimal(rate.power_w_idle) / 1000 * tariff.usd_per_kwh
                                      if rate and rate.power_w_idle and tariff and not netted
                                      else ZERO),
        "occupancy_percent": divide(rental_h * 100, observed) if observed else None,
        "observed_hours": observed, "downtime_hours": down_h,
        "days_with_data": len(rows),
        "fixed_costs_per_day": divide(expenses, Decimal(len(rows))) if rows else ZERO,
    }


def _scenario(rates: dict[str, Any], a: Assumptions) -> dict[str, Any]:
    rental, mining = rates["rental"]["net_per_hour"], rates["mining"]["net_per_hour"]
    idle = rates["idle_electricity_per_hour"]
    available = HOURS_PER_DAY * a.uptime_percent / HUNDRED
    rented = available * a.occupancy_percent / HUNDRED
    unrented = available - rented
    rental_rate = None if rental is None else _scaled(rates["rental"], a.rental_price_factor)
    mining_rate = None if mining is None else _scaled(rates["mining"], a.mining_factor)

    def result(per_day: Decimal | None) -> dict[str, Decimal] | None:
        if per_day is None:
            return None
        net = per_day - a.fixed_costs_usd_per_day
        return {"per_day": net, "per_month": net * DAYS_PER_MONTH,
                "per_available_hour": divide(net, available) if available else ZERO}

    strategies = {
        "mining_only": result(None if mining_rate is None else available * mining_rate),
        "rental_only": result(None if rental_rate is None
                              else rented * rental_rate - unrented * idle),
        "rental_then_mining": result(None if rental_rate is None or mining_rate is None
                                     else rented * rental_rate + unrented * mining_rate),
    }
    known = {k: v["per_day"] for k, v in strategies.items() if v}
    return {"assumptions": a, "rented_hours_per_day": rented, "strategies": strategies,
            "best": max(known, key=known.get) if known else None}


def _scaled(m: dict[str, Any], factor: Decimal) -> Decimal:
    return m["revenue_net_of_fees_per_hour"] * factor - m["electricity_per_hour"]


def compare_device(db: Session, device: Device, start: date, end: date,
                   overrides: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    rates = _per_hour_rates(db, device, start, end)
    scenarios = default_scenarios(rates["occupancy_percent"], rates["fixed_costs_per_day"])
    for name, patch in (overrides or {}).items():
        if name not in scenarios:
            raise ComparisonError(f"unknown scenario {name!r}")
        base = scenarios[name].__dict__ | {k: to_decimal(v) for k, v in patch.items()}
        scenarios[name] = Assumptions(**base)
    rental, mining = rates["rental"]["net_per_hour"], rates["mining"]["net_per_hour"]
    comparable = rental is not None and mining is not None
    # Lower of the two sources: an hour figure is only as reliable as its weaker side.
    order = ["none", "listing", "configured", "contract", "estimate", "actual"]
    reliability = min((rates["rental"]["source"], rates["mining"]["source"]), key=order.index)
    return {
        "device_id": device.id, "device_name": device.name, "from": start, "to": end,
        **rates, "comparable": comparable, "reliability": reliability,
        "rental_minus_mining_per_hour": rental - mining if comparable else None,
        "higher": None if not comparable or rental == mining
        else ("rental" if rental > mining else "mining"),
        "scenarios": {k: _scenario(rates, a.validated()) for k, a in scenarios.items()},
    }

"""Effective-dated lookups. A value applies from its `effective_from` until the next
version, so recomputing an old day always uses the values that were in force then."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.money import RoundingPolicy
from app.core.timeutil import utcnow
from app.models import AppSetting, DeviceRate, ElectricityTariff, FxRate
from app.services import memo


def setting_at(db: Session, key: str, at: datetime) -> Any:
    # Every version of the setting read once per transaction (services/memo.py): a page asks
    # for the accounting settings dozens of times, each at its own "now".
    versions = memo.remember(db, ("setting", key), lambda: db.execute(
        select(AppSetting.effective_from, AppSetting.value).where(AppSetting.key == key)
        .order_by(AppSetting.effective_from.desc())).all())
    for effective_from, value in versions:
        if effective_from <= at:
            return value
    raise KeyError(f"setting {key!r} has no value at {at.isoformat()}")


# "Mark a machine offline after" (settings card, 2026-12-18): a machine whose latest reading is
# older than this is stopped, everywhere the panel tells running from stopped by its readings.
OFFLINE_MINUTES_KEY = "machine_offline_minutes"
OFFLINE_MINUTES_CHOICES = (5, 10, 15, 30, 60)
OFFLINE_MINUTES_DEFAULT = 10  # Salad machines' rule before the setting existed


def offline_after(db: Session, at: datetime | None = None) -> timedelta:
    try:
        minutes = int(setting_at(db, OFFLINE_MINUTES_KEY, at or utcnow()))
    except KeyError:  # a database from before migration 0043
        minutes = OFFLINE_MINUTES_DEFAULT
    return timedelta(minutes=minutes)


@dataclass(frozen=True)
class AccountingConfig:
    timezone: str
    day_start_hour: int
    rounding: RoundingPolicy
    loss_policy: str  # "allocate" | "carry_forward"


def accounting_config(db: Session, at: datetime) -> AccountingConfig:
    loss_policy = setting_at(db, "loss_policy", at)
    if loss_policy not in ("allocate", "carry_forward"):
        raise ValueError(f"unknown loss_policy {loss_policy!r}")
    return AccountingConfig(
        timezone=setting_at(db, "timezone", at),
        day_start_hour=int(setting_at(db, "accounting_day_start_hour", at)),
        rounding=RoundingPolicy(setting_at(db, "rounding_policy", at)),
        loss_policy=loss_policy,
    )


@dataclass(frozen=True)
class TariffDay:
    """The tariff in force on a day: as entered (`amount` in `currency`) and in USD on that day.
    A local price follows the rate day by day, so the USD figure of a local tariff moves with it
    while the price entered stays what it was."""

    id: int
    kind: str
    effective_from: date
    amount: Decimal
    currency: str
    usd_per_kwh: Decimal
    notes: str | None


def tariff_on(db: Session, day: date, kind: str = "gpu") -> TariffDay | None:
    """Graphics cards and ASIC machines are billed at different prices. None with no tariff, or
    with a local one and no rate stored at all."""
    from app.services import local_currency  # imports this module

    row = db.scalars(
        select(ElectricityTariff)
        .where(ElectricityTariff.effective_from <= day, ElectricityTariff.kind == kind)
        .order_by(ElectricityTariff.effective_from.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    usd = local_currency.amount_in_usd(db, day, row.amount, row.currency)
    if usd is None:
        return None
    return TariffDay(id=row.id, kind=row.kind, effective_from=row.effective_from,
                     amount=row.amount, currency=row.currency, usd_per_kwh=usd, notes=row.notes)


def device_rate_on(db: Session, device_id: int, day: date) -> DeviceRate | None:
    return db.scalars(
        select(DeviceRate)
        .where(DeviceRate.device_id == device_id, DeviceRate.effective_from <= day)
        .order_by(DeviceRate.effective_from.desc())
        .limit(1)
    ).first()


def latest_usd_rate(db: Session, currency: str) -> tuple[Decimal | None, datetime | None]:
    """Dollars per unit of `currency` now and when that rate was published (a dollar is 1, with no
    date); (None, None) without a rate."""
    if currency == "USD":
        return Decimal(1), None
    fx = fx_rate_at(db, currency, "USD", utcnow())
    return (fx.rate, fx.as_of) if fx else (None, None)


def fx_rate_at(db: Session, base: str, quote: str, at: datetime) -> FxRate | None:
    """Latest rate published at or before `at` (never a future rate)."""
    return db.scalars(
        select(FxRate)
        .where(FxRate.base == base, FxRate.quote == quote, FxRate.as_of <= at)
        .order_by(FxRate.as_of.desc())
        .limit(1)
    ).first()


def to_usd(db: Session, amount: Decimal, currency: str, at: datetime
           ) -> tuple[Decimal, int | None] | None:
    """(usd_amount, fx_rate_id) or None when no rate exists — callers must flag, not guess."""
    from app.services import local_currency  # imports this module

    if currency == "USD" or (currency == local_currency.LOCAL
                             and local_currency.current(db).is_usd):
        return amount, None  # a local currency that is the dollar has the rate 1
    fx = fx_rate_at(db, currency, "USD", at)
    if fx is None and currency == local_currency.LOCAL:
        # A moment before the first rate entered uses that first rate (a past amount entered
        # with today's rate must not be refused).
        fx = local_currency.earliest_row(db)
    if fx is None:
        return None
    return amount * fx.rate, fx.id

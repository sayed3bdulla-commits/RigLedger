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


def tariff_on(db: Session, day: date, kind: str = "gpu") -> ElectricityTariff | None:
    """Graphics cards and ASIC machines are billed at different prices."""
    return db.scalars(
        select(ElectricityTariff)
        .where(ElectricityTariff.effective_from <= day, ElectricityTariff.kind == kind)
        .order_by(ElectricityTariff.effective_from.desc())
        .limit(1)
    ).first()


def device_rate_on(db: Session, device_id: int, day: date) -> DeviceRate | None:
    return db.scalars(
        select(DeviceRate)
        .where(DeviceRate.device_id == device_id, DeviceRate.effective_from <= day)
        .order_by(DeviceRate.effective_from.desc())
        .limit(1)
    ).first()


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
    if currency == "USD":
        return amount, None
    fx = fx_rate_at(db, currency, "USD", at)
    if fx is None:
        return None
    return amount * fx.rate, fx.id

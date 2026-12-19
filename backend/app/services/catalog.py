"""GPU model catalog, reference hashrates, tariffs, expenses, FX rates and app settings.

All of these are reference/operating data edited from the dashboard. Effective-dated
tables only ever get new versions; voidable tables are voided with a reason, never deleted.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import RoundingPolicy, to_decimal
from app.core.timeutil import utcnow
from app.models import (
    AppSetting,
    Asset,
    Device,
    ElectricityTariff,
    Expense,
    FxRate,
)
from app.models.common import AssetKind, ExpenseAllocation, ExpenseCategory
from app.services import audit
from app.services import settings as cfg_settings
from app.services.audit import AuditContext


class CatalogError(ValueError):
    pass


def _positive(name: str, value: Any, allow_zero: bool = False) -> Decimal:
    v = to_decimal(value)
    if v < 0 or (v == 0 and not allow_zero):
        raise CatalogError(f"{name} must be {'zero or ' if allow_zero else ''}positive")
    return v


# ---------------------------------------------------------------- tariffs & expenses

NO_RATE = "no rate is stored for the local currency, so an amount in it can't be turned into USD"


def _entered(db: Session, amount: Any, currency: str, legacy_usd: Any, name: str,
             allow_zero: bool = False) -> tuple[Decimal, str]:
    """(amount, USD | LOCAL) as entered; an older client sends only the USD figure."""
    from app.services import local_currency

    if amount is None:
        if legacy_usd is None:
            raise CatalogError(f"{name} is required")
        amount, currency = legacy_usd, "USD"
    try:
        code = local_currency.entered(db, currency)
    except local_currency.CurrencyError as exc:
        raise CatalogError(str(exc)) from exc
    return _positive(name, amount, allow_zero=allow_zero), code


def _in_usd(db: Session, day: date, amount: Decimal, currency: str) -> Decimal:
    from app.services import local_currency

    usd = local_currency.amount_in_usd(db, day, amount, currency)
    if usd is None:
        raise CatalogError(NO_RATE)
    return usd


def create_tariff(db: Session, ctx: AuditContext, *, effective_from: date, amount: Any = None,
                  currency: str = "USD", usd_per_kwh: Any = None, notes: str | None = None,
                  kind: str = "gpu") -> ElectricityTariff:
    """A price per kWh from `effective_from`, kept as entered (USD or the local currency); a local
    one is turned into USD day by day at that day's rate (`settings.tariff_on`)."""
    if db.scalar(select(func.count()).select_from(ElectricityTariff).where(
            ElectricityTariff.effective_from == effective_from, ElectricityTariff.kind == kind)):
        raise CatalogError("a tariff already starts on that date")
    value, code = _entered(db, amount, currency, usd_per_kwh, "tariff", allow_zero=True)
    row = ElectricityTariff(kind=kind, effective_from=effective_from, amount=value,
                            currency=code, usd_per_kwh=_in_usd(db, effective_from, value, code),
                            notes=notes, created_by=ctx.user_id)
    db.add(row)
    db.flush()
    audit.record(db, ctx, "create", "electricity_tariff", row.id, None, audit.snapshot(row))
    return row


def change_tariff(db: Session, ctx: AuditContext, row: ElectricityTariff, *, amount: Any = None,
                  currency: str | None = None, usd_per_kwh: Any = None,
                  notes: str | None = None) -> ElectricityTariff:
    """A price entered wrong, put right where it stands."""
    before = audit.snapshot(row)
    value, code = _entered(db, amount, currency or row.currency, usd_per_kwh, "tariff",
                           allow_zero=True)
    row.amount, row.currency = value, code
    row.usd_per_kwh = _in_usd(db, row.effective_from, value, code)
    if notes is not None:
        row.notes = notes or None
    db.flush()
    audit.record(db, ctx, "update", "electricity_tariff", row.id, before, audit.snapshot(row))
    return row


# ---------------------------------------------------------------- expenses


def create_expense(db: Session, ctx: AuditContext, *, incurred_on: date,
                   category: ExpenseCategory, description: str,
                   allocation: ExpenseAllocation, amount: Any = None, currency: str = "USD",
                   amount_usd: Any = None, device_id: int | None = None,
                   asset_id: int | None = None, allocation_detail: dict | None = None,
                   reference: str | None = None) -> Expense:
    """An expense kept as entered (USD or the local currency) with its USD figure at the rate of
    its day."""
    entered, code = _entered(db, amount, currency, amount_usd, "amount")
    if allocation is ExpenseAllocation.DEVICE_ONLY:
        if device_id is None or db.get(Device, device_id) is None:
            raise CatalogError("choose the device this expense belongs to")
    else:
        device_id = None
    if allocation is ExpenseAllocation.SHARED_POOL:
        pool = db.get(Asset, asset_id) if asset_id else None
        if pool is None or pool.kind is not AssetKind.SHARED_POOL:
            raise CatalogError("choose the shared-capital asset that pays this expense")
    else:
        asset_id = None
    if allocation is ExpenseAllocation.CUSTOM:
        weights = (allocation_detail or {}).get("device_weights") or {}
        if not weights or any(to_decimal(str(w)) < 0 for w in weights.values()):
            raise CatalogError("custom allocation needs non-negative device weights")
        for dev_id in weights:
            if db.get(Device, int(dev_id)) is None:
                raise CatalogError(f"unknown device {dev_id} in custom weights")
    else:
        allocation_detail = None
    if not description.strip():
        raise CatalogError("a description is required")
    usd = _in_usd(db, incurred_on, entered, code)
    if usd.quantize(Decimal("1e-8")) <= 0:
        raise CatalogError("amount must be positive")
    row = Expense(incurred_on=incurred_on, category=category, description=description.strip(),
                  amount=entered, currency=code, amount_usd=usd.quantize(Decimal("1e-8")),
                  allocation=allocation, device_id=device_id,
                  asset_id=asset_id, allocation_detail=allocation_detail, reference=reference,
                  created_by=ctx.user_id)
    db.add(row)
    db.flush()
    audit.record(db, ctx, "create", "expense", row.id, None, audit.snapshot(row))
    return row


def void_expense(db: Session, ctx: AuditContext, row: Expense, reason: str) -> Expense:
    if row.voided_at is not None:
        raise CatalogError("already voided")
    if not reason.strip():
        raise CatalogError("a reason is required")
    row.voided_at, row.void_reason = utcnow(), reason.strip()
    db.flush()
    audit.record(db, ctx, "void", "expense", row.id, None, {"void_reason": row.void_reason})
    return row


# ---------------------------------------------------------------- FX


def create_fx_rate(db: Session, ctx: AuditContext, *, base: str, quote: str, rate: Any,
                   as_of: datetime, source: str = "manual") -> FxRate:
    # "BHD" from an older client is the local currency, stored as LOCAL (round 6).
    base, quote = (("LOCAL" if c.strip().upper() == "BHD" else c.strip().upper())
                   for c in (base, quote))
    if base == quote:
        raise CatalogError("base and quote must differ")
    row = FxRate(base=base, quote=quote, rate=_positive("rate", rate), as_of=as_of,
                 source=source, created_by=ctx.user_id)
    db.add(row)
    db.flush()
    audit.record(db, ctx, "create", "fx_rate", row.id, None, audit.snapshot(row))
    return row


# ---------------------------------------------------------------- app settings


def _tz(v: Any) -> str:
    try:
        ZoneInfo(str(v))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise CatalogError(f"unknown timezone {v!r}") from exc
    return str(v)


def _int_range(lo: int, hi: int):  # noqa: ANN202
    def check(v: Any) -> int:
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise CatalogError(f"must be a whole number from {lo} to {hi}")
        return v
    return check


def _choice(*options: str):  # noqa: ANN202
    def check(v: Any) -> str:
        if v not in options:
            raise CatalogError(f"must be one of {', '.join(options)}")
        return v
    return check


def _int_choice(*options: int):  # noqa: ANN202
    def check(v: Any) -> int:
        if isinstance(v, bool) or not isinstance(v, int) or v not in options:
            raise CatalogError(f"must be one of {', '.join(str(o) for o in options)}")
        return v
    return check


SETTING_VALIDATORS = {
    "timezone": _tz,
    "accounting_day_start_hour": _int_range(0, 23),
    # USD or the local currency ("BHD" from an older client is the local currency).
    "display_currency": lambda v: _choice("USD", "LOCAL")("LOCAL" if v == "BHD" else v),
    "rounding_policy": _choice(*(p.value for p in RoundingPolicy)),
    "display_decimals": _int_range(0, 8),
    "sync_interval_minutes": _int_range(15, 1440),
    "loss_policy": _choice("allocate", "carry_forward"),
    "raw_snapshot_retention_days": _int_range(30, 3650),
    cfg_settings.OFFLINE_MINUTES_KEY: _int_choice(*cfg_settings.OFFLINE_MINUTES_CHOICES),
}


def current_settings(db: Session, at: datetime | None = None) -> dict[str, Any]:
    at = at or utcnow()
    latest = (select(AppSetting.key, func.max(AppSetting.effective_from).label("eff"))
              .where(AppSetting.effective_from <= at).group_by(AppSetting.key).subquery())
    rows = db.execute(select(AppSetting).join(
        latest, (AppSetting.key == latest.c.key) & (AppSetting.effective_from == latest.c.eff)))
    return {r.key: r.value for (r,) in rows}


# The settings that draw the business days' bounds.
DAY_KEYS = ("timezone", "accounting_day_start_hour")
FROM_THE_START = "set in Settings from the start"


def _days_unset(db: Session) -> bool:
    """No business day was ever drawn by a chosen timezone or day start: both still have only the
    install's first value, or nothing is on the books yet."""
    from app.models import DailyDevicePnl

    versions = db.execute(select(AppSetting.reason).where(AppSetting.key.in_(DAY_KEYS))).all()
    seed_only = all(r == "initial default" for (r,) in versions)
    return seed_only or db.scalar(select(func.count()).select_from(DailyDevicePnl)) == 0


def set_setting(db: Session, ctx: AuditContext, key: str, value: Any, reason: str | None = None,
                effective_from: datetime | None = None) -> AppSetting:
    """A new version of a setting from `effective_from` (now). The timezone or the day start chosen
    before any business day was drawn with a chosen one (a new install setting itself up) applies
    from the start of the books instead, so the days before it are not left in the old zone and no
    hours fall between two zones' days (SIM-03): the caller works every day out again
    (`row.reason == FROM_THE_START`)."""
    if key not in SETTING_VALIDATORS:
        raise CatalogError(f"unknown or read-only setting {key!r}")
    value = SETTING_VALIDATORS[key](value)
    if key in DAY_KEYS and effective_from is None and _days_unset(db):
        first = db.scalars(select(AppSetting).where(AppSetting.key == key)
                           .order_by(AppSetting.effective_from).limit(1)).first()
        if first is not None:
            old = current_settings(db).get(key)
            if old == value:
                raise CatalogError("value is unchanged")
            # Every later version goes too: the chosen value is the install's from the start.
            for later in db.scalars(select(AppSetting).where(
                    AppSetting.key == key, AppSetting.id != first.id)):
                db.delete(later)
            first.value, first.reason, first.created_by = value, FROM_THE_START, ctx.user_id
            db.flush()
            audit.record(db, ctx, "set_setting", "app_setting", key, {"value": old},
                         {"value": value, "effective_from": first.effective_from,
                          "from_the_start": True})
            return first
    when = effective_from or utcnow()
    old = current_settings(db, when).get(key)
    if old == value:
        raise CatalogError("value is unchanged")
    row = AppSetting(key=key, value=value, effective_from=when, reason=reason,
                     created_by=ctx.user_id)
    db.add(row)
    db.flush()
    audit.record(db, ctx, "set_setting", "app_setting", key, {"value": old},
                 {"value": value, "effective_from": when})
    return row

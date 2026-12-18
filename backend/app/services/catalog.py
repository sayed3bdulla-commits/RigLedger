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
    GpuModel,
    ReferenceHashrate,
)
from app.models.common import AssetKind, ExpenseAllocation, ExpenseCategory
from app.services import audit
from app.services import settings as cfg_settings
from app.services.audit import AuditContext
from app.services.devices import DeviceError, validate_hashrate_unit


class CatalogError(ValueError):
    pass


def _positive(name: str, value: Any, allow_zero: bool = False) -> Decimal:
    v = to_decimal(value)
    if v < 0 or (v == 0 and not allow_zero):
        raise CatalogError(f"{name} must be {'zero or ' if allow_zero else ''}positive")
    return v


# ---------------------------------------------------------------- GPU models


def create_gpu_model(db: Session, ctx: AuditContext, **fields: Any) -> GpuModel:
    dup = db.scalar(select(func.count()).select_from(GpuModel).where(
        GpuModel.manufacturer == fields["manufacturer"],
        GpuModel.model_name == fields["model_name"],
        GpuModel.vram_gb == fields["vram_gb"]))
    if dup:
        raise CatalogError("this model with this VRAM already exists")
    if fields["vram_gb"] <= 0 or (fields.get("reference_power_w") or 1) <= 0:
        raise CatalogError("VRAM and power must be positive")
    model = GpuModel(**fields, is_builtin=False)
    db.add(model)
    db.flush()
    audit.record(db, ctx, "create", "gpu_model", model.id, None, audit.snapshot(model))
    return model


def update_gpu_model(db: Session, ctx: AuditContext, model: GpuModel, **fields: Any) -> GpuModel:
    before = audit.snapshot(model)
    for k, v in fields.items():
        setattr(model, k, v)
    db.flush()
    old, new = audit.diff(before, audit.snapshot(model))
    if new:
        audit.record(db, ctx, "update", "gpu_model", model.id, old, new)
    return model


def create_reference_hashrate(db: Session, ctx: AuditContext, **fields: Any) -> ReferenceHashrate:
    if not (fields.get("source") or "").strip():
        raise CatalogError("a source is required for reference hashrates")
    _positive("hashrate", fields["hashrate"])
    try:
        validate_hashrate_unit(fields["unit"], fields["algorithm"])
    except DeviceError as exc:
        raise CatalogError(str(exc)) from exc
    row = ReferenceHashrate(**fields, created_by=ctx.user_id)
    db.add(row)
    db.flush()
    audit.record(db, ctx, "create", "reference_hashrate", row.id, None, audit.snapshot(row))
    return row


# ---------------------------------------------------------------- tariffs


def create_tariff(db: Session, ctx: AuditContext, *, effective_from: date, usd_per_kwh: Any,
                  notes: str | None = None, kind: str = "gpu") -> ElectricityTariff:
    if db.scalar(select(func.count()).select_from(ElectricityTariff).where(
            ElectricityTariff.effective_from == effective_from, ElectricityTariff.kind == kind)):
        raise CatalogError("a tariff already starts on that date")
    row = ElectricityTariff(kind=kind, effective_from=effective_from,
                            usd_per_kwh=_positive("tariff", usd_per_kwh, allow_zero=True),
                            notes=notes, created_by=ctx.user_id)
    db.add(row)
    db.flush()
    audit.record(db, ctx, "create", "electricity_tariff", row.id, None, audit.snapshot(row))
    return row


# ---------------------------------------------------------------- expenses


def create_expense(db: Session, ctx: AuditContext, *, incurred_on: date,
                   category: ExpenseCategory, description: str, amount_usd: Any,
                   allocation: ExpenseAllocation, device_id: int | None = None,
                   asset_id: int | None = None, allocation_detail: dict | None = None,
                   reference: str | None = None) -> Expense:
    amount = _positive("amount", amount_usd)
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
    row = Expense(incurred_on=incurred_on, category=category, description=description.strip(),
                  amount_usd=amount, allocation=allocation, device_id=device_id,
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
    base, quote = base.strip().upper(), quote.strip().upper()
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
    "display_currency": _choice("USD", "BHD"),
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


def set_setting(db: Session, ctx: AuditContext, key: str, value: Any, reason: str | None = None,
                effective_from: datetime | None = None) -> AppSetting:
    if key not in SETTING_VALIDATORS:
        raise CatalogError(f"unknown or read-only setting {key!r}")
    value = SETTING_VALIDATORS[key](value)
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

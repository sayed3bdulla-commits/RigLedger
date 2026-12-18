"""Devices, installed cards, effective-dated operating rates and maintenance (GPU.md §4, §13).

Validation follows GPU.md §13: no negative money/power, prices always carry their period,
hashrate units must exist and match the algorithm's dimension (an RTX card mining kawpow
can't be given TH/s-of-SHA256 semantics by accident: Sol/s vs H/s vs graphs/s).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO, to_decimal
from app.core.timeutil import utcnow
from app.core.units import UNITS, default_unit_for_algorithm, get_unit
from app.models import (
    Device,
    DeviceGpu,
    DeviceRate,
    DeviceStatusSnapshot,
    GpuModel,
    MaintenanceLog,
)
from app.models.common import (
    DeviceStatus,
    DeviceType,
    MaintenanceKind,
    MiningRecognition,
    OperatingState,
    PricePeriodDb,
)
from app.services import audit
from app.services.audit import AuditContext

DEVICE_FIELDS = ("name", "device_type", "manufacturer", "model", "status",
                 "other_components_cost_usd", "assembly_cost_usd", "shipping_customs_cost_usd",
                 "internal_ip", "purchased_on", "commissioned_on", "notes")
MONEY_FIELDS = ("other_components_cost_usd", "assembly_cost_usd", "shipping_customs_cost_usd")
MINING_STILL_TRUE = timedelta(minutes=75)  # pools are read hourly; Clore every 15 minutes


class DeviceError(ValueError):
    """Invalid device data (reported to the user as 422/409)."""


def _non_negative(name: str, value: Any) -> Decimal | None:
    if value is None:
        return None
    v = to_decimal(value)
    if v < 0:
        raise DeviceError(f"{name} cannot be negative")
    return v


def current_snapshot(db: Session, device_id: int) -> DeviceStatusSnapshot | None:
    """What a device is doing, when platforms report at different rates: a problem or a rental
    first, then a pool's recent word that it's mining, then simply the latest reading."""
    latest = db.scalars(
        select(DeviceStatusSnapshot)
        .where(DeviceStatusSnapshot.device_id == device_id)
        .order_by(DeviceStatusSnapshot.captured_at.desc())
        .limit(1)
    ).first()
    if latest is None:
        return None
    newest: dict[int | None, DeviceStatusSnapshot] = {}
    for snap in db.scalars(
        select(DeviceStatusSnapshot)
        .where(
            DeviceStatusSnapshot.device_id == device_id,
            DeviceStatusSnapshot.captured_at >= latest.captured_at - MINING_STILL_TRUE,
        )
        .order_by(DeviceStatusSnapshot.captured_at.desc())
    ):
        newest.setdefault(snap.integration_account_id, snap)
    rows = list(newest.values())
    for matches in (
        lambda s: s.online is False,
        lambda s: s.state is OperatingState.RENTED,
        lambda s: s.state is OperatingState.RUNNING,
    ):
        found = next((s for s in rows if matches(s)), None)
        if found is not None:
            return found
    return latest


def total_cost(db: Session, device: Device) -> Decimal:
    cards = db.scalars(select(DeviceGpu.purchase_price_usd).where(
        DeviceGpu.device_id == device.id, DeviceGpu.removed_on.is_(None)))
    return (sum(cards, ZERO) + device.other_components_cost_usd + device.assembly_cost_usd
            + device.shipping_customs_cost_usd)


# ---------------------------------------------------------------- devices


def create_device(db: Session, ctx: AuditContext, *, cards: list[dict[str, Any]] | None = None,
                  **fields: Any) -> Device:
    name = fields["name"].strip()
    if db.scalar(select(func.count()).select_from(Device).where(Device.name == name)):
        raise DeviceError("a device with this name already exists")
    if fields.get("status") == DeviceStatus.ARCHIVED:
        raise DeviceError("create the device first, then archive it")
    for f in MONEY_FIELDS:
        fields[f] = _non_negative(f, fields.get(f)) or ZERO
    device = Device(**{k: v for k, v in fields.items() if k in DEVICE_FIELDS} | {"name": name})
    db.add(device)
    db.flush()
    audit.record(db, ctx, "create", "device", device.id, None, audit.snapshot(device))
    for card in cards or []:
        add_card(db, ctx, device, **card)
    if device.device_type is DeviceType.GPU_RIG:
        # Keep inventory created through the CLI and API on the same automatic project path.
        from app.services import project as project_service

        project_service.after_gpu_inventory_change(db, ctx)
    return device


def update_device(db: Session, ctx: AuditContext, device: Device, **fields: Any) -> Device:
    if device.status is DeviceStatus.ARCHIVED:
        raise DeviceError("archived devices are read-only; restore it first")
    if fields.get("status") == DeviceStatus.ARCHIVED:
        raise DeviceError("use the archive action to archive a device")
    if "name" in fields:
        fields["name"] = fields["name"].strip()
        clash = db.scalar(select(func.count()).select_from(Device).where(
            Device.name == fields["name"], Device.id != device.id))
        if clash:
            raise DeviceError("a device with this name already exists")
    for f in MONEY_FIELDS:
        if f in fields:
            fields[f] = _non_negative(f, fields[f]) or ZERO
    before = audit.snapshot(device)
    for k, v in fields.items():
        if k in DEVICE_FIELDS:
            setattr(device, k, v)
    db.flush()
    old, new = audit.diff(before, audit.snapshot(device))
    if new:
        audit.record(db, ctx, "update", "device", device.id, old, new)
    return device


def archive_device(db: Session, ctx: AuditContext, device: Device, reason: str) -> Device:
    """Archive instead of delete: history (P&L, rentals, revenue) keeps pointing at it."""
    if device.status is DeviceStatus.ARCHIVED:
        raise DeviceError("already archived")
    if not reason.strip():
        raise DeviceError("a reason is required")
    device.status, device.archived_at = DeviceStatus.ARCHIVED, utcnow()
    db.flush()
    audit.record(db, ctx, "archive", "device", device.id, None, {"reason": reason.strip()})
    return device


def restore_device(db: Session, ctx: AuditContext, device: Device) -> Device:
    if device.status is not DeviceStatus.ARCHIVED:
        raise DeviceError("device is not archived")
    device.status, device.archived_at = DeviceStatus.ACTIVE, None
    db.flush()
    audit.record(db, ctx, "restore", "device", device.id)
    return device


# ---------------------------------------------------------------- cards


def add_card(db: Session, ctx: AuditContext, device: Device, *, gpu_model_id: int | None = None,
             slot: int | None = None, serial_number: str | None = None,
             purchase_price_usd: Any = 0, installed_on: date | None = None,
             notes: str | None = None) -> DeviceGpu:
    if gpu_model_id is not None and db.get(GpuModel, gpu_model_id) is None:
        raise DeviceError("unknown GPU model")
    if serial_number and db.scalar(select(func.count()).select_from(DeviceGpu).where(
            DeviceGpu.serial_number == serial_number)):
        raise DeviceError("a card with this serial number already exists")
    card = DeviceGpu(device_id=device.id, gpu_model_id=gpu_model_id, slot=slot,
                     serial_number=serial_number or None,
                     purchase_price_usd=_non_negative("purchase price", purchase_price_usd) or ZERO,
                     installed_on=installed_on, notes=notes)
    db.add(card)
    db.flush()
    audit.record(db, ctx, "create", "device_gpu", card.id, None, audit.snapshot(card))
    return card


def remove_card(db: Session, ctx: AuditContext, card: DeviceGpu, removed_on: date) -> DeviceGpu:
    if card.removed_on is not None:
        raise DeviceError("card already removed")
    if card.installed_on and removed_on < card.installed_on:
        raise DeviceError("removal date is before installation date")
    card.removed_on = removed_on
    db.flush()
    audit.record(db, ctx, "remove", "device_gpu", card.id, None, {"removed_on": removed_on})
    return card


# ---------------------------------------------------------------- rates


def validate_hashrate_unit(unit: str | None, algorithm: str | None) -> None:
    if unit is None:
        return
    if unit not in UNITS:
        raise DeviceError(f"unknown hashrate unit {unit!r}")
    expected = default_unit_for_algorithm(algorithm or "")
    if expected and get_unit(expected).dimension != get_unit(unit).dimension:
        raise DeviceError(
            f"{unit} does not fit algorithm {algorithm} (expected a {expected}-type unit)")


def add_rate(db: Session, ctx: AuditContext, device: Device, *, effective_from: date,
             **fields: Any) -> DeviceRate:
    if db.scalar(select(func.count()).select_from(DeviceRate).where(
            DeviceRate.device_id == device.id, DeviceRate.effective_from == effective_from)):
        raise DeviceError("a rate version already starts on that date")
    price = _non_negative("rental price", fields.get("rental_price"))
    if price is not None and (not fields.get("rental_price_currency")
                              or not fields.get("rental_price_period")):
        raise DeviceError("a rental price needs its currency and period (hour or day)")
    for pct in ("rental_fee_percent", "mining_fee_percent"):
        v = _non_negative(pct, fields.get(pct)) or ZERO
        if v > 100:
            raise DeviceError(f"{pct} must be between 0 and 100")
        fields[pct] = v
    for w in ("power_w_mining", "power_w_rental", "power_w_idle"):
        if fields.get(w) is not None and int(fields[w]) < 0:
            raise DeviceError(f"{w} cannot be negative")
    target = fields.get("target_hashrate")
    unit = fields.get("target_hashrate_unit")
    if (target is None) != (unit is None):
        raise DeviceError("target hashrate and its unit go together")
    if target is not None and to_decimal(target) <= 0:
        raise DeviceError("target hashrate must be positive")
    validate_hashrate_unit(unit, fields.get("mining_algorithm"))
    if fields.get("mining_estimate_usd_per_hour") is not None:
        _non_negative("mining estimate", fields["mining_estimate_usd_per_hour"])
    rate = DeviceRate(
        device_id=device.id, effective_from=effective_from, rental_price=price,
        rental_price_currency=fields.get("rental_price_currency"),
        rental_price_period=PricePeriodDb(fields["rental_price_period"])
        if fields.get("rental_price_period") else None,
        rental_fee_percent=fields["rental_fee_percent"],
        mining_coin=fields.get("mining_coin"), mining_algorithm=fields.get("mining_algorithm"),
        target_hashrate=to_decimal(target) if target is not None else None,
        target_hashrate_unit=unit, mining_fee_percent=fields["mining_fee_percent"],
        mining_recognition=MiningRecognition(fields.get("mining_recognition")
                                             or MiningRecognition.PLATFORM_REPORTED),
        mining_estimate_usd_per_hour=fields.get("mining_estimate_usd_per_hour"),
        power_w_mining=fields.get("power_w_mining"), power_w_rental=fields.get("power_w_rental"),
        power_w_idle=fields.get("power_w_idle"),
        revenue_net_of_electricity=bool(fields.get("revenue_net_of_electricity")),
        notes=fields.get("notes"), created_by=ctx.user_id,
    )
    db.add(rate)
    db.flush()
    audit.record(db, ctx, "create", "device_rate", rate.id, None, audit.snapshot(rate))
    return rate


# ---------------------------------------------------------------- maintenance


def add_maintenance(db: Session, ctx: AuditContext, device: Device, *, occurred_at: datetime,
                    kind: MaintenanceKind, description: str,
                    downtime_hours: Any = None) -> MaintenanceLog:
    if not description.strip():
        raise DeviceError("a description is required")
    entry = MaintenanceLog(device_id=device.id, occurred_at=occurred_at, kind=kind,
                           description=description.strip(),
                           downtime_hours=_non_negative("downtime hours", downtime_hours),
                           created_by=ctx.user_id)
    db.add(entry)
    db.flush()
    audit.record(db, ctx, "create", "maintenance_log", entry.id, None, audit.snapshot(entry))
    return entry

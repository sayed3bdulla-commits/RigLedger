"""Alerts (GPU.md §13): user-defined thresholds, plus failed syncs which always alert.

An open alert is unique per dedupe key: re-triggering refreshes it, and it resolves by itself once
the condition clears. Only observed data triggers an alert; missing data never counts as healthy
or as a fault, except that a device silent past its offline threshold is reported as offline.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import (
    Alert,
    AlertRule,
    Device,
    DeviceStatusSnapshot,
    IntegrationAccount,
    TelemetryReading,
)
from app.models.common import AlertKind, AlertSeverity, IntegrationStatus, OperatingState
from app.services import devices as device_service
from app.services import settings as cfg_service

FRESH_READING = timedelta(minutes=15)
DEFAULT_OFFLINE_MINUTES = Decimal(30)
DEFAULT_LOW_HASHRATE_PERCENT = Decimal(80)
POOL_READING_FRESH = timedelta(hours=1)
STALL_AFTER = timedelta(minutes=30)  # on top of the half hour without a share that ends "running"


def _plain(value: Decimal) -> str:
    return f"{value.normalize():f}"


def _raise(
    db: Session,
    seen: set[str],
    key: str,
    kind: AlertKind,
    severity: AlertSeverity,
    message: str,
    now: datetime,
    device_id: int | None,
    rule: AlertRule | None,
    details: dict[str, Any],
) -> None:
    seen.add(key)
    alert = db.scalars(
        select(Alert).where(Alert.dedupe_key == key, Alert.resolved_at.is_(None))
    ).first()
    if alert:
        alert.last_seen_at, alert.message, alert.details = now, message, details
    else:
        db.add(
            Alert(
                rule_id=rule.id if rule else None,
                device_id=device_id,
                kind=kind,
                severity=severity,
                dedupe_key=key,
                message=message,
                details=details,
                triggered_at=now,
                last_seen_at=now,
            )
        )


def _rules(db: Session, kind: AlertKind) -> list[AlertRule]:
    return list(
        db.scalars(select(AlertRule).where(AlertRule.kind == kind, AlertRule.is_enabled.is_(True)))
    )


def _applies(rules: list[AlertRule], device_id: int) -> AlertRule | None:
    """A device's own rule beats the all-devices rule."""
    own = [r for r in rules if r.device_id == device_id]
    return (own or [r for r in rules if r.device_id is None] or [None])[0]


def _latest_snapshot(db: Session, device_id: int) -> DeviceStatusSnapshot | None:
    return device_service.current_snapshot(db, device_id)


def _temperature(
    db: Session, device: Device, rules: list[AlertRule], now: datetime, seen: set[str]
) -> None:
    rule = _applies(rules, device.id)
    if rule is None or rule.threshold is None:
        return
    since = now - FRESH_READING
    latest = db.scalars(
        select(TelemetryReading)
        .where(
            TelemetryReading.device_id == device.id,
            TelemetryReading.measured_at >= since,
            TelemetryReading.gpu_temp_c.is_not(None),
        )
        .order_by(TelemetryReading.measured_at.desc())
    ).all()
    newest: dict[int, TelemetryReading] = {}
    for r in latest:
        newest.setdefault(r.gpu_index, r)
    for index, r in newest.items():
        if r.gpu_temp_c >= rule.threshold:
            _raise(
                db,
                seen,
                f"temp:{device.id}:{index}",
                AlertKind.TEMPERATURE_HIGH,
                rule.severity,
                f"{device.name} GPU {index}: {_plain(r.gpu_temp_c)}°C "
                f"(limit {_plain(rule.threshold)}°C)",
                now,
                device.id,
                rule,
                {"gpu_index": index, "temp_c": str(r.gpu_temp_c)},
            )


def evaluate_temperature(db: Session, device: Device, now: datetime | None = None) -> None:
    """Called on each telemetry upload, so heat doesn't wait for the hourly pass."""
    now = now or utcnow()
    seen: set[str] = set()
    _temperature(db, device, _rules(db, AlertKind.TEMPERATURE_HIGH), now, seen)
    _resolve(db, seen, now, f"temp:{device.id}:")


def _resolve(db: Session, seen: set[str], now: datetime, prefix: str | None = None) -> int:
    query = select(Alert).where(Alert.resolved_at.is_(None))
    if prefix:
        query = query.where(Alert.dedupe_key.like(f"{prefix}%"))
    count = 0
    for alert in db.scalars(query):
        if alert.dedupe_key not in seen:
            alert.resolved_at = now
            count += 1
    return count


def miner_stalled(db: Session, device: Device, now: datetime | None = None) -> bool:
    """The pool, read recently, has had no shares from a device that has mined and should be
    mining. A pool that hasn't been read says nothing, nor does a worker that never mined."""
    if not device.mining_wanted:
        return False
    now = now or utcnow()
    readings = (DeviceStatusSnapshot.device_id == device.id,
                DeviceStatusSnapshot.hashrate_unit.is_not(None))
    latest = db.scalars(
        select(DeviceStatusSnapshot)
        .where(*readings)
        .order_by(DeviceStatusSnapshot.captured_at.desc())
        .limit(1)
    ).first()
    if (
        latest is None
        or latest.state is not OperatingState.STOPPED
        or now - latest.captured_at > POOL_READING_FRESH
    ):
        return False
    last_mining = db.scalar(
        select(func.max(DeviceStatusSnapshot.captured_at)).where(
            *readings, DeviceStatusSnapshot.state == OperatingState.RUNNING
        )
    )
    return last_mining is not None and now - last_mining > STALL_AFTER


def evaluate(db: Session, now: datetime | None = None) -> dict[str, int]:
    now = now or utcnow()
    seen: set[str] = set()
    temp = _rules(db, AlertKind.TEMPERATURE_HIGH)
    offline = _rules(db, AlertKind.DEVICE_OFFLINE)
    stopped = _rules(db, AlertKind.MINING_STOPPED)
    low = _rules(db, AlertKind.HASHRATE_LOW)

    for device in db.scalars(select(Device).where(Device.archived_at.is_(None))):
        _temperature(db, device, temp, now, seen)
        snap = _latest_snapshot(db, device.id)
        last_reading = db.scalar(
            select(func.max(TelemetryReading.measured_at)).where(
                TelemetryReading.device_id == device.id
            )
        )
        last_seen = max(
            filter(None, (snap.captured_at if snap else None, last_reading)), default=None
        )

        rule = _applies(offline, device.id)
        if rule and last_seen is not None:
            minutes = rule.threshold if rule.threshold is not None else DEFAULT_OFFLINE_MINUTES
            silent = now - last_seen > timedelta(minutes=float(minutes))
            reported_down = bool(snap and snap.online is False)
            if silent or reported_down:
                reason = (
                    "reported offline"
                    if reported_down
                    else f"no data since {last_seen:%Y-%m-%d %H:%M} UTC"
                )
                _raise(
                    db,
                    seen,
                    f"offline:{device.id}",
                    AlertKind.DEVICE_OFFLINE,
                    rule.severity,
                    f"{device.name}: {reason}",
                    now,
                    device.id,
                    rule,
                    {},
                )

        if snap is None:
            continue
        rule = _applies(stopped, device.id)
        # Alerts without a rule once it's a real stall: a slow coin can go half an hour between
        # shares by chance, and nobody should have to ask to hear mining stopped.
        if (
            (rule or miner_stalled(db, device, now))
            and device.mining_wanted
            and snap.state is OperatingState.STOPPED
            and snap.online is not False
        ):
            _raise(
                db,
                seen,
                f"mining:{device.id}",
                AlertKind.MINING_STOPPED,
                rule.severity if rule else AlertSeverity.WARNING,
                f"{device.name}: worker {snap.external_id} stopped submitting shares",
                now,
                device.id,
                rule,
                {"worker": snap.external_id},
            )

        rule = _applies(low, device.id)
        if rule and snap.state is OperatingState.RUNNING and snap.hashrate is not None:
            device_rate = cfg_service.device_rate_on(db, device.id, now.date())
            target = device_rate.target_hashrate if device_rate else None
            unit = device_rate.target_hashrate_unit if device_rate else None
            # Kryptex doesn't document its unit; compare only once it is set and matches.
            if target and unit and unit == snap.hashrate_unit:
                percent = (
                    rule.threshold if rule.threshold is not None else DEFAULT_LOW_HASHRATE_PERCENT
                )
                if snap.hashrate < target * percent / Decimal(100):
                    _raise(
                        db,
                        seen,
                        f"hashrate:{device.id}",
                        AlertKind.HASHRATE_LOW,
                        rule.severity,
                        f"{device.name}: {snap.hashrate} {unit}, below {percent}% of {target}",
                        now,
                        device.id,
                        rule,
                        {},
                    )

    for account in db.scalars(
        select(IntegrationAccount).where(
            IntegrationAccount.status == IntegrationStatus.ERROR,
            IntegrationAccount.is_enabled.is_(True),
        )
    ):
        _raise(
            db,
            seen,
            f"sync:{account.id}",
            AlertKind.SYNC_FAILED,
            AlertSeverity.WARNING,
            f"{account.label}: {account.last_error}",
            now,
            None,
            None,
            {},
        )

    resolved = _resolve(db, seen, now)
    db.flush()
    return {"open": len(seen), "resolved": resolved}

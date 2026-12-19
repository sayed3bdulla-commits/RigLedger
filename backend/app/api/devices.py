"""Devices: the list, restoring an archived one, effective-dated rates and the maintenance log.

Machines are added with an install code (api/integrations.py) or by IP (ASICs); their cards come
from their own agent's readings."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from app.api.deps import AuditCtx, Principal, require
from app.core.security import Permission
from app.db.session import DbSession
from app.models import Device, DeviceGpu, DeviceRate, MaintenanceLog
from app.schemas.operations import (
    CardOut,
    DeviceOut,
    MaintenanceOut,
    RateIn,
    RateOut,
)
from app.services import accounting, card_names, enrolment
from app.services import devices as svc
from app.services import settings as settings_svc
from app.services.devices import DeviceError

router = APIRouter(prefix="/api/devices", tags=["devices"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]
Editor = Annotated[Principal, Depends(require(Permission.EDIT_OPERATIONS))]


def _bad(exc: Exception, code: int = status.HTTP_422_UNPROCESSABLE_CONTENT) -> HTTPException:
    return HTTPException(code, detail=str(exc))


def _device(db, device_id: int) -> Device:  # noqa: ANN001
    device = db.get(Device, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="device_not_found")
    return device


def _out(db, device: Device) -> DeviceOut:  # noqa: ANN001
    out = DeviceOut.model_validate(device)
    out.total_cost_usd = svc.total_cost(db, device)
    cards = select(DeviceGpu).where(DeviceGpu.device_id == device.id).order_by(
        DeviceGpu.slot, DeviceGpu.id)
    namer = card_names.Namer(db)
    out.cards = []
    for c in db.scalars(cards):
        card = CardOut.model_validate(c)
        card.name = namer.card_name(c)
        card.model, card.brand, card.edition = namer.facts(c)
        out.cards.append(card)
    rate = settings_svc.device_rate_on(db, device.id, accounting.business_today(db))
    out.current_rate = RateOut.model_validate(rate) if rate else None
    out.enrolment = enrolment.state(db, device)
    out.agent_configured = device.agent_token_hash is not None
    return out


@router.get("", response_model=list[DeviceOut])
def list_devices(_: Viewer, db: DbSession, include_archived: bool = False) -> list[DeviceOut]:
    q = select(Device).order_by(Device.name)
    if not include_archived:
        q = q.where(Device.archived_at.is_(None))
    # A machine whose code was never used is not on the pages, archived list included.
    q = q.where(~(Device.enroll_code_hash.is_not(None) & Device.enrolled_at.is_(None)
                  & Device.archived_at.is_not(None)))
    return [_out(db, d) for d in db.scalars(q)]


@router.post("/{device_id}/archive", response_model=DeviceOut)
def archive(device_id: int, _: Editor, db: DbSession, ctx: AuditCtx) -> DeviceOut:
    """Off every page and list (its history stays in the totals); «المؤرشفة» brings it back."""
    device = _device(db, device_id)
    try:
        svc.archive_device(db, ctx, device, "archived from the panel")
    except DeviceError as exc:
        raise _bad(exc, status.HTTP_409_CONFLICT) from exc
    db.commit()
    return _out(db, device)


@router.post("/{device_id}/restore", response_model=DeviceOut)
def restore(device_id: int, _: Editor, db: DbSession, ctx: AuditCtx) -> DeviceOut:
    device = _device(db, device_id)
    try:
        svc.restore_device(db, ctx, device)
    except DeviceError as exc:
        raise _bad(exc, status.HTTP_409_CONFLICT) from exc
    db.commit()
    return _out(db, device)


@router.get("/{device_id}/rates", response_model=list[RateOut])
def rates(device_id: int, _: Viewer, db: DbSession) -> list[DeviceRate]:
    _device(db, device_id)
    return list(db.scalars(select(DeviceRate).where(DeviceRate.device_id == device_id)
                           .order_by(DeviceRate.effective_from.desc())))


@router.post("/{device_id}/rates", response_model=RateOut, status_code=201)
def add_rate(device_id: int, body: RateIn, _: Editor, db: DbSession, ctx: AuditCtx) -> DeviceRate:
    data = body.model_dump()
    effective_from = data.pop("effective_from")
    try:
        rate = svc.add_rate(db, ctx, _device(db, device_id), effective_from=effective_from, **data)
    except DeviceError as exc:
        raise _bad(exc) from exc
    db.commit()
    return rate


@router.get("/{device_id}/maintenance", response_model=list[MaintenanceOut])
def maintenance(device_id: int, _: Viewer, db: DbSession) -> list[MaintenanceLog]:
    _device(db, device_id)
    return list(db.scalars(select(MaintenanceLog).where(MaintenanceLog.device_id == device_id)
                           .order_by(MaintenanceLog.occurred_at.desc())))

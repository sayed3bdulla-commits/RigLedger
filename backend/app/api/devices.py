"""Device management: devices, cards, effective-dated rates, maintenance log."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from app.api.dashboard import _json
from app.api.deps import AuditCtx, Principal, require
from app.core.security import Permission
from app.core.timeutil import utcnow
from app.db.session import DbSession
from app.models import Device, DeviceGpu, DeviceRate, MaintenanceLog
from app.models.common import DeviceType
from app.schemas.operations import (
    CardIn,
    CardOut,
    CardRemoveIn,
    DeviceIn,
    DeviceOut,
    DeviceUpdateIn,
    EditionIn,
    MaintenanceIn,
    MaintenanceOut,
    RateIn,
    RateOut,
    ReasonIn,
)
from app.services import accounting, card_machines, card_names, distribution, enrolment, rental_tab
from app.services import devices as svc
from app.services import project as project_svc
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
    return [_out(db, d) for d in db.scalars(q)]


@router.get("/rental-tab")
def rental_tab_view(
    _: Viewer, db: DbSession, days: Annotated[int, Query(ge=1, le=365)] = 30
) -> dict[str, Any]:
    """The devices page's «Rental and wallet» tab: every figure, per card and for all."""
    return _json(rental_tab.view(db, days, utcnow()))


@router.get("/{device_id}", response_model=DeviceOut)
def get_device(device_id: int, _: Viewer, db: DbSession) -> DeviceOut:
    return _out(db, _device(db, device_id))


@router.post("", response_model=DeviceOut, status_code=201)
def create_device(body: DeviceIn, _: Editor, db: DbSession, ctx: AuditCtx) -> DeviceOut:
    data = body.model_dump()
    data["internal_ip"] = str(body.internal_ip) if body.internal_ip else None
    try:
        device = svc.create_device(db, ctx, **data)
    except DeviceError as exc:
        raise _bad(exc, status.HTTP_409_CONFLICT if "exists" in str(exc) else 422) from exc
    db.commit()
    return _out(db, device)


@router.patch("/{device_id}", response_model=DeviceOut)
def update_device(device_id: int, body: DeviceUpdateIn, _: Editor, db: DbSession,
                  ctx: AuditCtx) -> DeviceOut:
    device = _device(db, device_id)
    data = body.model_dump(exclude_unset=True)
    if "internal_ip" in data:
        data["internal_ip"] = str(body.internal_ip) if body.internal_ip else None
    try:
        svc.update_device(db, ctx, device, **data)
    except DeviceError as exc:
        raise _bad(exc, status.HTTP_409_CONFLICT) from exc
    db.commit()
    return _out(db, device)


@router.post("/{device_id}/archive", response_model=DeviceOut)
def archive(device_id: int, body: ReasonIn, _: Editor, db: DbSession, ctx: AuditCtx) -> DeviceOut:
    device = _device(db, device_id)
    try:
        svc.archive_device(db, ctx, device, body.reason)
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


@router.post("/{device_id}/cards", response_model=CardOut, status_code=201)
def add_card(device_id: int, body: CardIn, _: Editor, db: DbSession, ctx: AuditCtx) -> DeviceGpu:
    try:
        card = svc.add_card(db, ctx, _device(db, device_id), **body.model_dump())
    except DeviceError as exc:
        raise _bad(exc) from exc
    project_svc.after_gpu_inventory_change(db, ctx)
    db.commit()
    return card


@router.post("/{device_id}/cards/{card_id}/remove", response_model=CardOut)
def remove_card(device_id: int, card_id: int, body: CardRemoveIn, _: Editor, db: DbSession,
                ctx: AuditCtx) -> DeviceGpu:
    card = db.get(DeviceGpu, card_id)
    if card is None or card.device_id != device_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="card_not_found")
    try:
        svc.remove_card(db, ctx, card, body.removed_on)
    except DeviceError as exc:
        raise _bad(exc) from exc
    db.commit()
    return card


@router.put("/{device_id}/cards/{card_id}/edition")
def card_edition(device_id: int, card_id: int, body: EditionIn, _: Editor, db: DbSession,
                 ctx: AuditCtx) -> dict[str, Any]:
    """The owner types the edition (and the maker, when the card didn't say it); the card's name
    on every page follows: "RTX 3090 MSI SUPRIM X 1x"."""
    card = db.get(DeviceGpu, card_id)
    if card is None or card.device_id != device_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="card_not_found")
    name = card_names.set_edition(db, ctx, card=card, brand=body.brand, edition=body.edition)
    db.commit()
    return {"name": name}


@router.put("/{device_id}/edition")
def machine_edition(device_id: int, body: EditionIn, _: Editor, db: DbSession,
                    ctx: AuditCtx) -> dict[str, Any]:
    """The same for a graphics machine with no card on record (from before cards were tracked)."""
    device = _device(db, device_id)
    if device.device_type is not DeviceType.GPU_RIG:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="not_a_gpu_machine")
    name = card_names.set_edition(db, ctx, device=device, brand=body.brand, edition=body.edition)
    db.commit()
    return {"name": name}


@router.post("/{device_id}/cards/{card_id}/split")
def split_card(device_id: int, card_id: int, _: Editor, db: DbSession,
               ctx: AuditCtx) -> dict[str, Any]:
    """Make a card a machine of its own (services/card_machines.py): its readings, mining and
    project are its own from the day it went in; a rental of the whole computer is shared."""
    card = db.get(DeviceGpu, card_id)
    if card is None or card.device_id != device_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="card_not_found")
    try:
        machine = card_machines.split_card(db, ctx, card)
    except card_machines.SplitError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    project_svc.after_gpu_inventory_change(db, ctx)
    distribution.refresh_from(db, ctx, card.installed_on or accounting.business_today(db))
    db.commit()
    return {"id": machine.id, "name": machine.name, "host_device_id": machine.host_device_id,
            "rental_weight": str(machine.rental_weight) if machine.rental_weight else None}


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


@router.post("/{device_id}/maintenance", response_model=MaintenanceOut, status_code=201)
def add_maintenance(device_id: int, body: MaintenanceIn, _: Editor, db: DbSession,
                    ctx: AuditCtx) -> MaintenanceLog:
    try:
        entry = svc.add_maintenance(db, ctx, _device(db, device_id), **body.model_dump())
    except DeviceError as exc:
        raise _bad(exc) from exc
    db.commit()
    return entry

"""Salad (salad.md): machines, the owner's lifetime-earnings entries, and the public demand monitor.

Reading needs `view`; every change needs `edit_operations` and, like every other money change, the
action password (checked in `deps` for each non-GET request). Refusals answer with a short code
(`detail`) the page turns into its own words. The panel never signs in to Salad.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.api.dashboard import _json
from app.api.deps import AuditCtx, Principal, require
from app.core.security import Permission
from app.db.session import DbSession
from app.services import salad
from app.services.salad import SaladError

router = APIRouter(prefix="/api/salad", tags=["salad"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]
Editor = Annotated[Principal, Depends(require(Permission.EDIT_OPERATIONS))]


def _refused(db, exc: SaladError) -> HTTPException:  # noqa: ANN001
    db.rollback()  # nothing of a refused change is kept
    return HTTPException(exc.status, detail=exc.code)


@router.get("")
def overview(_: Viewer, db: DbSession) -> dict[str, Any]:
    return _json(salad.overview(db))


class MachineIn(BaseModel):
    device_id: int
    from_day: date
    salad_machine_id: str | None = Field(default=None, max_length=128)


@router.post("/machines", status_code=status.HTTP_201_CREATED)
def add_machine(body: MachineIn, _: Editor, db: DbSession, ctx: AuditCtx) -> dict[str, Any]:
    try:
        link = salad.add_machine(db, ctx, body.device_id, body.from_day, body.salad_machine_id)
    except SaladError as exc:
        raise _refused(db, exc) from exc
    db.commit()
    return _json({"device_id": link.device_id, "since": link.active_from, "until": None})


class EndIn(BaseModel):
    to_day: date


@router.post("/machines/{device_id}/end")
def end_machine(device_id: int, body: EndIn, _: Editor, db: DbSession,
                ctx: AuditCtx) -> dict[str, Any]:
    try:
        link = salad.end_machine(db, ctx, device_id, body.to_day)
    except SaladError as exc:
        raise _refused(db, exc) from exc
    db.commit()
    return _json({"device_id": link.device_id, "since": link.active_from,
                  "until": link.active_to})


@router.delete("/machines/{device_id}")
def remove_machine(device_id: int, _: Editor, db: DbSession, ctx: AuditCtx) -> dict[str, Any]:
    """A machine marked by mistake, with no live entry behind it: as if never marked."""
    try:
        salad.remove_machine(db, ctx, device_id)
    except SaladError as exc:
        raise _refused(db, exc) from exc
    db.commit()
    return {"device_id": device_id, "removed": True}


class EntryIn(BaseModel):
    """`lifetime_usd` as a decimal string; its limits (not negative, at most 12 integer digits and
    8 decimals) are checked by the service, so a refusal comes back as one short code."""

    lifetime_usd: Decimal
    at: datetime | None = None
    device_id: int | None = None
    start_day: date | None = None


@router.post("/entries", status_code=status.HTTP_201_CREATED)
def add_entry(body: EntryIn, _: Editor, db: DbSession, ctx: AuditCtx) -> dict[str, Any]:
    """Answers with the entry and `earned_usd`, what it added since the previous one."""
    try:
        entry = salad.add_entry(db, ctx, body.lifetime_usd, body.at, body.device_id,
                                body.start_day)
    except SaladError as exc:
        raise _refused(db, exc) from exc
    db.commit()
    return _json(salad.entry_out(db, entry))


class VoidIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/entries/{entry_id}/void")
def void_entry(entry_id: int, body: VoidIn, _: Editor, db: DbSession,
               ctx: AuditCtx) -> dict[str, Any]:
    try:
        entry = salad.void_entry(db, ctx, entry_id, body.reason)
    except SaladError as exc:
        raise _refused(db, exc) from exc
    db.commit()
    return _json(salad.entry_out(db, entry))


@router.get("/demand/models")
def demand_models(_: Viewer, db: DbSession) -> list[dict[str, Any]]:
    return _json(salad.demand_models(db))


@router.get("/demand")
def demand(_: Viewer, db: DbSession,
           gpu: Annotated[str, Query(min_length=1, max_length=128)],
           range_: Annotated[Literal["24h", "7d", "30d", "180d", "365d"],
                             Query(alias="range")] = "7d") -> dict[str, Any]:
    found = salad.demand_history(db, gpu, range_)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="gpu_not_found")
    return _json(found)

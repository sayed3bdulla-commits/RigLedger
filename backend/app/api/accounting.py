"""Accounting results: recompute, daily device P&L, partner allocations."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from app.api.deps import AuditCtx, Principal, require
from app.core.security import Permission
from app.db.session import DbSession
from app.models import DailyDevicePnl, PartnerAllocation
from app.schemas.partners import (
    AllocationOut,
    DailyPnlOut,
    RecomputeIn,
    RecomputeOut,
)
from app.services import distribution

router = APIRouter(prefix="/api", tags=["accounting"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]
Manager = Annotated[Principal, Depends(require(Permission.MANAGE_PARTNERS))]
MAX_RANGE_DAYS = 400
FromDate = Annotated[date, Query(alias="from")]
ToDate = Annotated[date, Query(alias="to")]


def _range(start: date, end: date) -> None:
    if end < start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="end_before_start")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="range_too_long")


@router.post("/accounting/recompute", response_model=RecomputeOut, response_model_by_alias=True)
def recompute(body: RecomputeIn, _: Manager, db: DbSession, ctx: AuditCtx) -> RecomputeOut:
    _range(body.start, body.end)
    summary = distribution.recompute_range(db, ctx, body.start, body.end)
    db.commit()
    return RecomputeOut(start=body.start, end=body.end, days=summary["days"],
                        device_days=summary["device_days"], unallocated=summary["unallocated"],
                        flags=summary["flags"])


@router.get("/accounting/daily", response_model=list[DailyPnlOut])
def daily(_: Viewer, db: DbSession, start: FromDate, end: ToDate,
          device_id: int | None = None) -> list[DailyDevicePnl]:
    _range(start, end)
    q = (select(DailyDevicePnl).where(DailyDevicePnl.day >= start, DailyDevicePnl.day <= end)
         .order_by(DailyDevicePnl.day, DailyDevicePnl.device_id))
    if device_id is not None:
        q = q.where(DailyDevicePnl.device_id == device_id)
    return list(db.scalars(q))


@router.get("/accounting/allocations", response_model=list[AllocationOut])
def allocations(_: Viewer, db: DbSession, start: FromDate, end: ToDate,
                partner_id: int | None = None) -> list[PartnerAllocation]:
    _range(start, end)
    q = (select(PartnerAllocation)
         .where(PartnerAllocation.day >= start, PartnerAllocation.day <= end)
         .order_by(PartnerAllocation.day, PartnerAllocation.asset_id, PartnerAllocation.partner_id))
    if partner_id is not None:
        q = q.where(PartnerAllocation.partner_id == partner_id)
    return list(db.scalars(q))


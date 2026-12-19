"""Accounting: recompute the daily device P&L and the partner allocations for a range of days."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import AuditCtx, Principal, require
from app.core.security import Permission
from app.db.session import DbSession
from app.schemas.partners import RecomputeIn, RecomputeOut
from app.services import accounting, distribution

router = APIRouter(prefix="/api", tags=["accounting"])
Manager = Annotated[Principal, Depends(require(Permission.MANAGE_PARTNERS))]
MAX_RANGE_DAYS = 400


def _range(start: date, end: date, today: date) -> None:
    if end < start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="end_before_start")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="range_too_long")
    if end > today:  # a day that hasn't come yet has no figures to work out
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="range_in_future")


@router.post("/accounting/recompute", response_model=RecomputeOut, response_model_by_alias=True)
def recompute(body: RecomputeIn, _: Manager, db: DbSession, ctx: AuditCtx) -> RecomputeOut:
    _range(body.start, body.end, accounting.business_today(db))
    summary = distribution.recompute_range(db, ctx, body.start, body.end)
    db.commit()
    return RecomputeOut(start=body.start, end=body.end, days=summary["days"],
                        device_days=summary["device_days"], unallocated=summary["unallocated"],
                        flags=summary["flags"])

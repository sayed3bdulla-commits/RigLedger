"""Dashboard summary and charts; mining vs rental comparison."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from app.api.deps import Principal, require
from app.core.security import Permission
from app.core.timeutil import utcnow
from app.db.session import DbSession
from app.models import Device
from app.services import (
    comparison,
    dashboard,
    earnings_page,
    exports,
    home,
    overview,
    reports,
)
from app.services.comparison import ComparisonError
from app.services.reports import ReportError

router = APIRouter(prefix="/api", tags=["dashboard"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]
Preset = Literal["today", "yesterday", "last_7_days", "last_30_days", "this_month",
                 "previous_month", "all"]


def _json(value: Any) -> Any:
    if is_dataclass(value):
        return _json(asdict(value))
    if isinstance(value, dict):
        return {k: _json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json(v) for v in value]
    return exports.plain(value)


@router.get("/dashboard/summary")
def summary(_: Viewer, db: DbSession) -> dict[str, Any]:
    return _json(dashboard.summary(db))


@router.get("/dashboard/charts")
def charts(_: Viewer, db: DbSession, preset: Preset | None = "last_30_days",
           start: Annotated[date | None, Query(alias="from")] = None,
           end: Annotated[date | None, Query(alias="to")] = None) -> dict[str, Any]:
    try:
        return _json(dashboard.charts(db, None if start and end else preset, start, end))
    except ReportError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


@router.get("/dashboard/home")
def home_view(_: Viewer, db: DbSession, kind: Literal["gpu", "asic"] = "gpu",
              days: int = 30) -> dict[str, Any]:
    """The dashboard's today strip, daily net per card chart and power now for one side."""
    if days not in home.WINDOWS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="days must be 7, 30 or 90")
    return exports.plain(home.view(db, kind, days, utcnow()))


@router.get("/overview")
def overview_page(principal: Viewer, db: DbSession, kind: Literal["gpu", "asic"] = "gpu"
                  ) -> dict[str, Any]:
    """The overview page for one side: the month, the capital left to recover and the whole time,
    the pace now, the last week, the machines and the projections (services/overview.py)."""
    return exports.plain(overview.overview(db, kind, principal.user, utcnow()))


@router.get("/earnings")
def earnings_view(_: Viewer, db: DbSession, kind: Literal["gpu", "asic"] = "gpu",
                  span: Annotated[str, Query(alias="range")] = "30",
                  devices: str | None = None) -> dict[str, Any]:
    """The earnings and machines page for one side over 7, 30, 90 or 365 days or from the side's
    first day ("all") (services/earnings_page.py); `devices`: comma-separated series keys of the
    machines to show (absent: all)."""
    try:
        chosen = earnings_page.parse_range(span)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    try:
        return exports.plain(earnings_page.earnings(
            db, kind, chosen, utcnow(), earnings_page.parse_devices(devices)))
    except earnings_page.UnknownDevice as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="unknown_device") from exc


class ComparisonIn(BaseModel):
    preset: Preset | None = "last_30_days"
    start: date | None = None
    end: date | None = None
    # e.g. {"medium": {"occupancy_percent": "60"}}; values are decimal strings
    scenarios: dict[str, dict[str, str]] | None = None


@router.post("/comparison/{device_id}")
def compare(device_id: int, body: ComparisonIn, _: Viewer, db: DbSession) -> dict[str, Any]:
    """POST because it carries editable assumptions; it computes only and stores nothing."""
    device = db.get(Device, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="device_not_found")
    try:
        first, last = reports.resolve_period(
            db, None if body.start and body.end else body.preset, body.start, body.end)
        return _json(comparison.compare_device(db, device, first, last, body.scenarios))
    except (ComparisonError, ReportError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except TypeError as exc:  # unknown assumption name
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="unknown assumption") from exc

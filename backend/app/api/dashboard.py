"""The dashboard, overview and earnings pages' data, and the JSON helper the API modules share."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import Principal, require
from app.core.security import Permission
from app.core.timeutil import utcnow
from app.db.session import DbSession
from app.services import (
    earnings_page,
    exports,
    home,
    overview,
)

router = APIRouter(prefix="/api", tags=["dashboard"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]


def _json(value: Any) -> Any:
    if is_dataclass(value):
        return _json(asdict(value))
    if isinstance(value, dict):
        return {k: _json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json(v) for v in value]
    return exports.plain(value)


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

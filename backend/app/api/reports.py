"""Reports: daily / monthly profit tables, day drill-down, exports."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.api.deps import Principal, require
from app.core.security import Permission
from app.core.timeutil import utcnow
from app.db.session import DbSession
from app.services import exports, home, reports
from app.services import settings as cfg
from app.services.reports import ReportError

router = APIRouter(prefix="/api/reports", tags=["reports"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]
Preset = Literal["today", "yesterday", "last_7_days", "last_30_days", "this_month",
                 "previous_month", "all"]
CONTENT_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}


def _report(db, preset: Preset | None, start: date | None, end: date | None,  # noqa: ANN001
            device_id: int | None, project_id: int | None, kind: str | None) -> dict[str, Any]:
    try:
        first, last = reports.resolve_period(db, preset, start, end)
    except ReportError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return reports.daily_rows(db, first, last, device_id, project_id, kind)


Filters = dict[str, Any]


def filters(preset: Preset | None = None, start: Annotated[date | None, Query(alias="from")] = None,
            end: Annotated[date | None, Query(alias="to")] = None,
            device_id: int | None = None, project_id: int | None = None,
            kind: Literal["gpu", "asic"] | None = None) -> Filters:
    return {"preset": preset, "start": start, "end": end, "device_id": device_id,
            "project_id": project_id, "kind": kind}


@router.get("/daily")
def daily(_: Viewer, db: DbSession, f: Annotated[Filters, Depends(filters)]) -> dict[str, Any]:
    """One row per accounting day in the range (days without results are flagged)."""
    return exports.plain(_report(db, **f))


@router.get("/monthly")
def monthly(_: Viewer, db: DbSession, f: Annotated[Filters, Depends(filters)]) -> dict[str, Any]:
    report = _report(db, **f)
    keys = ("from", "to", "device_id", "project_id", "partners", "by_project", "totals")
    return exports.plain({k: report[k] for k in keys}
                         | {"rows": reports.monthly_rows(report, f["preset"] == "all")})


@router.get("/all-time")
def all_time(_: Viewer, db: DbSession, kind: Literal["gpu", "asic"] = "gpu") -> dict[str, Any]:
    """From the start: the side's totals and each card's (or ASIC machine's) all-time figures."""
    return exports.plain(home.all_time(db, kind, utcnow()))


@router.get("/day/{day}")
def day(day: date, _: Viewer, db: DbSession,
        kind: Literal["gpu", "asic"] | None = None) -> dict[str, Any]:
    """Everything behind one day's numbers: per-device results with their `inputs`
    (records, fractions, rates, flags), partner allocations and expenses."""
    return exports.plain(reports.day_detail(db, day, kind))


@router.get("/daily/export")
def export(_: Viewer, db: DbSession, f: Annotated[Filters, Depends(filters)],
           format: Literal["csv", "xlsx", "pdf"] = "csv",  # noqa: A002
           lang: Literal["ar", "en"] = "en") -> Response:
    report = _report(db, **f)
    if format == "csv":
        body = exports.to_csv(report, lang)
    elif format == "xlsx":
        body = exports.to_xlsx(report, lang)
    else:
        try:
            body = exports.to_pdf(report, lang, cfg.accounting_config(db, utcnow()).rounding)
        except exports.ExportError as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    name = f"daily-report_{report['from']}_{report['to']}.{format}"
    return Response(body, media_type=CONTENT_TYPES[format],
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})

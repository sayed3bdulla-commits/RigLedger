"""The one-page view: project money, partner shares, wallets, rig history, electricity."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select

from app.api.dashboard import _json
from app.api.deps import AuditCtx, Principal, require
from app.core.security import Permission
from app.core.timeutil import utcnow
from app.db.session import DbSession
from app.models import (
    AppSetting,
    DailyDevicePnl,
    Device,
    FxRate,
    PlatformSnapshot,
    Project,
    RevenueRecord,
    TelemetryReading,
    WalletSale,
)
from app.models.common import RevenueNature, RevenueSource, RevenueStream
from app.schemas.types import LocalOrUsd
from app.services import (
    accounting,
    audit,
    distribution,
    local_currency,
    machines,
    project,
    sync,
    wallet_sales,
    wallet_shares,
)
from app.services import electricity as electricity_service
from app.services import settings as cfg_service
from app.services.ownership import OwnershipError

router = APIRouter(prefix="/api", tags=["project"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]
Editor = Annotated[Principal, Depends(require(Permission.EDIT_OPERATIONS))]
Manager = Annotated[Principal, Depends(require(Permission.MANAGE_PARTNERS))]
Money = Annotated[Decimal, Field(ge=0, max_digits=20, decimal_places=8)]
HISTORY_POINTS = 96
COPIED_RATE_FIELDS = (
    "rental_price",
    "rental_price_currency",
    "rental_price_period",
    "rental_fee_percent",
    "mining_coin",
    "mining_algorithm",
    "target_hashrate",
    "target_hashrate_unit",
    "mining_fee_percent",
    "mining_recognition",
    "power_w_mining",
    "power_w_rental",
    "power_w_idle",
    "revenue_net_of_electricity",
)


Kind = Literal["gpu", "asic"]


@router.get("/projects")
def overview(_: Viewer, db: DbSession, kind: Kind = "gpu", archived: bool = False
             ) -> dict[str, Any]:
    """The capital list; with `archived=1` the archived projects (and deleted ones still owed
    on) instead."""
    return _json(project.archived(db, kind) if archived else project.overview(db, kind))


class PartnerShareIn(BaseModel):
    partner_id: int | None = None
    name: str = Field(min_length=1, max_length=128)
    amount_usd: Money


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    # Any number of partners and machines; the bounds only stop an absurd request.
    partners: list[PartnerShareIn] = Field(min_length=1, max_length=1000)
    device_ids: list[int] = Field(default_factory=list, max_length=10_000)
    card_ids: list[int] = Field(default_factory=list, max_length=10_000)
    kind: Kind = "gpu"


def _save(db, ctx, row: Project | None, body: ProjectIn) -> dict[str, Any]:  # noqa: ANN001
    rows = [p.model_dump() for p in body.partners]
    try:
        project.save_project(
            db, ctx, row, body.name, rows, body.device_ids, body.card_ids, body.kind
        )
    except (OwnershipError, project.ProjectError) as exc:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
    return _json(project.overview(db, row.kind if row else body.kind))


def _project_or_404(db, project_id: int) -> Project:  # noqa: ANN001
    row = db.get(Project, project_id)
    if row is None or row.archived_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="project_not_found")
    return row


@router.post("/projects")
def create_project(body: ProjectIn, _: Manager, db: DbSession, ctx: AuditCtx) -> dict[str, Any]:
    return _save(db, ctx, None, body)


@router.put("/projects/{project_id}")
def update_project(
    project_id: int, body: ProjectIn, _: Manager, db: DbSession, ctx: AuditCtx
) -> dict[str, Any]:
    return _save(db, ctx, _project_or_404(db, project_id), body)


def _any_project_or_404(db, project_id: int) -> Project:  # noqa: ANN001
    """Archived or deleted ones too (the archive, restore and delete buttons)."""
    row = db.get(Project, project_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="project_not_found")
    return row


def _refused(exc: project.ProjectError) -> HTTPException:
    """project_archived, project_not_archived, project_deleted, project_archived_before: 409."""
    return HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))


@router.post("/projects/{project_id}/archive")
def archive_project(project_id: int, _: Manager, db: DbSession, ctx: AuditCtx
                    ) -> dict[str, Any]:
    """«أرشفة»: out of every current figure from today, its money kept, restorable
    (services/project.py, `archive`)."""
    row = _any_project_or_404(db, project_id)
    try:
        project.archive(db, ctx, row)
    except project.ProjectError as exc:
        db.rollback()
        raise _refused(exc) from exc
    db.commit()
    return {**_json(project.overview(db, row.kind)), "project_id": project_id,
            "state": "archived"}


@router.post("/projects/{project_id}/restore")
def restore_project(project_id: int, _: Manager, db: DbSession, ctx: AuditCtx
                    ) -> dict[str, Any]:
    row = _any_project_or_404(db, project_id)
    try:
        project.restore(db, ctx, row)
    except project.ProjectError as exc:
        db.rollback()
        raise _refused(exc) from exc
    db.commit()
    return {**_json(project.overview(db, row.kind)), "project_id": project_id,
            "state": "active"}


@router.delete("/projects/{project_id}")
def delete_project(project_id: int, _: Manager, db: DbSession, ctx: AuditCtx) -> dict[str, Any]:
    """«حذف نهائي» (with the action password, as every change): "deleted" when it had nothing on
    the books (gone), "marked" when it is kept, marked deleted, while money is owed on it
    (services/project.py, `delete_project`)."""
    row = _any_project_or_404(db, project_id)
    kind = row.kind
    try:
        done = project.delete_project(db, ctx, row)
    except project.ProjectError as exc:
        db.rollback()
        raise _refused(exc) from exc
    db.commit()
    return {**_json(project.overview(db, kind)), "project_id": project_id, "removed": done}


class MoveIn(BaseModel):
    device_id: int
    from_day: date


@router.post("/projects/{project_id}/move-device")
def move_device(
    project_id: int, body: MoveIn, _: Manager, db: DbSession, ctx: AuditCtx
) -> dict[str, Any]:
    """The machine works for this project from `from_day`; what it earned before stays put."""
    row = _project_or_404(db, project_id)
    device = db.get(Device, body.device_id)
    if device is None or device.archived_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="device_not_found")
    try:
        project.move_device(db, ctx, device, row, body.from_day)
    except (OwnershipError, project.ProjectError) as exc:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
    return _json(project.overview(db, row.kind))


@router.get("/wallets")
def wallets(_: Viewer, db: DbSession, kind: Literal["gpu", "asic"] | None = None
            ) -> dict[str, Any]:
    """Balances as last read, each worth how many dollars at the latest price."""
    snap = db.scalars(
        select(PlatformSnapshot)
        .where(PlatformSnapshot.endpoint == "wallets")
        .order_by(desc(PlatformSnapshot.captured_at))
        .limit(1)
    ).first()
    rows, total = [], Decimal(0)
    balances = sync._wallet_balances(snap.payload) if snap else {}  # noqa: SLF001
    for code, balance in balances.items():
        rate, as_of = cfg_service.latest_usd_rate(db, code)
        usd = balance * rate if rate is not None else None
        total += usd or 0
        rows.append(
            {"currency": code, "balance": balance, "usd_rate": rate, "rate_at": as_of, "usd": usd}
        )
    credits = db.scalars(
        select(RevenueRecord)
        .where(
            RevenueRecord.stream == RevenueStream.RENTAL,
            RevenueRecord.nature == RevenueNature.ACTUAL,
            RevenueRecord.source == RevenueSource.PLATFORM_REPORTED,
        )
        .order_by(desc(RevenueRecord.period_end))
        .limit(50)
    ).all()
    pos = wallet_sales.position(db)  # the sales and the holdings read the same position
    return _json(
        {
            "read_at": snap.captured_at if snap else None,
            "wallets": rows,
            "total_usd": total,
            "shares": wallet_shares.wallet_shares(db, balances),
            "sales": wallet_sales.overview(db, balances, pos),
            "holdings": wallet_sales.holdings(db, pos, kind),
            "credits": [
                {
                    "id": c.id,
                    "at": c.period_end,
                    "amount": c.net_amount,
                    "currency": c.currency,
                    "usd": c.usd_net_amount,
                    "excluded": c.superseded_by_id is not None,
                }
                for c in credits
            ],
        }
    )


SaleCurrency = LocalOrUsd
SaleAmount = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=3)]


def _sale_refused(exc: wallet_sales.SaleError) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


class SaleAmountIn(BaseModel):
    amount: SaleAmount
    currency: SaleCurrency = "USD"


@router.post("/wallets/sales/{sale_id}/amount")
def set_sale_amount(
    sale_id: int, body: SaleAmountIn, _: Manager, db: DbSession, ctx: AuditCtx
) -> dict[str, str]:
    """What a sale really brought: the panel's entry at the market price, or an earlier one."""
    sale = db.get(WalletSale, sale_id)
    if sale is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="sale_not_found")
    try:
        wallet_sales.set_amount(db, ctx, sale, body.amount, body.currency)
    except wallet_sales.SaleError as exc:
        db.rollback()
        raise _sale_refused(exc) from exc
    db.commit()
    return {"status": "ok"}


class CoinSaleIn(BaseModel):
    kind: Literal["gpu", "asic"]
    coin: str = Field(min_length=2, max_length=16)
    units: Annotated[Decimal, Field(gt=0, max_digits=38, decimal_places=18)]
    amount: SaleAmount
    currency: SaleCurrency = "USD"
    sold_on: date | None = None


@router.post("/wallets/sales/coins", status_code=status.HTTP_201_CREATED)
def record_coin_sale(body: CoinSaleIn, _: Manager, db: DbSession, ctx: AuditCtx
                     ) -> dict[str, Any]:
    """A sale of coins held outside the Clore wallet (Pearl, BCH): how many, and what they
    brought."""
    try:
        sale = wallet_sales.record_units(db, ctx, body.kind, body.coin, body.units, body.amount,
                                         body.currency, body.sold_on)
    except wallet_sales.SaleError as exc:
        db.rollback()
        raise _sale_refused(exc) from exc
    db.commit()
    return {"id": sale.id}


class SaleUndoIn(BaseModel):
    reason: str = Field(default="", max_length=500)


@router.post("/wallets/sales/{sale_id}/undo")
def undo_sale(
    sale_id: int, body: SaleUndoIn, _: Manager, db: DbSession, ctx: AuditCtx
) -> dict[str, str]:
    sale = db.get(WalletSale, sale_id)
    if sale is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="sale_not_found")
    try:
        wallet_sales.undo(db, ctx, sale, body.reason)
    except wallet_sales.SaleError as exc:
        db.rollback()
        raise _sale_refused(exc) from exc
    db.commit()
    return {"status": "ok"}


@router.get("/monitoring/{device_id}/history")
def rig_history(
    device_id: int, _: Viewer, db: DbSession, hours: Annotated[int, Query(ge=1, le=168)] = 24
) -> dict[str, Any]:
    """Averages per time slot for each card, so a day of minutes stays light."""
    if db.get(Device, device_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="device_not_found")
    since = utcnow() - timedelta(hours=hours)
    bucket_s = max(60, hours * 3600 // HISTORY_POINTS)
    slot = func.to_timestamp(
        func.floor(func.extract("epoch", TelemetryReading.measured_at) / bucket_s) * bucket_s
    )
    rows = db.execute(
        select(
            TelemetryReading.gpu_index,
            slot,
            func.avg(TelemetryReading.gpu_temp_c),
            func.avg(TelemetryReading.power_w),
            func.avg(TelemetryReading.utilization_percent),
        )
        .where(TelemetryReading.device_id == device_id, TelemetryReading.measured_at >= since)
        .group_by(TelemetryReading.gpu_index, slot)
        .order_by(slot)
    ).all()
    return _json(
        {
            "points": [
                {
                    "gpu": g,
                    "at": t,
                    "temp_c": float(a) if a is not None else None,
                    "power_w": float(p) if p is not None else None,
                    "util": float(u) if u is not None else None,
                }
                for g, t, a, p, u in rows
            ]
        }
    )


def _overhead(db) -> Decimal:  # noqa: ANN001
    try:
        return Decimal(str(cfg_service.setting_at(db, "system_overhead_watts", utcnow())))
    except KeyError:
        return Decimal(0)


def _energy(rows: list[DailyDevicePnl]) -> dict[str, Decimal]:
    estimated = sum((r.energy_kwh_estimated for r in rows), Decimal(0))
    measured = sum((r.energy_kwh_measured for r in rows), Decimal(0))
    return {
        "kwh": measured + estimated,
        "kwh_estimated": estimated,
        "cost_usd": sum((r.electricity_cost for r in rows), Decimal(0)),
    }


def _periods(rows: list[DailyDevicePnl], today: date) -> dict[str, Any]:
    """Today so far, yesterday, this month, and the average of the finished days that have any use:
    a day before the first reading says nothing about what the machine draws."""
    finished: dict[date, Decimal] = defaultdict(Decimal)
    for r in rows:
        kwh = r.energy_kwh_measured + r.energy_kwh_estimated
        if kwh > 0 and today - timedelta(days=30) <= r.day < today:
            finished[r.day] += kwh
    # The first day with any use is only part of a day, unless there's nothing else to go on.
    if len(finished) > 1:
        del finished[min(finished)]
    yesterday = today - timedelta(days=1)
    return {
        "today": _energy([r for r in rows if r.day == today]),
        "yesterday": _energy([r for r in rows if r.day == yesterday]),
        "this_month": _energy([r for r in rows if r.day >= today.replace(day=1)]),
        "avg_kwh_per_day": sum(finished.values(), Decimal(0)) / len(finished) if finished else None,
    }


def _use_history(
    db,
    devices: set[int],
    now_w: dict[int, Decimal],
    today: date,  # noqa: ANN001
) -> dict[str, Any]:
    since = (today.replace(day=1) - timedelta(days=334)).replace(day=1)
    rows = db.scalars(
        select(DailyDevicePnl).where(
            DailyDevicePnl.day >= since,
            DailyDevicePnl.device_id.in_(devices or [-1]),
        )
    ).all()
    used = [r for r in rows if r.energy_kwh_measured + r.energy_kwh_estimated > 0]
    each_day: dict[date, list[DailyDevicePnl]] = defaultdict(list)
    each_month: dict[str, list[DailyDevicePnl]] = defaultdict(list)
    for r in used:
        each_day[r.day].append(r)
        each_month[r.day.isoformat()[:7]].append(r)
    first_reading = dict(
        db.execute(
            select(TelemetryReading.device_id, func.min(TelemetryReading.measured_at))
            .where(
                TelemetryReading.device_id.in_(devices or [-1]),
                TelemetryReading.power_w.is_not(None),
                TelemetryReading.power_w > 0,
            )
            .group_by(TelemetryReading.device_id)
        )
        .all()
    )
    machines_out = []
    for device in db.scalars(
        select(Device)
        .where(Device.id.in_(devices or [-1]), Device.archived_at.is_(None))
        .order_by(Device.name)
    ):
        own = [r for r in rows if r.device_id == device.id]
        now_row = next((r for r in own if r.day == today), None)
        machines_out.append(
            {
                "id": device.id,
                "name": device.name,
                "now_w": now_w.get(device.id),
                **_periods(own, today),
                "measured_hours_today": (
                    (now_row.inputs or {}).get("electricity", {}).get("measured_hours")
                    if now_row
                    else None
                ),
                "first_reading_at": first_reading.get(device.id),
            }
        )
    return {
        **_periods(rows, today),
        "machines": machines_out,
        "recent_days": [
            {"day": d, **_energy(each_day[d])} for d in sorted(each_day, reverse=True)[:31]
        ],
        "months": [
            {"month": m, **_energy(each_month[m])} for m in sorted(each_month, reverse=True)
        ],
    }


@router.get("/electricity/summary")
def electricity(
    _: Viewer, db: DbSession, month: str | None = None, kind: Kind = "gpu"
) -> dict[str, Any]:
    """Use and cost for today, yesterday, each day and each month, in total and for each machine,
    plus what is drawn right now. One side of the panel only."""
    try:
        first = date.fromisoformat(f"{month}-01") if month else None
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="bad month") from exc
    return _json(electricity_summary(db, kind, first))


@router.get("/electricity/overview")
def electricity_overview(_: Viewer, db: DbSession, kind: Kind = "gpu", days: str = "30"
                         ) -> dict[str, Any]:
    """The electricity page: the strip, the daily use per machine, each machine's month against
    its income, and each project's bill. Built from the summary above, the machines' daily rows
    and the partners page's electricity statement, so its figures are theirs."""
    window: int | str = days if days == electricity_service.ALL else (
        int(days) if days.isdigit() else -1)
    if window != electricity_service.ALL and window not in electricity_service.WINDOWS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="days must be 1, 7, 30, 90 or all")
    summary = electricity_summary(db, kind)
    return _json(electricity_service.overview(db, kind, window, summary))


def electricity_summary(db, kind: str, first: date | None = None) -> dict[str, Any]:  # noqa: ANN001
    """The summary's figures, unserialised: `first` is the first day of the month whose days are
    listed (this month when None)."""
    today = accounting.business_today(db)
    first = first or today.replace(day=1)
    last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    devices = distribution.kind_device_ids(db, kind)
    rows = db.execute(
        select(
            DailyDevicePnl.day,
            func.sum(DailyDevicePnl.energy_kwh_measured),
            func.sum(DailyDevicePnl.energy_kwh_estimated),
            func.sum(DailyDevicePnl.electricity_cost),
        )
        .where(
            DailyDevicePnl.day >= first,
            DailyDevicePnl.day <= last,
            DailyDevicePnl.device_id.in_(devices or [-1]),
        )
        .group_by(DailyDevicePnl.day)
        .order_by(DailyDevicePnl.day)
    ).all()
    days = [{"day": d, "kwh_measured": m, "kwh_estimated": e, "cost_usd": c} for d, m, e, c in rows]
    tariff = cfg_service.tariff_on(db, today, kind)
    overhead = _overhead(db)
    recent = utcnow() - timedelta(minutes=5)
    latest = db.execute(
        select(
            TelemetryReading.device_id,
            TelemetryReading.gpu_index,
            func.max(TelemetryReading.measured_at),
        )
        .where(
            TelemetryReading.measured_at >= recent,
            TelemetryReading.device_id.in_(devices or [-1]),
        )
        .group_by(TelemetryReading.device_id, TelemetryReading.gpu_index)
    ).all()
    by_device: dict[int, Decimal] = defaultdict(Decimal)
    reporting: set[int] = set()
    for device_id, gpu, at in latest:
        power = db.scalar(
            select(TelemetryReading.power_w).where(
                TelemetryReading.device_id == device_id,
                TelemetryReading.gpu_index == gpu,
                TelemetryReading.measured_at == at,
            )
        )
        by_device[device_id] += power or 0
        if power:
            reporting.add(device_id)
    for device_id in {d for d, _g, _a in latest}:
        # A machine that answers but doesn't report its power counts at the watts entered for it.
        if device_id not in reporting:
            by_device[device_id] += machines.rated_power(db, device_id) or 0
        # An ASIC reports what the whole machine draws; only graphics cards need the rest added.
        if kind == "gpu":
            by_device[device_id] += overhead
    now_w = sum(by_device.values(), Decimal(0)) if latest else None
    per_month = None
    if now_w is not None and tariff is not None:
        per_month = now_w / 1000 * 24 * 30 * tariff.usd_per_kwh
    local = local_currency.usd_per_unit(db)
    return (
        {
            "month": first.isoformat()[:7],
            "days": days,
            "kwh_measured": sum((d["kwh_measured"] for d in days), Decimal(0)),
            "kwh_estimated": sum((d["kwh_estimated"] for d in days), Decimal(0)),
            "cost_usd": sum((d["cost_usd"] for d in days), Decimal(0)),
            **_use_history(db, devices, by_device, today),
            "projected_month_kwh": now_w / 1000 * 24 * 30 if now_w is not None else None,
            "tariff_usd_per_kwh": tariff.usd_per_kwh if tariff else None,
            "local_usd": local,
            "now_w": now_w,
            "projected_month_usd": per_month,
            "overhead_w": overhead,
        }
    )


class OverheadIn(BaseModel):
    watts: int = Field(ge=0, le=20000)


@router.put("/electricity/overhead")
def set_overhead(
    body: OverheadIn, principal: Editor, db: DbSession, ctx: AuditCtx
) -> dict[str, str]:
    """What the rest of the machine draws besides the cards (the sensors see only the cards)."""
    now = datetime.now(UTC)
    db.add(
        AppSetting(
            key="system_overhead_watts",
            value=body.watts,
            effective_from=now,
            reason="Set on the electricity page",
            created_by=principal.user.id,
        )
    )
    audit.record(db, ctx, "update", "setting", "system_overhead_watts", None, {"value": body.watts})
    db.flush()
    distribution.refresh_from(db, ctx, now.date(), 0)
    db.commit()
    return {"status": "ok"}


@router.get("/fx/latest")
def fx_latest(_: Viewer, db: DbSession) -> list[dict[str, Any]]:
    """One line per currency: what the settings page shows instead of every stored rate."""
    bases = db.scalars(select(FxRate.base).where(FxRate.quote == "USD").distinct()).all()
    out = []
    for base in sorted(bases):
        fx = cfg_service.fx_rate_at(db, base, "USD", utcnow())
        if fx:
            out.append({"base": base, "rate": fx.rate, "as_of": fx.as_of, "source": fx.source})
    return _json(out)

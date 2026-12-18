"""Reference & operating data: GPU catalog, reference hashrates, electricity tariffs,
expenses, FX rates and versioned application settings."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from app.api.deps import AuditCtx, Principal, require
from app.core.config import get_settings
from app.core.security import Permission
from app.db.session import DbSession
from app.models import AppSetting, ElectricityTariff, Expense, FxRate, GpuModel, ReferenceHashrate
from app.schemas.operations import (
    ExpenseIn,
    ExpenseOut,
    FxRateIn,
    FxRateOut,
    GpuModelIn,
    GpuModelOut,
    GpuModelUpdateIn,
    ReasonIn,
    ReferenceHashrateIn,
    ReferenceHashrateOut,
    SettingIn,
    SettingVersionOut,
    TariffChangeIn,
    TariffIn,
    TariffOut,
)
from app.services import audit, distribution, sync
from app.services import catalog as svc
from app.services import settings as cfg_settings
from app.services.catalog import CatalogError

router = APIRouter(prefix="/api", tags=["catalog"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]
Editor = Annotated[Principal, Depends(require(Permission.EDIT_OPERATIONS))]
Admin = Annotated[Principal, Depends(require(Permission.ADMIN))]


def _bad(exc: Exception) -> HTTPException:
    if "already" in str(exc):
        return HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


def _get(db, model, obj_id: int):  # noqa: ANN001, ANN202
    obj = db.get(model, obj_id)
    if obj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return obj


# ---------------------------------------------------------------- GPU catalog


@router.get("/gpu-models", response_model=list[GpuModelOut])
def gpu_models(_: Viewer, db: DbSession) -> list[GpuModel]:
    return list(db.scalars(select(GpuModel).order_by(GpuModel.manufacturer, GpuModel.model_name,
                                                     GpuModel.vram_gb)))


@router.post("/gpu-models", response_model=GpuModelOut, status_code=201)
def create_gpu_model(body: GpuModelIn, _: Editor, db: DbSession, ctx: AuditCtx) -> GpuModel:
    try:
        model = svc.create_gpu_model(db, ctx, **body.model_dump())
    except CatalogError as exc:
        raise _bad(exc) from exc
    db.commit()
    return model


@router.patch("/gpu-models/{model_id}", response_model=GpuModelOut)
def update_gpu_model(model_id: int, body: GpuModelUpdateIn, _: Editor, db: DbSession,
                     ctx: AuditCtx) -> GpuModel:
    model = svc.update_gpu_model(db, ctx, _get(db, GpuModel, model_id),
                                 **body.model_dump(exclude_unset=True))
    db.commit()
    return model


@router.get("/reference-hashrates", response_model=list[ReferenceHashrateOut])
def reference_hashrates(_: Viewer, db: DbSession, gpu_model_id: int | None = None
                        ) -> list[ReferenceHashrate]:
    q = select(ReferenceHashrate).order_by(ReferenceHashrate.algorithm,
                                           ReferenceHashrate.source_date.desc())
    if gpu_model_id is not None:
        q = q.where(ReferenceHashrate.gpu_model_id == gpu_model_id)
    return list(db.scalars(q))


@router.post("/reference-hashrates", response_model=ReferenceHashrateOut, status_code=201)
def create_reference_hashrate(body: ReferenceHashrateIn, _: Editor, db: DbSession,
                              ctx: AuditCtx) -> ReferenceHashrate:
    if body.gpu_model_id is not None:
        _get(db, GpuModel, body.gpu_model_id)
    try:
        row = svc.create_reference_hashrate(db, ctx, **body.model_dump())
    except CatalogError as exc:
        raise _bad(exc) from exc
    db.commit()
    return row


# ---------------------------------------------------------------- tariffs & expenses


@router.get("/tariffs", response_model=list[TariffOut])
def tariffs(_: Viewer, db: DbSession) -> list[ElectricityTariff]:
    q = select(ElectricityTariff).order_by(ElectricityTariff.effective_from.desc())
    return list(db.scalars(q))


@router.post("/tariffs", response_model=TariffOut, status_code=201)
def create_tariff(body: TariffIn, _: Editor, db: DbSession, ctx: AuditCtx) -> ElectricityTariff:
    try:
        row = svc.create_tariff(db, ctx, **body.model_dump())
    except CatalogError as exc:
        raise _bad(exc) from exc
    distribution.refresh_from(db, ctx, row.effective_from)
    db.commit()
    return row


@router.put("/tariffs/{tariff_id}", response_model=TariffOut)
def change_tariff(tariff_id: int, body: TariffChangeIn, _: Editor, db: DbSession,
                  ctx: AuditCtx) -> ElectricityTariff:
    """Its price corrected from the page it is shown on (the owner, 2026-12-13): every day from
    its date is worked out again with it."""
    row = db.get(ElectricityTariff, tariff_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="tariff_not_found")
    before = audit.snapshot(row)
    row.usd_per_kwh = body.usd_per_kwh
    if body.notes is not None:
        row.notes = body.notes or None
    db.flush()
    audit.record(db, ctx, "update", "electricity_tariff", row.id, before, audit.snapshot(row))
    distribution.refresh_from(db, ctx, row.effective_from, 3660)
    db.commit()
    return row


@router.delete("/tariffs/{tariff_id}", status_code=204)
def delete_tariff(tariff_id: int, _: Editor, db: DbSession, ctx: AuditCtx) -> None:
    """For a price entered by mistake. Everything from that date is worked out again without it."""
    row = db.get(ElectricityTariff, tariff_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="tariff_not_found")
    start = row.effective_from
    audit.record(db, ctx, "delete", "electricity_tariff", row.id, audit.snapshot(row), None)
    db.delete(row)
    db.flush()
    distribution.refresh_from(db, ctx, start, 3660)
    db.commit()


@router.get("/expenses", response_model=list[ExpenseOut])
def expenses(_: Viewer, db: DbSession, start: Annotated[date | None, Query(alias="from")] = None,
             end: Annotated[date | None, Query(alias="to")] = None,
             device_id: int | None = None) -> list[Expense]:
    q = select(Expense).order_by(Expense.incurred_on.desc(), Expense.id.desc())
    if start:
        q = q.where(Expense.incurred_on >= start)
    if end:
        q = q.where(Expense.incurred_on <= end)
    if device_id is not None:
        q = q.where(Expense.device_id == device_id)
    return list(db.scalars(q.limit(1000)))


@router.post("/expenses", response_model=ExpenseOut, status_code=201)
def create_expense(body: ExpenseIn, _: Editor, db: DbSession, ctx: AuditCtx) -> Expense:
    try:
        row = svc.create_expense(db, ctx, **body.model_dump())
    except CatalogError as exc:
        raise _bad(exc) from exc
    distribution.refresh_from(db, ctx, row.incurred_on)
    db.commit()
    return row


@router.post("/expenses/{expense_id}/void", response_model=ExpenseOut)
def void_expense(expense_id: int, body: ReasonIn, _: Editor, db: DbSession,
                 ctx: AuditCtx) -> Expense:
    try:
        row = svc.void_expense(db, ctx, _get(db, Expense, expense_id), body.reason)
    except CatalogError as exc:
        raise _bad(exc) from exc
    distribution.refresh_from(db, ctx, row.incurred_on)
    db.commit()
    return row


# ---------------------------------------------------------------- FX & settings


@router.get("/fx-rates", response_model=list[FxRateOut])
def fx_rates(_: Viewer, db: DbSession, base: str | None = None) -> list[FxRate]:
    q = select(FxRate).order_by(FxRate.as_of.desc())
    if base:
        q = q.where(FxRate.base == base.upper())
    return list(db.scalars(q.limit(500)))


@router.post("/fx-rates", response_model=FxRateOut, status_code=201)
def create_fx_rate(body: FxRateIn, _: Admin, db: DbSession, ctx: AuditCtx) -> FxRate:
    try:
        row = svc.create_fx_rate(db, ctx, **body.model_dump())
    except CatalogError as exc:
        raise _bad(exc) from exc
    db.commit()
    return row


@router.get("/settings")
def settings(_: Viewer, db: DbSession) -> dict[str, Any]:
    # The local currency's names come from the server's configuration, not the database.
    # `collection` is read-only: the automatic reading pass, as last seen.
    offline = cfg_settings.OFFLINE_MINUTES_KEY
    return {
        offline: cfg_settings.OFFLINE_MINUTES_DEFAULT,  # until migration 0043 has stored it
        **svc.current_settings(db),
        "local_currency": get_settings().local_currency_names,
        "collection": sync.collection(db),
    }


@router.get("/settings/history", response_model=list[SettingVersionOut])
def settings_history(_: Admin, db: DbSession) -> list[AppSetting]:
    return list(db.scalars(select(AppSetting).order_by(AppSetting.key,
                                                       AppSetting.effective_from.desc())))


@router.put("/settings/{key}", response_model=SettingVersionOut)
def set_setting(key: str, body: SettingIn, _: Admin, db: DbSession, ctx: AuditCtx) -> AppSetting:
    try:
        row = svc.set_setting(db, ctx, key, body.value, body.reason, body.effective_from)
    except CatalogError as exc:
        raise _bad(exc) from exc
    db.commit()
    return row

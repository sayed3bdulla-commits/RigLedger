"""Reference & operating data: GPU catalog, reference hashrates, electricity tariffs,
expenses, FX rates and versioned application settings."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import AuditCtx, Principal, require
from app.core.security import Permission
from app.db.session import DbSession
from app.models import AppSetting, ElectricityTariff, Expense, FxRate
from app.schemas.operations import (
    ExpenseIn,
    ExpenseOut,
    FxRateIn,
    FxRateOut,
    ReasonIn,
    SettingIn,
    SettingVersionOut,
    TariffChangeIn,
    TariffIn,
    TariffOut,
)
from app.services import audit, distribution, local_currency, sync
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
    try:
        svc.change_tariff(db, ctx, row, **body.model_dump())
    except CatalogError as exc:
        raise _bad(exc) from exc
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
        q = q.where(FxRate.base == local_currency.normalize(base))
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
    # `local_currency` is the install's own currency with its rate (services/local_currency.py).
    # `collection` is read-only: the automatic reading pass, as last seen.
    offline = cfg_settings.OFFLINE_MINUTES_KEY
    stored = svc.current_settings(db)
    stored.pop(local_currency.AUTO_KEY, None)  # inside `local_currency`
    return {
        offline: cfg_settings.OFFLINE_MINUTES_DEFAULT,  # until migration 0043 has stored it
        **stored,
        "local_currency": local_currency.view(db),
        "collection": sync.collection(db),
    }


@router.get("/settings/history", response_model=list[SettingVersionOut])
def settings_history(_: Admin, db: DbSession) -> list[AppSetting]:
    return list(db.scalars(select(AppSetting).order_by(AppSetting.key,
                                                       AppSetting.effective_from.desc())))


class LocalCurrencyIn(BaseModel):
    """Checked by `local_currency.validate`, so every refusal is `bad_currency`."""

    code: Any = None
    name_en: Any = None
    name_ar: Any = None
    symbol_en: Any = None
    symbol_ar: Any = None
    decimals: Any = None
    subunit_en: Any = None
    subunit_ar: Any = None


class LocalRateIn(BaseModel):
    usd_per_unit: Any = None  # more than zero: checked by `local_currency.set_rate`
    applies_from: date | None = None  # None: from now


class AutoRateIn(BaseModel):
    value: bool


def _currency_refused(exc: local_currency.CurrencyError) -> JSONResponse:
    """{"detail": "bad_currency" | "currency_in_use", "message", "count"?}: the code as `detail`,
    as every other refusal, with the stored rows' count when it is in use."""
    body: dict[str, Any] = {"detail": exc.code, "message": str(exc)}
    if exc.code == "currency_in_use":
        body["count"] = exc.count
        return JSONResponse(body, status_code=status.HTTP_409_CONFLICT)
    return JSONResponse(body, status_code=status.HTTP_422_UNPROCESSABLE_CONTENT)


@router.put("/settings/local_currency", response_model=None)
def set_local_currency(body: LocalCurrencyIn, _: Admin, db: DbSession,
                       ctx: AuditCtx) -> dict[str, Any] | JSONResponse:
    """The install's own currency. Its code and decimals are locked once anything is stored in
    it; names, signs and sub-unit names can always change. Answers the new `local_currency`."""
    try:
        local_currency.set_currency(db, ctx, body.model_dump())
    except local_currency.CurrencyError as exc:
        db.rollback()
        return _currency_refused(exc)
    db.commit()
    return local_currency.view(db)


@router.put("/settings/local_currency/rate", response_model=None)
def set_local_rate(body: LocalRateIn, _: Admin, db: DbSession,
                   ctx: AuditCtx) -> dict[str, Any] | JSONResponse:
    """USD for one unit of the local currency, from now or from the start of `applies_from`;
    the days from then on are worked out again (local prices follow the rate day by day)."""
    try:
        row = local_currency.set_rate(db, ctx, body.usd_per_unit,
                                      applies_from=body.applies_from)
    except (local_currency.CurrencyError, CatalogError) as exc:
        db.rollback()
        if isinstance(exc, CatalogError):
            exc = local_currency.CurrencyError("bad_currency", str(exc))
        return _currency_refused(exc)
    _rework_from(db, ctx, body.applies_from or row.as_of.date())
    db.commit()
    return local_currency.view(db)


def _rework_from(db: DbSession, ctx: AuditCtx, day: date) -> None:
    """The stored days from `day` (no earlier than the books' first day) worked out again."""
    from sqlalchemy import func

    from app.models import DailyDevicePnl

    first = db.scalar(select(func.min(DailyDevicePnl.day)))
    if first is None:
        return  # nothing is on the books yet
    distribution.refresh_from(db, ctx, max(day, first), 3660)


@router.delete("/settings/local_currency/rate/{rate_id}", response_model=None)
def delete_local_rate(rate_id: int, _: Admin, db: DbSession,
                      ctx: AuditCtx) -> dict[str, Any] | JSONResponse:
    """A rate entered by mistake (or the seed's fixed peg) goes; the days it stood for are worked
    out again with the rate before (or after) it."""
    try:
        day = local_currency.delete_rate(db, ctx, rate_id)
    except local_currency.CurrencyError as exc:
        db.rollback()
        if exc.code == "rate_not_found":
            return JSONResponse({"detail": exc.code}, status_code=status.HTTP_404_NOT_FOUND)
        if exc.code == "rate_in_use":
            return JSONResponse({"detail": exc.code, "message": str(exc)},
                                status_code=status.HTTP_409_CONFLICT)
        return _currency_refused(exc)
    _rework_from(db, ctx, day)
    db.commit()
    return local_currency.view(db)


@router.put("/settings/local_currency/auto_rate")
def set_local_auto_rate(body: AutoRateIn, _: Admin, db: DbSession,
                        ctx: AuditCtx) -> dict[str, Any]:
    """The rate read once a day by itself (open.er-api.com), or only entered by hand."""
    local_currency.set_auto_rate(db, ctx, body.value)
    db.commit()
    return local_currency.view(db)


@router.put("/settings/{key}", response_model=SettingVersionOut)
def set_setting(key: str, body: SettingIn, _: Admin, db: DbSession, ctx: AuditCtx) -> AppSetting:
    try:
        row = svc.set_setting(db, ctx, key, body.value, body.reason, body.effective_from)
    except CatalogError as exc:
        raise _bad(exc) from exc
    if row.reason == svc.FROM_THE_START:  # the books' days are drawn anew: work them all out
        from app.core.timeutil import utcnow
        from app.services import salad

        if salad.account(db) is not None:
            salad.respread(db, row.effective_from, utcnow())
        _rework_from(db, ctx, date(2000, 1, 1))
    db.commit()
    return row

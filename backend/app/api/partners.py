"""Partners, assets, contributions, ownership versions, partner transactions, balances."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from app.api.deps import AuditCtx, Principal, require
from app.core.security import Permission
from app.core.timeutil import accounting_day_bounds, utcnow
from app.db.session import DbSession
from app.models import (
    Asset,
    Contribution,
    ElectricityBill,
    ElectricityPayment,
    Partner,
    PartnerTransaction,
    Project,
)
from app.schemas.partners import (
    AssetIn,
    AssetOut,
    BalanceOut,
    ContributionIn,
    ContributionOut,
    ContributionPreviewOut,
    ElectricityPaymentIn,
    OwnershipIn,
    OwnershipVersionOut,
    PartnerIn,
    PartnerOut,
    PartnerUpdateIn,
    SettleIn,
    ShareOut,
    TransactionIn,
    TransactionOut,
    VoidIn,
)
from app.services import (
    accounting,
    distribution,
    dues,
    electricity_bill,
    exports,
    invoice,
    ownership,
    partner_card,
    partner_period,
    partner_price,
    project,
    reports,
    uptime,
)
from app.services import settings as cfg_service
from app.services.ownership import OwnershipError
from app.services.partner_price import PriceError
from app.services.project import ProjectError
from app.services.reports import ReportError

router = APIRouter(prefix="/api", tags=["partners"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]
Manager = Annotated[Principal, Depends(require(Permission.MANAGE_PARTNERS))]
Side = Literal["gpu", "asic"]
Preset = Literal["last_7_days", "last_30_days", "this_month", "previous_month", "all"]
UNDONE = "Undone on the partners page"


def _conflict(exc: Exception) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))


def _get(db, model, obj_id: int, name: str):  # noqa: ANN001, ANN202
    obj = db.get(model, obj_id)
    if obj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{name}_not_found")
    return obj


# ---------------------------------------------------------------- partners


@router.get("/partners", response_model=list[PartnerOut])
def list_partners(_: Viewer, db: DbSession) -> list[Partner]:
    return list(db.scalars(select(Partner).order_by(Partner.id)))


@router.post("/partners", response_model=PartnerOut, status_code=201)
def create_partner(body: PartnerIn, _: Manager, db: DbSession, ctx: AuditCtx) -> Partner:
    try:
        partner = ownership.create_partner(db, ctx, code=body.code, name=body.name,
                                           notes=body.notes)
    except OwnershipError as exc:
        raise _conflict(exc) from exc
    db.commit()
    return partner


@router.patch("/partners/{partner_id}", response_model=PartnerOut)
def update_partner(partner_id: int, body: PartnerUpdateIn, _: Manager, db: DbSession,
                   ctx: AuditCtx) -> Partner:
    partner = _get(db, Partner, partner_id, "partner")
    ownership.update_partner(db, ctx, partner, **body.model_dump(exclude_unset=True))
    db.commit()
    return partner


@router.get("/partners/balances", response_model=list[BalanceOut])
def balances(_: Viewer, db: DbSession, as_of: date | None = None,
             kind: Side | None = None) -> list[dict]:
    return distribution.partner_balances(db, as_of or accounting.business_today(db), kind)


@router.get("/partners/statement")
def statement(_: Viewer, db: DbSession, kind: Side, preset: Preset | None = None,
              start: Annotated[date | None, Query(alias="from")] = None,
              end: Annotated[date | None, Query(alias="to")] = None) -> dict:
    try:
        first, last = reports.resolve_period(db, preset, start, end)
    except ReportError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    out = project.partners_statement(db, kind, first, last)
    # A month's view ("this month", "the month before", or a custom period of one whole month):
    # its owed is that month's due (app/services/dues.py), and «تم الدفع» pays that month.
    month = dues.month_key(first)
    whole = first.day == 1 and dues.month_key(last) == month and (
        preset in ("this_month", "previous_month") or last == dues.month_last(month))
    if whole and month >= dues.FIRST_DUE_MONTH:
        dues.month_view(db, kind, month, out)
    return exports.plain(out)


@router.get("/partners/{partner_id}/period")
def partner_period_view(partner_id: int, _: Viewer, db: DbSession, kind: Side,
                        preset: Preset | None = None,
                        start: Annotated[date | None, Query(alias="from")] = None,
                        end: Annotated[date | None, Query(alias="to")] = None) -> dict:
    """One partner over a period: their KWH, the tariff they pay (in BHD), how their cards worked
    (rental, mining, days worked) and their money, as the partners page counts it."""
    try:
        first, last = reports.resolve_period(db, preset, start, end)
        return exports.plain(partner_period.partner_period(db, kind, partner_id, first, last))
    except ReportError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="partner_not_found") from exc


@router.get("/partners/uptime")
def machine_uptime(_: Viewer, db: DbSession, kind: Side, preset: Preset | None = None,
                   start: Annotated[date | None, Query(alias="from")] = None,
                   end: Annotated[date | None, Query(alias="to")] = None) -> dict:
    """How long each of one side's machines has worked in the period, from its own readings."""
    try:
        first, last = reports.resolve_period(db, preset, start, end)
    except ReportError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    now = utcnow()
    config = cfg_service.accounting_config(db, now)
    begin = accounting_day_bounds(first, config.timezone, config.day_start_hour)[0]
    finish = accounting_day_bounds(last, config.timezone, config.day_start_hour)[1]
    # "From the start" means since the machine's first reading, not the first day with accounts.
    return exports.plain(uptime.side_uptime(db, kind, None if preset == "all" else begin, finish,
                                            now))


@router.post("/partners/{partner_id}/settle", response_model=list[TransactionOut], status_code=201)
def settle(partner_id: int, body: SettleIn, _: Manager, db: DbSession, ctx: AuditCtx
           ) -> list[PartnerTransaction]:
    _get(db, Partner, partner_id, "partner")
    try:
        rows = distribution.settle_partner(db, ctx, partner_id, body.kind, body.occurred_on,
                                           body.amount_usd)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
    return rows


class PriceIn(BaseModel):
    """A partner's own electricity price from today, for one project of theirs or (no
    `project_id`) all of them. `mode`: "price" (the default; needs an amount, per kWh), "tariff"
    (the panel's tariff, for that one project even while a price for all is set) or "follow_all"
    (a project only: their price for all projects). With no mode and no amount, as before: a
    project follows the price for all, all of them go back to the tariff. `kind` is the side
    whose card comes back."""

    amount: Annotated[Decimal | None, Field(max_digits=18, decimal_places=8)] = None
    currency: Literal["USD", "BHD"] = "USD"
    kind: Side = "gpu"
    project_id: int | None = None
    mode: Literal["price", "tariff", "follow_all"] | None = None


@router.get("/partners/{partner_id}/card")
def partner_card_view(partner_id: int, _: Viewer, db: DbSession, kind: Side = "gpu") -> dict:
    """Everything the partner card shows; its figures are the partners page's."""
    try:
        return exports.plain(partner_card.card(db, partner_id, kind))
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="partner_not_found") from exc


@router.post("/partners/{partner_id}/electricity-price")
def set_electricity_price(partner_id: int, body: PriceIn, _: Manager, db: DbSession,
                          ctx: AuditCtx) -> dict:
    """A money change: it asks for the action password like every other (checked for every
    change in `deps`). Today is recomputed with it; the past doesn't move."""
    _get(db, Partner, partner_id, "partner")
    try:
        mode = body.mode or ("price" if body.amount is not None else None)
        if mode is None:
            partner_price.clear_price(db, ctx, partner_id, body.project_id)
        elif mode == "tariff":
            partner_price.set_tariff(db, ctx, partner_id, body.project_id)
        elif mode == "follow_all":
            partner_price.follow_all(db, ctx, partner_id, body.project_id)
        elif body.amount is None:
            raise PriceError("a price needs an amount")
        else:
            partner_price.set_price(db, ctx, partner_id, body.amount, body.currency,
                                    body.project_id)
    except PriceError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
    return exports.plain(partner_card.card(db, partner_id, body.kind))


@router.post("/electricity-payments", status_code=201)
def pay_electricity(body: ElectricityPaymentIn, _: Manager, db: DbSession, ctx: AuditCtx
                    ) -> dict[str, str]:
    target = _get(db, Project, body.project_id, "project")
    try:
        project.pay_electricity(db, ctx, target, body.paid_on, body.amount_usd, body.reference)
    except ProjectError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
    return {"status": "ok"}


BillAmount = Annotated[Decimal, Field(gt=0, max_digits=20, decimal_places=8)]


class BillIn(BaseModel):
    """A project's real electricity bill for a period. Its gap to the panel's figure is split
    across `partner_ids` (all the project's partners, ticked by default) by their share of it."""

    project_id: int
    period_start: date
    period_end: date
    amount: BillAmount
    currency: Literal["USD", "BHD"] = "USD"
    partner_ids: list[int] = Field(min_length=1)


def _bill_refused(exc: Exception) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


@router.get("/electricity-bills/preview")
def preview_electricity_bill(
    _: Manager, db: DbSession, project_id: int, period_start: date, period_end: date,
    amount: Annotated[Decimal, Query(gt=0, max_digits=20, decimal_places=8)],
    partner_ids: Annotated[list[int], Query(min_length=1)],
    currency: Literal["USD", "BHD"] = "USD",
) -> dict:
    """What saving the bill would do: the panel's figure, the bill in USD, the gap and each ticked
    partner's part. Nothing is written."""
    target = _get(db, Project, project_id, "project")
    try:
        got = electricity_bill.preview(db, target, period_start, period_end, amount, currency,
                                       partner_ids)
    except electricity_bill.BillError as exc:
        raise _bill_refused(exc) from exc
    return exports.plain(got)


@router.post("/electricity-bills", status_code=201)
def enter_electricity_bill(body: BillIn, _: Manager, db: DbSession, ctx: AuditCtx) -> dict:
    """A money change: it asks for the action password like every other (checked in `deps`)."""
    target = _get(db, Project, body.project_id, "project")
    try:
        row = electricity_bill.enter(db, ctx, target, body.period_start, body.period_end,
                                     body.amount, body.currency, body.partner_ids)
    except electricity_bill.BillError as exc:
        raise _bill_refused(exc) from exc
    db.commit()
    return {"id": row.id}


@router.post("/electricity-bills/{bill_id}/void")
def void_electricity_bill(bill_id: int, body: VoidIn, _: Manager, db: DbSession,
                          ctx: AuditCtx) -> dict[str, str]:
    row = _get(db, ElectricityBill, bill_id, "bill")
    try:
        electricity_bill.void(db, ctx, row, body.reason)
    except electricity_bill.BillError as exc:
        raise _conflict(exc) from exc
    db.commit()
    return {"status": "ok"}


@router.post("/electricity-payments/{payment_id}/undo")
def undo_electricity(payment_id: int, _: Manager, db: DbSession, ctx: AuditCtx) -> dict[str, str]:
    row = _get(db, ElectricityPayment, payment_id, "payment")
    try:
        distribution.undo_electricity_payment(db, ctx, row, UNDONE)
    except ValueError as exc:
        raise _conflict(exc) from exc
    db.commit()
    return {"status": "ok"}


# ---------------------------------------------------------------- assets & ownership


def _asset_out(db, asset: Asset, day: date) -> AssetOut:  # noqa: ANN001
    shares = ownership.ownership_on(db, asset.id, day)
    out = AssetOut.model_validate(asset)
    out.current_shares = [ShareOut.model_validate(s) for s in shares]
    out.current_since = shares[0].effective_from if shares else None
    return out


@router.get("/assets", response_model=list[AssetOut])
def list_assets(_: Viewer, db: DbSession, kind: Side | None = None) -> list[AssetOut]:
    today = accounting.business_today(db)
    query = select(Asset).order_by(Asset.id)
    if kind:
        query = query.where(Asset.id.in_(distribution.kind_asset_ids(db, kind) or [-1]))
    return [_asset_out(db, a, today) for a in db.scalars(query)]


@router.post("/assets", response_model=AssetOut, status_code=201)
def create_asset(body: AssetIn, _: Manager, db: DbSession, ctx: AuditCtx) -> AssetOut:
    try:
        asset = ownership.create_asset(db, ctx, **body.model_dump())
    except OwnershipError as exc:
        raise _conflict(exc) from exc
    db.commit()
    return _asset_out(db, asset, accounting.business_today(db))


@router.get("/assets/{asset_id}/ownership", response_model=list[OwnershipVersionOut])
def ownership_history(asset_id: int, _: Viewer, db: DbSession) -> list[OwnershipVersionOut]:
    _get(db, Asset, asset_id, "asset")
    return [OwnershipVersionOut(effective_from=day, method=rows[0].method, reason=rows[0].reason,
                                shares=[ShareOut.model_validate(r) for r in rows])
            for day, rows in ownership.ownership_versions(db, asset_id)]


@router.post("/assets/{asset_id}/ownership", response_model=OwnershipVersionOut,
             status_code=201)
def set_ownership(asset_id: int, body: OwnershipIn, _: Manager, db: DbSession,
                  ctx: AuditCtx) -> OwnershipVersionOut:
    _get(db, Asset, asset_id, "asset")
    try:
        rows = ownership.set_ownership(db, ctx, asset_id=asset_id,
                                       effective_from=body.effective_from, method=body.method,
                                       shares=body.shares, reason=body.reason)
    except OwnershipError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
    return OwnershipVersionOut(effective_from=body.effective_from, method=body.method,
                               reason=body.reason,
                               shares=[ShareOut.model_validate(r) for r in rows])


@router.get("/assets/{asset_id}/contribution-shares", response_model=ContributionPreviewOut)
def contribution_preview(asset_id: int, _: Viewer, db: DbSession,
                         as_of: date | None = None) -> ContributionPreviewOut:
    _get(db, Asset, asset_id, "asset")
    day = as_of or accounting.business_today(db)
    return ContributionPreviewOut(as_of=day,
                                  totals=ownership.contribution_totals(db, asset_id, day),
                                  percentages=ownership.contribution_percentages(db, asset_id, day))


# ---------------------------------------------------------------- contributions


@router.get("/contributions", response_model=list[ContributionOut])
def list_contributions(_: Viewer, db: DbSession, asset_id: int | None = None,
                       partner_id: int | None = None) -> list[Contribution]:
    q = select(Contribution).order_by(Contribution.contributed_on, Contribution.id)
    if asset_id is not None:
        q = q.where(Contribution.asset_id == asset_id)
    if partner_id is not None:
        q = q.where(Contribution.partner_id == partner_id)
    return list(db.scalars(q))


@router.post("/contributions", response_model=ContributionOut, status_code=201)
def add_contribution(body: ContributionIn, _: Manager, db: DbSession,
                     ctx: AuditCtx) -> Contribution:
    try:
        row = ownership.add_contribution(db, ctx, **body.model_dump())
    except OwnershipError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
    return row


# ---------------------------------------------------------------- partner transactions


@router.get("/partner-transactions", response_model=list[TransactionOut])
def list_transactions(_: Viewer, db: DbSession, partner_id: Annotated[int | None, Query()] = None,
                      kind: Side | None = None) -> list[PartnerTransaction]:
    q = select(PartnerTransaction).order_by(PartnerTransaction.occurred_on.desc(),
                                            PartnerTransaction.id.desc())
    if partner_id is not None:
        q = q.where(PartnerTransaction.partner_id == partner_id)
    if kind:
        side = select(Project.id).where(Project.kind == kind)
        q = q.where(or_(PartnerTransaction.project_id.is_(None),
                        PartnerTransaction.project_id.in_(side)))
    return list(db.scalars(q))


@router.post("/partner-transactions", response_model=TransactionOut, status_code=201)
def add_transaction(body: TransactionIn, _: Manager, db: DbSession,
                    ctx: AuditCtx) -> PartnerTransaction:
    _get(db, Partner, body.partner_id, "partner")
    if body.project_id is not None:
        _get(db, Project, body.project_id, "project")
    try:
        row = distribution.record_transaction(db, ctx, **body.model_dump())
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
    return row


@router.post("/partner-transactions/{tx_id}/undo")
def undo_transaction(tx_id: int, _: Manager, db: DbSession, ctx: AuditCtx) -> dict[str, str]:
    row = _get(db, PartnerTransaction, tx_id, "transaction")
    try:
        distribution.undo_transaction(db, ctx, row, UNDONE)
    except ValueError as exc:
        raise _conflict(exc) from exc
    if row.due_month is not None:  # the month's invoices follow the books again
        kind = db.scalar(select(Project.kind).where(Project.id == row.project_id))
        if kind is not None:
            invoice.after_payment_undone(db, kind, row.partner_id, row.due_month, row.reference)
    db.commit()
    return {"status": "ok"}


@router.post("/partner-transactions/{tx_id}/void", response_model=TransactionOut)
def void_transaction(tx_id: int, body: VoidIn, _: Manager, db: DbSession,
                     ctx: AuditCtx) -> PartnerTransaction:
    row = _get(db, PartnerTransaction, tx_id, "transaction")
    try:
        distribution.void_transaction(db, ctx, row, body.reason)
    except ValueError as exc:
        raise _conflict(exc) from exc
    db.commit()
    return row


# ---------------------------------------------------------------- due-date banner


class DismissIn(BaseModel):
    kind: Side
    month: Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
    what: Literal["due", "reminder"] = "due"


class PayMonthIn(BaseModel):
    kind: Side
    partner_id: int
    month: Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
    occurred_on: date | None = None
    # Less than is open: a part of the month. On the running month: a withdrawal before the due
    # date. None: all that is open.
    amount_usd: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)] | None = None
    notes: Annotated[str, Field(max_length=500)] | None = None  # why before the due date


@router.get("/dues")
def monthly_dues(_: Viewer, db: DbSession, kind: Side) -> dict:
    """The dues page: each month on its own, newest first, and what is open on ended months."""
    return exports.plain(dues.monthly(db, kind))


@router.get("/dues/count")
def dues_count(_: Viewer, db: DbSession, kind: Side) -> dict:
    """The sidebar badge: the open (partner, month) lines of ended months, without the rest."""
    return exports.plain(dues.open_count(db, kind))


@router.post("/dues/pay", response_model=list[TransactionOut], status_code=201)
def pay_month(body: PayMonthIn, principal: Manager, db: DbSession, ctx: AuditCtx
              ) -> list[PartnerTransaction]:
    """A payment of one partner's month: all that is open on an ended month («تم الدفع»), a part
    of it, or a withdrawal before the due date on the running month, with its reason. Undone like
    any payment. The month's invoice is kept with the partner and shows it."""
    _get(db, Partner, body.partner_id, "partner")
    try:
        rows = dues.pay_month(db, ctx, body.kind, body.partner_id, body.month, body.occurred_on,
                              body.amount_usd, body.notes)
    except dues.DueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    invoice.after_month_paid(db, ctx, body.kind, body.partner_id, body.month,
                             rows[0].reference if rows else None, principal.user.id,
                             closes=bool(rows) and rows[0].month_due_usd is not None)
    db.commit()
    return rows


class FeeRuleIn(BaseModel):
    mode: Literal["fixed", "percent", "none"]
    value: Annotated[Decimal, Field(ge=0, le=10_000, max_digits=12, decimal_places=4)] = Decimal(0)


class FeesIn(BaseModel):
    kind: Side
    from_month: Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
    default: FeeRuleIn
    partners: dict[int, FeeRuleIn] = {}


@router.get("/dues/fees")
def fee_rules(_: Viewer, db: DbSession, kind: Side) -> dict:
    """The platform and withdrawal fee rules (versions by month) and the side's partners."""
    return exports.plain(dues.fees_view(db, kind))


@router.post("/dues/fees")
def set_fee_rules(body: FeesIn, principal: Manager, db: DbSession, ctx: AuditCtx) -> dict:
    """New fee rules from a month on: a default (fixed a month, a percentage of the month's profit,
    or none) and any partner's own. Months not paid yet follow them at once. A money change: it
    asks for the action password."""
    try:
        dues.set_fee_rules(
            db, ctx, body.kind, body.from_month, body.default.model_dump(mode="json"),
            {str(k): v.model_dump(mode="json") for k, v in body.partners.items()},
            principal.user.id)
    except dues.FeeError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
    return exports.plain(dues.fees_view(db, body.kind))


@router.get("/dues/banner")
def due_banner(_: Viewer, db: DbSession, kind: Side) -> dict:
    """What is due on the 1st for the month before, until it's paid or dismissed, and from the
    28th a reminder of the next due date."""
    return exports.plain(dues.banner(db, kind))


@router.post("/dues/banner/dismiss")
def dismiss_due_banner(body: DismissIn, principal: Manager, db: DbSession, ctx: AuditCtx) -> dict:
    """Hide that month's banner ("due") or its 28th reminder ("reminder") on one side. A change:
    it asks for the action password like every other."""
    dues.dismiss(db, ctx, body.kind, body.month, body.what, principal.user.id)
    db.commit()
    return {"status": "ok"}

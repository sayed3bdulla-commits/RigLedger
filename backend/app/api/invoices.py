"""Partner invoices: a preview for any dates, saved invoices (live until paid), their PDF, void.
The rules are in services/invoice.py."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from app.api.deps import AuditCtx, Principal, require
from app.core.security import Permission
from app.db.session import DbSession
from app.models import Partner, PartnerInvoice
from app.services import exports, invoice, invoice_notes, invoice_pdf, local_currency
from app.services.audit import to_jsonable

router = APIRouter(prefix="/api/invoices", tags=["invoices"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]
Manager = Annotated[Principal, Depends(require(Permission.MANAGE_PARTNERS))]
Side = Literal["gpu", "asic"]


def _refused(exc: Exception) -> HTTPException:
    if isinstance(exc, invoice.InvoiceError):
        return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="partner_not_found")


def _row(db, invoice_id: int) -> PartnerInvoice:  # noqa: ANN001
    row = db.get(PartnerInvoice, invoice_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="invoice_not_found")
    return row


@router.get("/period")
def default_period(_: Viewer, db: DbSession, month: str) -> dict:
    """The dates a month's invoice covers by default: [from, to)."""
    try:
        start, end = invoice.default_period(db, month)
    except invoice.InvoiceError as exc:
        raise _refused(exc) from exc
    return {"month": month, "from": start.isoformat(), "to": end.isoformat()}


@router.get("/preview")
def preview(_: Viewer, db: DbSession, kind: Side, partner_id: int,
            start: Annotated[date, Query(alias="from")], end: Annotated[date, Query(alias="to")]
            ) -> dict:
    """The invoice for [from, to) as it would be saved now."""
    try:
        return invoice.build(db, kind, partner_id, start, end)
    except (invoice.InvoiceError, LookupError) as exc:
        raise _refused(exc) from exc


@router.get("")
def listing(_: Viewer, db: DbSession, kind: Side, partner_id: int | None = None) -> list[dict]:
    """Saved invoices, newest period first (voided ones too, marked); live ones up to date. A read
    works them out in memory and writes nothing."""
    return invoice.listing(db, kind, partner_id)


class InvoiceIn(BaseModel):
    kind: Side
    partner_id: int
    start: date = Field(alias="from")
    end: date = Field(alias="to")


@router.post("", status_code=201)
def save(body: InvoiceIn, principal: Manager, db: DbSession, ctx: AuditCtx) -> dict:
    """Keep the invoice for [from, to) as it is now. A money change like any other: it asks for
    the action password."""
    if db.get(Partner, body.partner_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="partner_not_found")
    try:
        row = invoice.save(db, ctx, body.kind, body.partner_id, body.start, body.end,
                           user_id=principal.user.id)
    except invoice.InvoiceError as exc:
        raise _refused(exc) from exc
    db.commit()
    return {**_summary(row), "data": row.data}


def _summary(row: PartnerInvoice, data: dict | None = None) -> dict:
    return to_jsonable(invoice.summary(row, data))


@router.get("/{invoice_id}")
def one(invoice_id: int, _: Viewer, db: DbSession) -> dict:
    """A saved invoice as the books are now (a paid one at the rate it was made at), worked out
    without writing anything."""
    row = _row(db, invoice_id)
    data = invoice.view(db, row)
    return {**_summary(row, data), "data": data}


@router.get("/{invoice_id}/pdf")
def pdf(invoice_id: int, _: Viewer, db: DbSession, lang: Literal["ar", "en"] = "ar") -> Response:
    """The saved invoice as a PDF to send to the partner, up to date (nothing is written)."""
    row = _row(db, invoice_id)
    data = invoice.view(db, row)
    remark = invoice_notes.for_pdf(db, row.kind, row.partner_id, data.get("month"))
    try:
        body = invoice_pdf.render({**data, "voided": row.voided_at is not None}, lang, remark,
                                  local_currency.current(db).fields())
    except exports.ExportError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    name = data["partner"]["name"]
    pretty = quote(f"فاتورة {name} {data['month_name']['ar']}.pdf" if lang == "ar"
                   else f"Invoice {name} {data['month']}.pdf")
    return Response(body, media_type="application/pdf", headers={
        "Content-Disposition": f"attachment; filename=\"{row.number}.pdf\"; "
                               f"filename*=UTF-8''{pretty}"})


class VoidIn(BaseModel):
    reason: Annotated[str, Field(min_length=1, max_length=500)]


@router.post("/{invoice_id}/void")
def void(invoice_id: int, body: VoidIn, _: Manager, db: DbSession, ctx: AuditCtx) -> dict:
    row = _row(db, invoice_id)
    try:
        invoice.void(db, ctx, row, body.reason)
    except invoice.InvoiceError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    db.commit()
    return _summary(row)

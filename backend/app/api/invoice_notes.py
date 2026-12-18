"""The owner's note and pictures on a partner's month invoice; the rules are in
services/invoice_notes.py. Reading takes the view permission (whoever sees the invoice sees why);
writing takes partner management, and deleting every picture at once takes admin (Settings)."""

from __future__ import annotations

import base64
import binascii
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from app.api.deps import AuditCtx, Principal, require
from app.core.security import Permission
from app.db.session import DbSession
from app.models import Partner
from app.services import invoice_notes
from app.services.audit import to_jsonable

router = APIRouter(prefix="/api/invoice-notes", tags=["invoices"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]
Manager = Annotated[Principal, Depends(require(Permission.MANAGE_PARTNERS))]
Admin = Annotated[Principal, Depends(require(Permission.ADMIN))]
Side = Literal["gpu", "asic"]
Month = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
# Base64 of at most MAX_UPLOAD bytes, under the 10 MB Nginx lets through.
ENCODED_MAX = (invoice_notes.MAX_UPLOAD + 2) // 3 * 4


def _refused(exc: Exception) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


def _partner(db, partner_id: int) -> None:  # noqa: ANN001
    if db.get(Partner, partner_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="partner_not_found")


@router.get("")
def read(_: Viewer, db: DbSession, kind: Side, partner_id: int, month: str) -> dict:
    try:
        return to_jsonable(invoice_notes.view(db, kind, partner_id, month))
    except invoice_notes.NoteError as exc:
        raise _refused(exc) from exc


class NoteIn(BaseModel):
    kind: Side
    partner_id: int
    month: Month
    text: Annotated[str, Field(max_length=invoice_notes.TEXT_MAX)] = ""


@router.put("")
def write(body: NoteIn, principal: Manager, db: DbSession, ctx: AuditCtx) -> dict:
    """The note's words; empty words and no pictures leave no note."""
    _partner(db, body.partner_id)
    out = invoice_notes.set_text(db, ctx, body.kind, body.partner_id, body.month, body.text,
                                 principal.user.id)
    db.commit()
    return to_jsonable(out)


class ImageIn(BaseModel):
    kind: Side
    partner_id: int
    month: Month
    data: Annotated[str, Field(min_length=8, max_length=ENCODED_MAX)]  # the picture, base64


@router.post("/images", status_code=201)
def add_image(body: ImageIn, principal: Manager, db: DbSession, ctx: AuditCtx) -> dict:
    """A picture, shrunk and kept with the note (which is made if there is none yet)."""
    _partner(db, body.partner_id)
    try:
        raw = base64.b64decode(body.data.split(",", 1)[-1], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise _refused(invoice_notes.NoteError("not_an_image")) from exc
    try:
        out = invoice_notes.add_image(db, ctx, body.kind, body.partner_id, body.month, raw,
                                      principal.user.id)
    except invoice_notes.NoteError as exc:
        raise _refused(exc) from exc
    db.commit()
    return out


@router.get("/storage")
def storage(_: Admin, db: DbSession) -> dict:
    return invoice_notes.storage(db)


@router.delete("/images")
def clear_images(_: Admin, db: DbSession, ctx: AuditCtx) -> dict:
    """Every picture on every invoice («اصفي فيه كل الصور»); the written notes stay."""
    deleted = invoice_notes.clear_images(db, ctx)
    db.commit()
    return {"deleted": deleted}


@router.get("/images/{image_id}")
def picture(image_id: int, _: Viewer, db: DbSession,
            size: Literal["thumb", "full"] = "thumb") -> Response:
    data = invoice_notes.picture(db, image_id, size)
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="image_not_found")
    # A picture never changes under its id: the browser keeps it rather than asking again.
    return Response(data, media_type="image/webp",
                    headers={"Cache-Control": "private, max-age=31536000, immutable"})


@router.delete("/images/{image_id}", status_code=204)
def remove_image(image_id: int, _: Manager, db: DbSession, ctx: AuditCtx) -> Response:
    try:
        invoice_notes.remove_image(db, ctx, image_id)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="image_not_found") from exc
    db.commit()
    return Response(status_code=204)

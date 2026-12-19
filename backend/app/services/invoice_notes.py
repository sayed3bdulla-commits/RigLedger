"""The owner's note and pictures on a partner's invoice (the owner, 2026-12-15: «زر ارفاق صورة
وملاحظة… ليش مثلا العائد قل… اريد الصور ان تكون اقتصادية ماتخذ مساحة كثيييير ويمكنني تكبيرها»).

One note per side, partner and month: the invoice's own month, so a draft and the saved invoice
show the same note, and so does the PDF. A picture is shrunk on arrival: WebP of at most 1600 px a
side (its location and camera data left behind) plus a thumbnail for the page, so a phone photo of
several megabytes keeps about a tenth of that. Settings can delete every picture at once
(«اصفي فيه كل الصور»); the written notes stay.

Changes are audited as "annotate": not money, so "undo the last action" passes over them.
"""

from __future__ import annotations

import re
from io import BytesIO
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import InvoiceNote, InvoiceNoteImage
from app.services import audit
from app.services.audit import AuditContext

ACTION = "annotate"
TEXT_MAX = 2000
MAX_IMAGES = 12  # on one note
MAX_UPLOAD = 7 * 1024 * 1024  # what arrives; the page shrinks it before sending
# A picture bigger than this is refused before it is decoded: about 100 MB once decoded to RGBA,
# so two uploads at once stay well inside the API's memory. The page sends at most 2000 px a side.
MAX_PIXELS = 25_000_000
LONG_SIDE, QUALITY = 1600, 78
THUMB_SIDE, THUMB_QUALITY = 256, 70
PDF_SIDE, PDF_QUALITY = 1200, 78
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class NoteError(ValueError):
    pass


def check_month(month: str) -> str:
    if not MONTH.match(month):
        raise NoteError("bad_month")
    return month


def _find(db: Session, kind: str, partner_id: int, month: str) -> InvoiceNote | None:
    return db.scalars(select(InvoiceNote).where(
        InvoiceNote.kind == kind, InvoiceNote.partner_id == partner_id,
        InvoiceNote.month == month)).one_or_none()


def _images(db: Session, note_id: int) -> list[dict[str, Any]]:
    """Each picture's size, without reading the pictures."""
    rows = db.execute(select(InvoiceNoteImage.id, InvoiceNoteImage.width, InvoiceNoteImage.height,
                             func.length(InvoiceNoteImage.image))
                      .where(InvoiceNoteImage.note_id == note_id).order_by(InvoiceNoteImage.id))
    return [{"id": i, "width": w, "height": h, "bytes": n} for i, w, h, n in rows]


def view(db: Session, kind: str, partner_id: int, month: str) -> dict[str, Any]:
    note = _find(db, kind, partner_id, check_month(month))
    if note is None:
        return {"text": None, "updated_at": None, "images": []}
    return {"text": note.text, "updated_at": note.updated_at, "images": _images(db, note.id)}


def _note(db: Session, kind: str, partner_id: int, month: str, user_id: int | None) -> InvoiceNote:
    note = _find(db, kind, partner_id, check_month(month))
    if note is None:
        note = InvoiceNote(kind=kind, partner_id=partner_id, month=month, updated_by=user_id,
                           updated_at=utcnow())
        db.add(note)
        db.flush()
    return note


def _drop_if_empty(db: Session, note: InvoiceNote) -> None:
    """A note with no words and no pictures is no note."""
    if not note.text and not _images(db, note.id):
        db.delete(note)
        db.flush()


def set_text(db: Session, ctx: AuditContext, kind: str, partner_id: int, month: str,
             text: str | None, user_id: int | None) -> dict[str, Any]:
    cleaned = (text or "").strip()[:TEXT_MAX] or None
    note = _find(db, kind, partner_id, check_month(month))
    if note is None and cleaned is None:
        return view(db, kind, partner_id, month)
    note = note or _note(db, kind, partner_id, month, user_id)
    if note.text != cleaned:
        audit.record(db, ctx, ACTION, "invoice_note", note.id, {"text": note.text},
                     {"text": cleaned, "partner_id": partner_id, "month": month})
        note.text = cleaned
        note.updated_at = utcnow()
        note.updated_by = user_id
        db.flush()
    _drop_if_empty(db, note)
    return view(db, kind, partner_id, month)


def shrink(raw: bytes) -> tuple[bytes, bytes, int, int]:
    """(picture, thumbnail, width, height): WebP, turned upright, nothing kept but the pixels."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if len(raw) > MAX_UPLOAD:
        raise NoteError("image_too_large")
    try:
        with Image.open(BytesIO(raw)) as source:
            if source.width * source.height > MAX_PIXELS:
                raise NoteError("image_too_large")
            source.seek(0)  # a moving picture keeps its first frame
            im = ImageOps.exif_transpose(source)
            alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
            im = im.convert("RGBA" if alpha else "RGB")
    except NoteError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise NoteError("not_an_image") from exc

    def webp(side: int, quality: int) -> tuple[bytes, int, int]:
        copy = im.copy()
        copy.thumbnail((side, side), Image.Resampling.LANCZOS)
        out = BytesIO()
        copy.save(out, "WEBP", quality=quality, method=4)  # no exif=…: the camera's data stays out
        return out.getvalue(), copy.width, copy.height

    full, width, height = webp(LONG_SIDE, QUALITY)
    thumb, _, _ = webp(THUMB_SIDE, THUMB_QUALITY)
    return full, thumb, width, height


def add_image(db: Session, ctx: AuditContext, kind: str, partner_id: int, month: str,
              raw: bytes, user_id: int | None) -> dict[str, Any]:
    image, thumb, width, height = shrink(raw)
    note = _note(db, kind, partner_id, month, user_id)
    if len(_images(db, note.id)) >= MAX_IMAGES:
        raise NoteError("too_many_images")
    row = InvoiceNoteImage(note_id=note.id, width=width, height=height, image=image, thumb=thumb,
                           created_by=user_id)
    db.add(row)
    note.updated_at = utcnow()
    note.updated_by = user_id
    db.flush()
    audit.record(db, ctx, ACTION, "invoice_note_image", row.id, None,
                 {"note_id": note.id, "partner_id": partner_id, "month": month,
                  "bytes": len(image) + len(thumb), "received": len(raw)})
    return {"id": row.id, "width": width, "height": height, "bytes": len(image)}


def remove_image(db: Session, ctx: AuditContext, image_id: int) -> None:
    row = db.get(InvoiceNoteImage, image_id)
    if row is None:
        raise LookupError("image_not_found")
    note = db.get(InvoiceNote, row.note_id)
    audit.record(db, ctx, ACTION, "invoice_note_image", row.id,
                 {"note_id": row.note_id, "bytes": len(row.image) + len(row.thumb)}, None)
    db.delete(row)
    db.flush()
    if note is not None:
        _drop_if_empty(db, note)


def picture(db: Session, image_id: int, size: str) -> bytes | None:
    column = InvoiceNoteImage.image if size == "full" else InvoiceNoteImage.thumb
    return db.scalar(select(column).where(InvoiceNoteImage.id == image_id))


def storage(db: Session) -> dict[str, int]:
    """What the pictures take, for Settings."""
    count, notes, size = db.execute(select(
        func.count(InvoiceNoteImage.id), func.count(func.distinct(InvoiceNoteImage.note_id)),
        func.coalesce(func.sum(func.length(InvoiceNoteImage.image)
                               + func.length(InvoiceNoteImage.thumb)), 0))).one()
    return {"images": int(count), "notes": int(notes), "bytes": int(size)}


def clear_images(db: Session, ctx: AuditContext) -> int:
    """Every picture on every invoice, gone at once; notes left with no words go too."""
    before = storage(db)
    if before["images"] == 0:
        return 0
    db.execute(delete(InvoiceNoteImage))
    db.execute(delete(InvoiceNote).where(InvoiceNote.text.is_(None)))
    audit.record(db, ctx, ACTION, "invoice_note_image", None, before,
                 {"images": 0, "why": "all pictures deleted from Settings"})
    db.flush()
    return before["images"]


def for_pdf(db: Session, kind: str, partner_id: int, month: str | None) -> dict[str, Any] | None:
    """The note and its pictures as the PDF takes them (JPEG, white behind a transparent part)."""
    if not month or not MONTH.match(month):
        return None
    note = _find(db, kind, partner_id, month)
    if note is None:
        return None
    from PIL import Image

    pictures: list[tuple[bytes, int, int]] = []
    for (data,) in db.execute(select(InvoiceNoteImage.image)
                              .where(InvoiceNoteImage.note_id == note.id)
                              .order_by(InvoiceNoteImage.id)):
        with Image.open(BytesIO(data)) as im:
            im.load()
            flat = im
            if im.mode in ("RGBA", "LA", "P"):
                flat = Image.new("RGB", im.size, (255, 255, 255))
                flat.paste(im.convert("RGBA"), mask=im.convert("RGBA").getchannel("A"))
            flat = flat.convert("RGB")
            flat.thumbnail((PDF_SIDE, PDF_SIDE), Image.Resampling.LANCZOS)
            out = BytesIO()
            flat.save(out, "JPEG", quality=PDF_QUALITY, optimize=True)
            pictures.append((out.getvalue(), flat.width, flat.height))
    if not note.text and not pictures:
        return None
    return {"text": note.text, "images": pictures}

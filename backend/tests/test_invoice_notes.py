"""The owner's note and pictures on a partner's invoice (2026-12-15): kept small, shown on the
invoice and in its PDF, and deleted all at once from Settings."""

from __future__ import annotations

import base64
from io import BytesIO

import pytest
from PIL import Image
from sqlalchemy import func, select

from app.models import InvoiceNote, InvoiceNoteImage
from app.models.common import Role
from app.services import invoice, invoice_notes, invoice_pdf
from tests.test_accounting import CTX
from tests.test_auth_api import logged_in
from tests.test_partner_period import DEC1, LATER, NOV1, worked_day
from tests.test_partner_price import today_is, world

MONTH = "2026-11"


def picture(w: int = 400, h: int = 300, fmt: str = "JPEG", mode: str = "RGB",
            exif: Image.Exif | None = None) -> bytes:
    im = Image.linear_gradient("L").resize((w, h)).convert(mode)
    if mode == "RGBA":
        im.putalpha(Image.linear_gradient("L").resize((w, h)))  # really see-through in parts
    out = BytesIO()
    im.save(out, fmt, **({"exif": exif} if exif is not None else {}), **(
        {"quality": 95} if fmt == "JPEG" else {}))
    return out.getvalue()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


class TestShrink:
    def test_a_big_photo_is_kept_small_upright_and_without_its_camera_data(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # taken on its side: the viewer turns it a quarter
        exif[0x010F] = "Phone maker"
        raw = picture(3000, 2000, exif=exif)
        full, thumb, w, h = invoice_notes.shrink(raw)
        assert (w, h) == (1067, 1600)  # turned upright, then the long side down to 1600
        with Image.open(BytesIO(full)) as im:
            assert im.format == "WEBP" and im.size == (w, h)
            assert not im.getexif() and "exif" not in im.info
        with Image.open(BytesIO(thumb)) as im:
            assert im.format == "WEBP" and max(im.size) == 256
        assert len(thumb) < len(full) < len(raw)

    def test_a_small_picture_keeps_its_size_and_a_transparent_one_its_transparency(self):
        full, _thumb, w, h = invoice_notes.shrink(picture(300, 200, "PNG", "RGBA"))
        assert (w, h) == (300, 200)
        with Image.open(BytesIO(full)) as im:
            assert im.mode == "RGBA"

    def test_what_is_no_picture_or_too_big_is_refused(self, monkeypatch):
        with pytest.raises(invoice_notes.NoteError, match="not_an_image"):
            invoice_notes.shrink(b"%PDF-1.7 not a picture")
        monkeypatch.setattr(invoice_notes, "MAX_UPLOAD", 100)
        with pytest.raises(invoice_notes.NoteError, match="image_too_large"):
            invoice_notes.shrink(picture())
        monkeypatch.setattr(invoice_notes, "MAX_UPLOAD", 10**9)
        monkeypatch.setattr(invoice_notes, "MAX_PIXELS", 1000)
        with pytest.raises(invoice_notes.NoteError, match="image_too_large"):
            invoice_notes.shrink(picture())


class TestNote:
    def test_words_and_pictures_on_a_month_and_no_empty_note_kept(self, db):
        _p, _rig, ids = world(db)
        a = ids["A"]
        assert invoice_notes.view(db, "gpu", a, MONTH) == {"text": None, "updated_at": None,
                                                           "images": []}
        out = invoice_notes.set_text(db, CTX, "gpu", a, MONTH, "  توقف الكرت 5 أيام للصيانة ",
                                     None)
        assert out["text"] == "توقف الكرت 5 أيام للصيانة" and out["updated_at"]
        assert invoice_notes.view(db, "asic", a, MONTH)["text"] is None  # each side its own
        assert invoice_notes.view(db, "gpu", a, "2026-10")["text"] is None  # each month its own
        image = invoice_notes.add_image(db, CTX, "gpu", a, MONTH, picture(), None)
        assert image["width"] == 400 and image["bytes"] > 0
        assert [i["id"] for i in invoice_notes.view(db, "gpu", a, MONTH)["images"]] == [image["id"]]
        invoice_notes.set_text(db, CTX, "gpu", a, MONTH, "", None)
        assert db.scalar(select(func.count()).select_from(InvoiceNote)) == 1  # a picture is left
        invoice_notes.remove_image(db, CTX, image["id"])
        assert db.scalar(select(func.count()).select_from(InvoiceNote)) == 0
        # pictures alone make a note; the last one going takes the note with it
        only = invoice_notes.add_image(db, CTX, "gpu", a, MONTH, picture(), None)
        assert invoice_notes.view(db, "gpu", a, MONTH)["text"] is None
        invoice_notes.remove_image(db, CTX, only["id"])
        assert db.scalar(select(func.count()).select_from(InvoiceNote)) == 0
        with pytest.raises(invoice_notes.NoteError, match="bad_month"):
            invoice_notes.view(db, "gpu", a, "2026-13")

    def test_at_most_so_many_pictures_on_one_note(self, db, monkeypatch):
        _p, _rig, ids = world(db)
        monkeypatch.setattr(invoice_notes, "MAX_IMAGES", 2)
        for _ in range(2):
            invoice_notes.add_image(db, CTX, "gpu", ids["A"], MONTH, picture(), None)
        with pytest.raises(invoice_notes.NoteError, match="too_many_images"):
            invoice_notes.add_image(db, CTX, "gpu", ids["A"], MONTH, picture(), None)
        invoice_notes.add_image(db, CTX, "gpu", ids["B"], MONTH, picture(), None)  # B's own

    def test_clearing_every_picture_keeps_the_words(self, db):
        _p, _rig, ids = world(db)
        invoice_notes.set_text(db, CTX, "gpu", ids["A"], MONTH, "سبب", None)
        invoice_notes.add_image(db, CTX, "gpu", ids["A"], MONTH, picture(), None)
        invoice_notes.add_image(db, CTX, "gpu", ids["B"], MONTH, picture(), None)  # no words
        used = invoice_notes.storage(db)
        assert used["images"] == 2 and used["notes"] == 2 and used["bytes"] > 0
        assert invoice_notes.clear_images(db, CTX) == 2
        assert invoice_notes.storage(db) == {"images": 0, "notes": 0, "bytes": 0}
        assert invoice_notes.view(db, "gpu", ids["A"], MONTH)["text"] == "سبب"
        assert [n.partner_id for n in db.scalars(select(InvoiceNote))] == [ids["A"]]
        assert invoice_notes.clear_images(db, CTX) == 0

    def test_the_pdf_carries_the_words_and_the_pictures(self, db, monkeypatch):
        _p, rig, ids = world(db)
        today_is(monkeypatch, LATER)
        worked_day(db, rig, NOV1, rental_h="12")
        inv = invoice.build(db, "gpu", ids["A"], NOV1, DEC1)
        assert inv["month"] == MONTH
        assert invoice_notes.for_pdf(db, "gpu", ids["A"], MONTH) is None
        invoice_notes.set_text(db, CTX, "gpu", ids["A"], MONTH,
                               "العائد أقل هذا الشهر لأن الكرت توقف للصيانة.\n" * 6, None)
        for raw in (picture(900, 600), picture(300, 500, "PNG", "RGBA"), picture()):
            invoice_notes.add_image(db, CTX, "gpu", ids["A"], MONTH, raw, None)
        remark = invoice_notes.for_pdf(db, "gpu", ids["A"], MONTH)
        assert remark is not None and len(remark["images"]) == 3
        assert all(data.startswith(b"\xff\xd8") for data, _w, _h in remark["images"])  # JPEG
        for lang in ("ar", "en"):
            plain = invoice_pdf.render(inv, lang)
            noted = invoice_pdf.render(inv, lang, remark)
            assert noted.startswith(b"%PDF") and b"/Subtype /Image" in noted
            assert b"/Subtype /Image" not in plain
        # words only, no pictures
        only = invoice_pdf.render(inv, "ar", {"text": "ملاحظة قصيرة", "images": []})
        assert only.startswith(b"%PDF")


class TestApi:
    def test_the_owner_writes_attaches_reads_and_deletes(self, api, monkeypatch):
        with api.session() as s:
            _p, rig, ids = world(s)
            today_is(monkeypatch, LATER)
            worked_day(s, rig, NOV1, rental_h="12")
            s.commit()
        csrf = logged_in(api)
        h = {"X-CSRF-Token": csrf}
        a = ids["A"]
        key = {"kind": "gpu", "partner_id": a, "month": MONTH}
        put = api.client.put("/api/invoice-notes", json={**key, "text": "سبب النقص"}, headers=h)
        assert put.status_code == 200 and put.json()["text"] == "سبب النقص"
        added = api.client.post("/api/invoice-notes/images",
                                json={**key, "data": "data:image/png;base64," + b64(picture())},
                                headers=h)
        assert added.status_code == 201, added.text
        image_id = added.json()["id"]
        got = api.client.get("/api/invoice-notes", params=key).json()
        assert got["text"] == "سبب النقص" and [i["id"] for i in got["images"]] == [image_id]
        thumb = api.client.get(f"/api/invoice-notes/images/{image_id}")
        full = api.client.get(f"/api/invoice-notes/images/{image_id}", params={"size": "full"})
        assert thumb.headers["content-type"] == "image/webp" and thumb.content[8:12] == b"WEBP"
        assert "immutable" in thumb.headers["cache-control"]
        assert len(thumb.content) < len(full.content)
        # the saved invoice's PDF carries the picture
        saved = api.client.post("/api/invoices", json={"kind": "gpu", "partner_id": a,
                                                       "from": "2026-11-01", "to": "2026-12-01"},
                                headers=h).json()
        pdf = api.client.get(f"/api/invoices/{saved['id']}/pdf")
        assert pdf.status_code == 200 and b"/Subtype /Image" in pdf.content
        # a note is no money change: "undo the last action" passes over it to the invoice saved
        last = api.client.get("/api/undo/last").json()["last"]
        assert last and all(s["entity_type"] != "invoice_note" for s in last["steps"])
        assert api.client.get("/api/invoice-notes/storage").json()["images"] == 1
        assert api.client.delete(f"/api/invoice-notes/images/{image_id}",
                                 headers=h).status_code == 204
        assert api.client.get(f"/api/invoice-notes/images/{image_id}").status_code == 404
        api.client.post("/api/invoice-notes/images", json={**key, "data": b64(picture())},
                        headers=h)
        cleared = api.client.delete("/api/invoice-notes/images", headers=h)
        assert cleared.status_code == 200 and cleared.json() == {"deleted": 1}
        assert api.client.get("/api/invoice-notes", params=key).json()["text"] == "سبب النقص"

    def test_what_is_refused(self, api):
        with api.session() as s:
            _p, _rig, ids = world(s)
            s.commit()
        h = {"X-CSRF-Token": logged_in(api)}
        key = {"kind": "gpu", "partner_id": ids["A"], "month": MONTH}
        assert api.client.get("/api/invoice-notes", params={**key, "month": "11-2026"}
                              ).status_code == 422
        assert api.client.put("/api/invoice-notes", json={**key, "partner_id": 999999},
                              headers=h).status_code == 404
        assert api.client.put("/api/invoice-notes", json={**key, "text": "x" * 2001},
                              headers=h).status_code == 422
        bad = api.client.post("/api/invoice-notes/images", json={**key, "data": "not base64!!"},
                              headers=h)
        assert bad.status_code == 422 and bad.json()["detail"] == "not_an_image"
        text = api.client.post("/api/invoice-notes/images",
                               json={**key, "data": b64(b"hello, this is no picture")}, headers=h)
        assert text.status_code == 422 and text.json()["detail"] == "not_an_image"
        assert api.client.delete("/api/invoice-notes/images/999999", headers=h).status_code == 404

    def test_a_viewer_reads_and_a_partner_manager_cannot_clear_everything(self, api):
        with api.session() as s:
            _p, _rig, ids = world(s)
            invoice_notes.set_text(s, CTX, "gpu", ids["A"], MONTH, "سبب", None)
            image = invoice_notes.add_image(s, CTX, "gpu", ids["A"], MONTH, picture(), None)
            s.commit()
        key = {"kind": "gpu", "partner_id": ids["A"], "month": MONTH}
        h = {"X-CSRF-Token": logged_in(api, "v", Role.VIEWER)}
        assert api.client.get("/api/invoice-notes", params=key).json()["text"] == "سبب"
        assert api.client.get(f"/api/invoice-notes/images/{image['id']}").status_code == 200
        assert api.client.put("/api/invoice-notes", json={**key, "text": "x"},
                              headers=h).status_code == 403
        assert api.client.delete(f"/api/invoice-notes/images/{image['id']}",
                                 headers=h).status_code == 403
        h = {"X-CSRF-Token": logged_in(api, "pm", Role.PARTNER_MANAGER)}
        assert api.client.put("/api/invoice-notes", json={**key, "text": "y"},
                              headers=h).status_code == 200
        assert api.client.delete("/api/invoice-notes/images", headers=h).status_code == 403
        assert api.client.get("/api/invoice-notes/storage").status_code == 403
        with api.session() as s:
            assert s.scalar(select(func.count()).select_from(InvoiceNoteImage)) == 1

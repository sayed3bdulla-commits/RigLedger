"""Open source: any number of partners, not the owner's two or three. Seven partners with odd
contributions go through a project, the daily split, the monthly dues, the statement, a payment
and their invoices (and PDFs), and every figure still adds up to the cent. Also the server-side
names of the local currency, which other installs set to their own."""

from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.models import PartnerAllocation
from app.models.common import Role
from app.services import dues, invoice, invoice_pdf, project
from tests import test_monthly_dues as md
from tests.test_accounting import CTX, device
from tests.test_auth_api import logged_in

SEVEN = (("P1", "1000"), ("P2", "333.33"), ("P3", "250"), ("P4", "125.5"), ("P5", "77.77"),
         ("P6", "10"), ("P7", "0.01"))


@pytest.mark.integration
class TestSevenPartners:
    def test_project_split_dues_statement_payment_and_invoices(self, db, monkeypatch):
        p, _rig, ids = md.world(db, monkeypatch, md.ODD_DAYS, owners=SEVEN)
        assert len(set(ids)) == 7

        [view] = [v for v in project.overview(db)["projects"] if v["id"] == p.id]
        assert len(view["partners"]) == 7
        assert sum(D(str(r["percent"])) for r in view["partners"]) == D(100)

        # every distributed day is shared by all seven, and their shares make 100%
        rows = db.scalars(select(PartnerAllocation)).all()
        assert {r.partner_id for r in rows} == set(ids)
        for key in {(r.day, r.asset_id, r.nature) for r in rows}:
            group = [r for r in rows if (r.day, r.asset_id, r.nature) == key]
            assert sorted(r.partner_id for r in group) == sorted(ids)
            assert sum(r.percent for r in group) == D(100)

        months = dues.partner_months(db, "gpu")
        assert set(ids) <= set(months)
        md.assert_months_add_up(db)
        statement = project.partners_statement(db, "gpu", md.NOV, md.TODAY)
        assert set(ids) <= {r["id"] for r in statement["partners"]}

        # the biggest partner is paid for November (the electricity, split equally, makes it a loss
        # month for the smallest one); everything still adds up
        assert months[ids[0]]["2026-11"]["open_usd"] > 0
        dues.pay_month(db, CTX, "gpu", ids[0], "2026-11")
        assert dues.partner_months(db, "gpu")[ids[0]]["2026-11"]["open_usd"] == 0
        md.assert_months_add_up(db)

        for pid in ids:
            start, end = invoice.default_period(db, "2026-11")
            inv = invoice.build(db, "gpu", pid, start, end)
            assert inv["partner"]["id"] == pid
        assert invoice_pdf.render(invoice.build(db, "gpu", ids[0], start, end), "ar") \
            .startswith(b"%PDF")

    def test_the_project_form_takes_seven_partners(self, api):
        csrf = logged_in(api, "boss", Role.ADMIN)
        with api.session() as s:
            rig = device(s, "Rig").id
            s.commit()
        body = {"name": "Seven", "device_ids": [rig],
                "partners": [{"name": n, "amount_usd": a} for n, a in SEVEN]}
        ok = api.client.post("/api/projects", json=body, headers={"X-CSRF-Token": csrf})
        assert ok.status_code == 200, ok.text
        [view] = [v for v in ok.json()["projects"] if v["name"] == "Seven"]
        assert [r["name"] for r in view["partners"]] == [n for n, _a in SEVEN]
        listed = api.client.get("/api/partners").json()
        assert {n for n, _a in SEVEN} <= {r["name"] for r in listed}
        assert api.client.get("/api/dues", params={"kind": "gpu"}).status_code == 200
        got = api.client.get("/api/partners/statement",
                             params={"kind": "gpu", "preset": "this_month"})
        assert got.status_code == 200, got.text


class TestLocalCurrency:
    def test_bhd_by_default(self):
        ar, en = invoice_pdf._texts("ar"), invoice_pdf._texts("en")  # noqa: SLF001
        assert en["tariff_v"] == "{v} BHD per kWh" and en["minor"] == "({f} fils)"
        assert ar["cur"] == "د.ب" and "الدينار البحريني" in ar["n3"]

    def test_another_install_names_its_own(self):
        mine = invoice_pdf.currency_of(None, {
            "code": "SAR", "name_en": "Saudi riyals", "name_ar": "الريال السعودي",
            "symbol_en": "SR", "symbol_ar": "ر.س", "decimals": 2, "subunit_en": None,
            "subunit_ar": None})
        ar, en = invoice_pdf._texts("ar", mine), invoice_pdf._texts("en", mine)  # noqa: SLF001
        assert en["rate_v"] == "1 SAR = {v} USD" and "Saudi riyals" in en["n3"]
        assert ar["cur"] == "ر.س" and "BHD" not in "".join(en.values())
        assert en["minor"] == ar["minor"] == ""

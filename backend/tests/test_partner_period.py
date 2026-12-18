"""The owner's requests of 2026-11-28: a partner's KWH, tariff and days worked over a period (the
partner details window) and the invoices built from it: any dates, saved as issued, with a PDF."""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, select

from app.models import DailyDevicePnl, FxRate, PartnerInvoice
from app.models.common import OperatingState, Role
from app.services import distribution, dues, invoice, invoice_pdf, partner_period, project
from tests import test_auth_api
from tests.test_accounting import CTX, DAY, day_row, device, local, rental, snapshots, tariff
from tests.test_auth_api import logged_in
from tests.test_home import pnl
from tests.test_partner_price import priced, today_is, world

pytestmark = pytest.mark.integration

NOV1, NOV2, DEC1 = date(2026, 11, 1), date(2026, 11, 2), date(2026, 12, 1)
LATER = date(2026, 12, 3)  # November is over: its invoice is a real one


def worked_day(db, rig, day, *, rental_h="0", mining_h="0", work=None, rental="6", mining="4",
               kwh="80"):
    """A rig-day with income, kWh at $0.10 and hours, split to its partners."""
    db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id,
                                            DailyDevicePnl.day == day))
    row = pnl(db, rig, day, rental=rental, mining=mining, elec=str(D(kwh) / 10), kwh_m=kwh)
    row.rental_hours, row.mining_hours = D(rental_h), D(mining_h)
    if work is not None:
        row.inputs = {"work_hours": work}
    db.flush()
    distribution.distribute_day(db, day, "allocate")
    return row


def bhd_rate(db) -> D:
    return db.scalars(select(FxRate.rate).where(FxRate.base == "BHD")
                      .order_by(FxRate.as_of.desc())).first()


class TestWorkHours:
    def test_the_day_records_rented_and_mining_time_seen_on_the_platform(self, db):
        dev = device(db)
        rental(db, dev, local(0), local(6))  # a rental the panel knows
        snapshots(db, dev, OperatingState.RENTED, local(6), 2)  # Clore says rented, no rental row
        snapshots(db, dev, OperatingState.STOPPED, local(8), 2)
        snapshots(db, dev, OperatingState.RUNNING, local(10), 4)
        snapshots(db, dev, OperatingState.STOPPED, local(14), 2, online=False)
        row = day_row(db, dev, DAY)
        assert row.rental_hours == 6 and row.mining_hours == 4
        work = row.inputs["work_hours"]
        assert (D(work["rental"]), D(work["mining"])) == (8, 4)

    def test_a_stopped_or_unseen_machine_adds_no_work(self, db):
        dev = device(db)
        snapshots(db, dev, OperatingState.STOPPED, local(0), 5)
        row = day_row(db, dev, DAY)
        assert D(row.inputs["work_hours"]["rental"]) == D(row.inputs["work_hours"]["mining"]) == 0


class TestPartnerPeriod:
    def test_kwh_income_days_and_tariff(self, db, monkeypatch):
        p, rig, ids = world(db)  # A : B = 3 : 1
        tariff(db, "0.10")
        today_is(monkeypatch, NOV2 + timedelta(days=5))
        worked_day(db, rig, NOV1, rental_h="12", mining_h="6")
        # A day recorded with its full work: the platform saw it mining all day.
        worked_day(db, rig, NOV2, rental_h="0", mining_h="10",
                   work={"rental": "0", "mining": "24"})
        out = partner_period.partner_period(db, "gpu", ids["A"], NOV1, NOV2)
        statement = project.partners_statement(db, "gpu", NOV1, NOV2)
        row = next(r for r in statement["partners"] if r["id"] == ids["A"])
        for key in ("revenue", "electricity", "net", "owed"):
            assert out["totals"][key] == row[key], key
        assert out["electricity"]["kwh"] == 80  # half of 80 kWh, two days
        assert out["electricity"]["project_kwh"] == 160
        assert out["totals"]["rental_usd"] == D("9.00")  # 3/4 of $6 a day
        assert out["totals"]["mining_usd"] == row["revenue"] - D("9.00")
        work = out["work"]
        # 48 h seen: 12 rented, 30 mining, 6 stopped -> of 2 days
        assert (work["rental_days"], work["mining_days"], work["idle_days"]) == (
            D("0.50"), D("1.25"), D("0.25"))
        assert work["worked_days"] == D("1.75") and work["elapsed_days"] == 2
        assert work["active_days"] == 2
        assert work["rental_pct"] == D("25.0") and work["mining_pct"] == D("62.5")
        rate = bhd_rate(db)
        [proj] = out["projects"]
        assert proj["id"] == p.id and proj["price"]["source"] == "tariff"
        assert proj["worked_days"] == D("1.75")
        assert proj["price"]["usd_per_kwh"] == D("0.10")
        assert proj["price"]["bhd_per_kwh"] == (D("0.10") / rate).quantize(D("0.000001"))
        assert out["electricity"]["cost_bhd"] == (row["electricity"] / rate).quantize(D("0.001"))
        assert out["electricity"]["effective_usd_per_kwh"] == D("0.100000")

    def test_two_cards_never_add_up_to_more_days_than_the_period(self, db, monkeypatch):
        """A partner in two projects: the days are their cards' average, not the sum."""
        _p, rig, ids = world(db)
        rig2 = device(db, "Rig 2")
        project.save_project(db, CTX, None, "Q", [{"name": "A", "amount_usd": "100"}], [rig2.id],
                             [])
        today_is(monkeypatch, NOV2 + timedelta(days=5))
        for day in (NOV1, NOV2):
            worked_day(db, rig, day, rental_h="24")
            worked_day(db, rig2, day, mining_h="12")
        work = partner_period.partner_period(db, "gpu", ids["A"], NOV1, NOV2)["work"]
        days = work["rental_days"] + work["mining_days"] + work["idle_days"]
        assert days == work["elapsed_days"] == 2
        assert (work["rental_days"], work["mining_days"], work["idle_days"]) == (1, D("0.50"),
                                                                               D("0.50"))

    def test_their_own_price_is_the_tariff_shown(self, db, monkeypatch):
        _p, rig, ids = world(db)
        tariff(db, "0.10")
        priced(db, monkeypatch, ids["B"], "0.05", on=NOV1)
        today_is(monkeypatch, NOV2)
        worked_day(db, rig, NOV1, rental_h="24")
        out = partner_period.partner_period(db, "gpu", ids["B"], NOV1, NOV1)
        [proj] = out["projects"]
        assert proj["price"]["source"] == "all" and proj["price"]["usd_per_kwh"] == D("0.05")
        assert out["electricity"]["effective_usd_per_kwh"] == D("0.050000")  # $2 for 40 kWh

    def test_today_counts_only_its_hours_gone(self, db, monkeypatch):
        _p, rig, ids = world(db)
        today_is(monkeypatch, NOV1)
        worked_day(db, rig, NOV1, rental_h="2")
        monkeypatch.setattr(partner_period, "utcnow",
                            lambda: local(6, day=1).replace(month=11))  # 06:00 in Bahrain
        work = partner_period.partner_period(db, "gpu", ids["A"], NOV1, NOV1)["work"]
        assert work["elapsed_days"] == D("0.25")
        assert work["rental_days"] == D("0.08") and work["idle_days"] == D("0.17")

    def test_no_such_partner(self, db):
        with pytest.raises(LookupError):
            partner_period.partner_period(db, "gpu", 10**9, NOV1, NOV2)


class TestInvoice:
    def test_a_month_is_the_1st_to_the_next_1st_and_matches_the_dues_line(self, db, monkeypatch):
        p, rig, ids = world(db)
        tariff(db, "0.10")
        today_is(monkeypatch, LATER)
        worked_day(db, rig, NOV1, rental_h="12", mining_h="6")
        worked_day(db, rig, NOV2, rental_h="24")
        assert invoice.default_period(db, "2026-11") == (NOV1, DEC1)
        inv = invoice.build(db, "gpu", ids["A"], NOV1, DEC1)
        line = dues.partner_months(db, "gpu", LATER)[ids["A"]]["2026-11"]
        assert inv["whole_month"] and inv["status"] == "open" and inv["number"] is None
        assert (inv["from"], inv["to"], inv["last"]) == ("2026-11-01", "2026-12-01", "2026-11-30")
        money = inv["money"]
        assert D(money["net_usd"]) == line["net_usd"] and D(money["total_usd"]) == line["due_usd"]
        # the statement adds up to the net paid, to the cent
        assert D(money["revenue_usd"]) - D(money["fees_usd"]) - D(money["electricity_usd"]) \
            - D(money["expenses_usd"]) == D(money["net_usd"])
        assert D(money["rental_usd"]) + D(money["mining_usd"]) == D(money["revenue_usd"])
        assert inv["month_name"] == {"ar": "نوفمبر 2026", "en": "November 2026"}
        assert inv["projects"][0]["id"] == p.id and inv["paid"] is None

    def test_other_dates_cover_exactly_those_days(self, db, monkeypatch):
        _p, rig, ids = world(db)
        today_is(monkeypatch, LATER)
        worked_day(db, rig, NOV1, rental_h="12")
        worked_day(db, rig, NOV2, rental_h="12")
        one = invoice.build(db, "gpu", ids["A"], NOV2, NOV2 + timedelta(days=1))
        assert not one["whole_month"] and one["money"]["adjustments"] == []
        assert one["days"] == 1 and D(one["money"]["revenue_usd"]) == D("7.50")  # 3/4 of $10

    def test_bad_periods_are_refused(self, db, monkeypatch):
        _p, _rig, ids = world(db)
        today_is(monkeypatch, LATER)
        for start, end in ((DEC1, NOV1), (NOV1, NOV1), (date(2027, 1, 1), date(2027, 2, 1)),
                           (date(2025, 1, 1), DEC1)):
            with pytest.raises(invoice.InvoiceError):
                invoice.build(db, "gpu", ids["A"], start, end)
        with pytest.raises(invoice.InvoiceError):
            invoice.default_period(db, "nov")

    def test_paying_a_month_keeps_its_invoice_final_and_undoing_brings_it_back(self, db,
                                                                               monkeypatch):
        _p, rig, ids = world(db)
        today_is(monkeypatch, LATER)
        worked_day(db, rig, NOV1, rental_h="12")
        rows = dues.pay_month(db, CTX, "gpu", ids["A"], "2026-11", LATER)
        saved = invoice.after_month_paid(db, CTX, "gpu", ids["A"], "2026-11", rows[0].reference,
                                         None)
        assert saved.number == f"INV-G-202611-{ids['A']:03d}" and saved.month == "2026-11"
        assert saved.data["status"] == "paid" and saved.data["paid"]["on"] == LATER.isoformat()
        assert saved.data["paid"]["usd"] == saved.data["money"]["total_usd"]
        assert saved.data["final"] and invoice.live(saved)  # paid, still following the books
        # a second invoice of the month gets its own number
        again = invoice.save(db, CTX, "gpu", ids["A"], NOV1, DEC1)
        assert again.number.endswith("-2")
        [first] = [x for x in invoice.listing(db, "gpu", ids["A"]) if x["id"] == saved.id]
        assert first["automatic"] and first["status"] == "paid" and first["live"]
        pdf = invoice_pdf.render(saved.data, "ar")
        assert pdf.startswith(b"%PDF") and len(pdf) > 10_000
        # a paid month's invoice follows the books too (the owner, 2026-12-01); the change after
        # the payment is settled on a later month, and the invoice says which
        worked_day(db, rig, NOV2, rental_h="12")
        moved = invoice.refresh(db, saved).data
        assert D(moved["money"]["net_usd"]) > D(first["net_usd"]) and moved["status"] == "paid"
        assert moved["moved"]["month"] == "2026-12" and D(moved["moved"]["usd"]) > 0
        distribution.undo_transaction(db, CTX, rows[0], "test")
        invoice.after_payment_undone(db, "gpu", ids["A"], rows[0].due_month, rows[0].reference)
        back = db.get(PartnerInvoice, saved.id)
        assert back.voided_at is None and back.payment_reference is None and invoice.live(back)
        assert back.data["status"] == "open" and back.data["number"] == saved.number
        assert D(back.data["money"]["net_usd"]) > D(first["net_usd"])  # NOV2 counted now

    def test_a_saved_invoice_follows_the_books_until_its_month_is_paid(self, db, monkeypatch):
        _p, rig, ids = world(db)
        today_is(monkeypatch, NOV2 + timedelta(days=3))
        worked_day(db, rig, NOV1, rental_h="12")
        row = invoice.save(db, CTX, "gpu", ids["A"], NOV1, DEC1)
        before = D(row.data["money"]["net_usd"])
        assert row.data["status"] == "running" and invoice.live(row)
        worked_day(db, rig, NOV2, rental_h="12")
        invoice.refresh(db, row)
        assert D(row.data["money"]["net_usd"]) > before
        assert row.data["number"] == row.number and row.data["updated_at"]

    def test_part_of_a_month_then_the_rest(self, db, monkeypatch):
        _p, rig, ids = world(db)
        today_is(monkeypatch, LATER)
        worked_day(db, rig, NOV1, rental_h="12")
        due = dues.partner_months(db, "gpu", LATER)[ids["A"]]["2026-11"]["due_usd"]
        with pytest.raises(dues.DueError):
            dues.pay_month(db, CTX, "gpu", ids["A"], "2026-11", LATER, due + 1)
        part = dues.pay_month(db, CTX, "gpu", ids["A"], "2026-11", LATER, D("1.00"))
        assert all(r.month_due_usd is None for r in part)
        line = dues.partner_months(db, "gpu", LATER)[ids["A"]]["2026-11"]
        assert line["status"] == "open" and line["open_usd"] == due - 1
        assert [(p["amount_usd"], p["closes"], p["early"]) for p in line["payments"]] == [
            (D("1.00"), False, False)]
        rest = dues.pay_month(db, CTX, "gpu", ids["A"], "2026-11", LATER)
        assert sum(r.amount_usd for r in rest) == due - 1
        line = dues.partner_months(db, "gpu", LATER)[ids["A"]]["2026-11"]
        assert line["status"] == "paid" and line["open_usd"] == 0 and line["paid_usd"] == due
        inv = invoice.build(db, "gpu", ids["A"], NOV1, DEC1)
        assert [p["closes"] for p in inv["payments"]] == [False, True] and inv["open_usd"] is None

    def test_a_withdrawal_before_the_due_date_stays_on_its_month(self, db, monkeypatch):
        _p, rig, ids = world(db)
        mid = NOV2 + timedelta(days=10)
        today_is(monkeypatch, mid)
        worked_day(db, rig, NOV1, rental_h="12")
        with pytest.raises(dues.DueError):  # the running month only in part
            dues.pay_month(db, CTX, "gpu", ids["A"], "2026-11", mid)
        so_far = dues.partner_months(db, "gpu", mid)[ids["A"]]["2026-11"]["open_usd"]
        with pytest.raises(dues.DueError):
            dues.pay_month(db, CTX, "gpu", ids["A"], "2026-11", mid, so_far + 1)
        dues.pay_month(db, CTX, "gpu", ids["A"], "2026-11", mid, D("2.00"), "  سفر  ")
        inv = invoice.build(db, "gpu", ids["A"], NOV1, DEC1)
        assert inv["due_on"] == "2026-12-01" and inv["days_left"] == (DEC1 - mid).days
        [early] = inv["payments"]
        assert early["early"] and early["notes"] == "سفر" and D(early["amount_usd"]) == 2
        assert D(inv["open_usd"]) == D(inv["money"]["total_usd"]) - 2
        assert invoice_pdf.render(inv, "ar").startswith(b"%PDF")
        # the month ends: what is due on the 1st is what is left after the withdrawal
        today_is(monkeypatch, LATER)
        line = dues.partner_months(db, "gpu", LATER)[ids["A"]]["2026-11"]
        assert line["status"] == "open" and line["open_usd"] == line["due_usd"] - 2
        assert line["due_on"] == DEC1

    def test_pdf_in_both_languages_with_expenses_and_two_projects(self, db, monkeypatch):
        _p, rig, ids = world(db)
        today_is(monkeypatch, LATER)
        worked_day(db, rig, NOV1, rental_h="12", mining_h="6")
        inv = invoice.build(db, "gpu", ids["A"], NOV1, DEC1)
        inv["expenses"] = [{"id": 1, "day": "2026-11-01", "category": "cooling",
                            "description": "مروحة", "amount_usd": "12.5"}]
        inv["projects"] = inv["projects"] * 2
        inv["money"]["adjustments"] = [{"type": "late", "month": "2026-10", "amount_usd": "1.25"}]
        for lang in ("ar", "en"):
            assert invoice_pdf.render(inv, lang).startswith(b"%PDF")
            assert invoice_pdf.render({**inv, "voided": True}, lang).startswith(b"%PDF")


class TestApi:
    def test_preview_save_list_pdf_and_void(self, api_conn, monkeypatch):
        gate = test_auth_api.TestActionPassword()
        strict, csrf = gate.setup_gate(api_conn)
        gate.set_password(strict, csrf)
        with strict.session() as s:
            _p, rig, ids = world(s)
            today_is(monkeypatch, LATER)
            worked_day(s, rig, NOV1, rental_h="12")
            s.commit()
        a, headers = ids["A"], {"X-CSRF-Token": csrf, "X-Action-Password": gate.ACTION}
        got = strict.client.get(f"/api/partners/{a}/period",
                                params={"kind": "gpu", "from": "2026-11-01", "to": "2026-11-30"})
        assert got.status_code == 200 and got.json()["electricity"]["kwh"] == "40.000"
        assert strict.client.get("/api/invoices/period", params={"month": "2026-11"}).json() == {
            "month": "2026-11", "from": "2026-11-01", "to": "2026-12-01"}
        body = {"kind": "gpu", "partner_id": a, "from": "2026-11-01", "to": "2026-12-01"}
        preview = strict.client.get("/api/invoices/preview", params=body)
        assert preview.status_code == 200 and preview.json()["number"] is None
        missing = strict.client.post("/api/invoices", json=body, headers={"X-CSRF-Token": csrf})
        assert missing.status_code == 428
        saved = strict.client.post("/api/invoices", json=body, headers=headers)
        assert saved.status_code == 201, saved.text
        row = saved.json()
        assert row["number"].startswith("INV-G-202611-") and row["data"]["number"] == row["number"]
        listed = strict.client.get("/api/invoices", params={"kind": "gpu", "partner_id": a}).json()
        assert [x["id"] for x in listed] == [row["id"]] and not listed[0]["automatic"]
        pdf = strict.client.get(f"/api/invoices/{row['id']}/pdf", params={"lang": "ar"})
        assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
        assert pdf.content.startswith(b"%PDF")
        assert "filename*=UTF-8''" in pdf.headers["content-disposition"]
        bad = strict.client.get("/api/invoices/preview", params={**body, "to": "2026-11-01"})
        assert bad.status_code == 422
        voided = strict.client.post(f"/api/invoices/{row['id']}/void", json={"reason": "خطأ"},
                                    headers=headers)
        assert voided.status_code == 200 and voided.json()["voided_at"]
        assert strict.client.get("/api/invoices/999999").status_code == 404

    def test_a_viewer_reads_but_cannot_save(self, api, monkeypatch):
        with api.session() as s:
            _p, rig, ids = world(s)
            today_is(monkeypatch, LATER)
            worked_day(s, rig, NOV1, rental_h="12")
            s.commit()
        csrf = logged_in(api, "v", Role.VIEWER)
        body = {"kind": "gpu", "partner_id": ids["A"], "from": "2026-11-01", "to": "2026-12-01"}
        assert api.client.get("/api/invoices/preview", params=body).status_code == 200
        r = api.client.post("/api/invoices", json=body, headers={"X-CSRF-Token": csrf})
        assert r.status_code == 403


class TestRealBill:
    def test_a_lower_real_bill_shows_as_a_credit_to_the_ticked_partners(self, db, monkeypatch):
        from tests import test_electricity_bill as eb

        p, _rig, ids = eb.world(db)  # $16 of electricity on the panel over DAY0-DAY1
        eb.enter(db, monkeypatch, p, ids, "12", who="AB")  # $4 under it: credited to A and B
        a = invoice.build(db, "gpu", ids["A"], NOV1, DEC1)
        [bill] = a["bills"]
        assert D(bill["bill_usd"]) == 12 and D(bill["panel_usd"]) == 16
        assert D(bill["gap_usd"]) == D(a["money"]["bill_usd"]) == D("-3.00")  # 75 % of -$4
        # the statement still adds up: panel electricity and the credit, then the net
        m = a["money"]
        assert (D(m["revenue_usd"]) - D(m["fees_usd"]) - D(m["electricity_usd"])
                - D(m["bill_usd"]) - D(m["expenses_usd"])) == D(m["net_usd"])
        assert invoice.build(db, "gpu", ids["C"], NOV1, DEC1)["bills"] == []  # not ticked
        for lang in ("ar", "en"):
            assert invoice_pdf.render(a, lang).startswith(b"%PDF")


@pytest.mark.usefixtures("with_fee")
class TestFeeOnInvoice:
    def test_the_fee_is_with_the_platform_fees_and_amounts_are_in_dinars_too(self, db,
                                                                              monkeypatch):
        _p, rig, ids = world(db)
        today_is(monkeypatch, LATER)
        worked_day(db, rig, NOV1, rental_h="12")
        dues.ensure_fees(db, CTX, "gpu", LATER)
        line = dues.partner_months(db, "gpu", LATER)[ids["A"]]["2026-11"]
        inv = invoice.build(db, "gpu", ids["A"], NOV1, DEC1)
        m = inv["money"]
        assert D(m["fixed_fee_usd"]) == dues.MONTHLY_FEE
        assert D(m["fees_usd"]) == D(m["platform_fees_usd"]) + dues.MONTHLY_FEE
        assert D(m["net_usd"]) == line["net_usd"] - dues.MONTHLY_FEE
        assert D(m["total_usd"]) == line["due_usd"]  # what is due, the fee taken off
        assert all(a["type"] != "fee" for a in m["adjustments"])
        assert D(m["revenue_usd"]) - D(m["fees_usd"]) - D(m["electricity_usd"]) \
            - D(m["bill_usd"]) - D(m["expenses_usd"]) == D(m["net_usd"])
        rate = inv["electricity"]["bhd_usd"]
        if rate is not None:
            assert D(m["net_bhd"]) == (D(m["net_usd"]) / D(rate)).quantize(D("0.001"))
            assert D(m["fixed_fee_bhd"]) == (dues.MONTHLY_FEE / D(rate)).quantize(D("0.001"))
        for lang in ("ar", "en"):
            assert invoice_pdf.render(inv, lang).startswith(b"%PDF")

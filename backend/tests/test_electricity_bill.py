"""The real electricity bill per project (the owner's rules of 2026-11-27): the gap between the
bill and the panel's figure for its period is split across the partners ticked on it by their
share of the project (renormalised among them), charged when the bill is higher and credited when
it is lower, on the period's last day. Every view shows the same figures."""

from datetime import UTC, date, datetime
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, select

from app.models import (
    AuditLog,
    DailyDevicePnl,
    ElectricityBill,
    FxRate,
    Partner,
    PartnerAllocation,
)
from app.models.common import DistributionNature, Role
from app.services import distribution, electricity, electricity_bill, partner_card, project, reports
from tests import test_auth_api
from tests.test_accounting import CTX, device
from tests.test_auth_api import logged_in
from tests.test_home import pnl
from tests.test_partner_price import today_is

pytestmark = pytest.mark.integration

DAY0 = date(2026, 11, 19)
DAY1 = date(2026, 11, 20)
DAY2 = date(2026, 11, 21)


def world(db):
    """Project P: A, B and C paid 300, 100 and 100 (60 %, 20 %, 20 %) for one rig. Two days of
    $8 electricity each ($16 on the panel for DAY0-DAY1), $10 mining a day."""
    rig = device(db, "Rig")
    p = project.save_project(db, CTX, None, "P", [{"name": "A", "amount_usd": "300"},
                                                 {"name": "B", "amount_usd": "100"},
                                                 {"name": "C", "amount_usd": "100"}], [rig.id], [])
    db.execute(delete(PartnerAllocation))
    ids = {n: db.scalars(select(Partner.id).where(Partner.name == n)).one() for n in "ABC"}
    for day in (DAY0, DAY1):
        pnl(db, rig, day, mining="10", elec="8", kwh_m="80")
        distribution.distribute_day(db, day, "allocate")
    return p, rig, ids


def realized(db, *days):
    out: dict[int, dict[str, D]] = {}
    for a in db.scalars(select(PartnerAllocation).where(
            PartnerAllocation.day.in_(days),
            PartnerAllocation.nature == DistributionNature.REALIZED)):
        row = out.setdefault(a.partner_id, dict.fromkeys(("electricity", "net", "bill"), D(0)))
        row["electricity"] += a.electricity_usd
        row["net"] += a.net_usd
        row["bill"] += a.electricity_bill_usd
    return out


def allocations(db):
    return sorted((a.day, a.asset_id, a.partner_id, a.nature.value, a.electricity_usd, a.net_usd,
                   a.electricity_bill_usd)
                  for a in db.scalars(select(PartnerAllocation)))


def enter(db, monkeypatch, p, ids, amount, currency="USD", who="AB", start=DAY0, end=DAY1):
    today_is(monkeypatch, DAY2)
    return electricity_bill.enter(db, CTX, p, start, end, D(amount), currency,
                                  [ids[n] for n in who])


class TestGap:
    def test_a_higher_bill_is_charged_to_the_ticked_partners_by_their_share(self, db, monkeypatch):
        p, _rig, ids = world(db)
        before = realized(db, DAY0, DAY1)
        enter(db, monkeypatch, p, ids, "20")  # $4 over the panel's $16
        after = realized(db, DAY0, DAY1)
        # A and B are 60 % and 20 % of the project: 75 % and 25 % between them.
        assert after[ids["A"]]["electricity"] - before[ids["A"]]["electricity"] == D(3)
        assert after[ids["A"]]["net"] - before[ids["A"]]["net"] == D(-3)
        assert after[ids["B"]]["electricity"] - before[ids["B"]]["electricity"] == D(1)
        assert after[ids["B"]]["net"] - before[ids["B"]]["net"] == D(-1)
        assert (after[ids["A"]]["bill"], after[ids["B"]]["bill"]) == (D(3), D(1))
        # C was not ticked: untouched.
        assert after[ids["C"]] == before[ids["C"]]
        # It lands on the period's last day, on the project's pool.
        pool = db.scalars(select(PartnerAllocation).where(
            PartnerAllocation.electricity_bill_usd != 0)).all()
        assert {a.day for a in pool} == {DAY1}
        assert len({a.asset_id for a in pool}) == 1

    def test_a_lower_bill_is_credited_back(self, db, monkeypatch):
        p, _rig, ids = world(db)
        before = realized(db, DAY0, DAY1)
        enter(db, monkeypatch, p, ids, "12")  # $4 under the panel's $16
        after = realized(db, DAY0, DAY1)
        assert after[ids["A"]]["net"] - before[ids["A"]]["net"] == D(3)
        assert after[ids["B"]]["net"] - before[ids["B"]]["net"] == D(1)
        assert after[ids["A"]]["electricity"] - before[ids["A"]]["electricity"] == D(-3)
        assert after[ids["C"]] == before[ids["C"]]

    def test_all_ticked_by_default_split_by_project_share(self, db, monkeypatch):
        p, _rig, ids = world(db)
        before = realized(db, DAY0, DAY1)
        enter(db, monkeypatch, p, ids, "21", who="ABC")  # $5 gap: 60/20/20
        after = realized(db, DAY0, DAY1)
        assert [after[ids[n]]["bill"] for n in "ABC"] == [D(3), D(1), D(1)]
        assert sum((after[i]["net"] - before[i]["net"] for i in ids.values()), D(0)) == D(-5)

    def test_largest_remainder_at_storage_precision(self, db, monkeypatch):
        p, _rig, ids = world(db)
        enter(db, monkeypatch, p, ids, "16.00000001", who="ABC")
        parts = [realized(db, DAY1)[ids[n]]["bill"] for n in "ABC"]
        assert sum(parts, D(0)) == D("0.00000001")
        assert sorted(parts) == [D(0), D(0), D("0.00000001")]

    def test_local_is_turned_into_usd_at_the_stored_rate(self, db, monkeypatch):
        p, _rig, ids = world(db)
        db.execute(delete(FxRate).where(FxRate.base == "LOCAL"))
        db.add(FxRate(base="LOCAL", quote="USD", rate=D("2.65"), source="test",
                      as_of=datetime(2026, 11, 1, tzinfo=UTC)))
        db.flush()
        bill = enter(db, monkeypatch, p, ids, "8", "LOCAL")
        assert bill.amount_usd == D("21.2")
        assert sum((r["bill"] for r in realized(db, DAY1).values()), D(0)) == D("5.2")

    def test_local_with_no_rate_is_refused(self, db, monkeypatch):
        p, _rig, ids = world(db)
        db.execute(delete(FxRate).where(FxRate.base == "LOCAL"))
        with pytest.raises(electricity_bill.BillError):
            enter(db, monkeypatch, p, ids, "8", "LOCAL")

    def test_preview_matches_what_is_saved(self, db, monkeypatch):
        p, _rig, ids = world(db)
        today_is(monkeypatch, DAY2)
        got = electricity_bill.preview(db, p, DAY0, DAY1, D(20), "USD", [ids["A"], ids["B"]])
        assert (got["panel_usd"], got["bill_usd"], got["gap_usd"]) == (D(16), D(20), D(4))
        assert {s["partner_id"]: s["gap_usd"] for s in got["partners"]} == {
            ids["A"]: D(3), ids["B"]: D(1)}
        assert {s["partner_id"]: s["percent"] for s in got["partners"]} == {
            ids["A"]: D(75), ids["B"]: D(25)}


class TestRules:
    def test_overlapping_periods_are_refused(self, db, monkeypatch):
        p, _rig, ids = world(db)
        enter(db, monkeypatch, p, ids, "20")
        with pytest.raises(electricity_bill.BillError):
            enter(db, monkeypatch, p, ids, "5", start=DAY1, end=DAY2)
        with pytest.raises(electricity_bill.BillError):
            enter(db, monkeypatch, p, ids, "5", start=date(2026, 11, 1), end=DAY0)
        enter(db, monkeypatch, p, ids, "5", start=DAY2, end=DAY2)  # the next day is fine

    def test_a_voided_bill_does_not_block_its_period(self, db, monkeypatch):
        p, _rig, ids = world(db)
        bill = enter(db, monkeypatch, p, ids, "20")
        electricity_bill.void(db, CTX, bill, "wrong amount")
        enter(db, monkeypatch, p, ids, "18")

    def test_refusals(self, db, monkeypatch):
        p, _rig, ids = world(db)
        for args in ((DAY1, DAY0, "20", "USD", "AB"),     # ends before it starts
                     (DAY0, DAY1, "0", "USD", "AB"),      # nothing
                     (DAY0, DAY1, "20", "EUR", "AB"),     # an unknown currency
                     (DAY0, DAY1, "20", "USD", ""),       # nobody
                     (DAY0, date(2026, 11, 30), "20", "USD", "AB")):  # ends after today
            with pytest.raises(electricity_bill.BillError):
                enter(db, monkeypatch, p, ids, args[2], args[3], args[4], args[0], args[1])
        stranger = Partner(code="Z9", name="Z")
        db.add(stranger)
        db.flush()
        with pytest.raises(electricity_bill.BillError):
            electricity_bill.enter(db, CTX, p, DAY0, DAY1, D(20), "USD", [stranger.id])

    def test_voiding_returns_everyone_to_before_and_is_audited(self, db, monkeypatch):
        p, _rig, ids = world(db)
        before = allocations(db)
        bill = enter(db, monkeypatch, p, ids, "20")
        assert allocations(db) != before
        with pytest.raises(electricity_bill.BillError):
            electricity_bill.void(db, CTX, bill, "  ")
        electricity_bill.void(db, CTX, bill, "entered twice")
        assert allocations(db) == before
        assert bill.voided_at is not None and bill.void_reason == "entered twice"
        with pytest.raises(electricity_bill.BillError):
            electricity_bill.void(db, CTX, bill, "again")
        actions = [a.action for a in db.scalars(select(AuditLog).where(
            AuditLog.entity_type == "electricity_bill", AuditLog.entity_id == str(bill.id)))]
        assert sorted(actions) == ["create", "void"]

    def test_recompute_is_idempotent(self, db, monkeypatch):
        p, _rig, ids = world(db)
        bill = enter(db, monkeypatch, p, ids, "20")
        once = allocations(db)
        for day in (DAY0, DAY1, DAY0, DAY1):  # what a recompute does to the allocations
            distribution.distribute_day(db, day, "allocate")
        assert allocations(db) == once
        # A full recompute rebuilds the panel's days from what it holds; the gap follows them
        # and a second run changes nothing.
        distribution.recompute_range(db, CTX, DAY0, DAY1)
        twice = allocations(db)
        distribution.recompute_range(db, CTX, DAY0, DAY1)
        assert allocations(db) == twice
        assert sum((r[6] for r in twice), D(0)) == bill.amount_usd - electricity_bill.panel_usd(
            db, p.id, DAY0, DAY1)

    def test_the_gap_follows_the_panel_figure_on_recompute(self, db, monkeypatch):
        """The bill is the truth: when the panel's figure for the period moves, the gap moves
        with it, so the period still costs exactly the bill."""
        p, rig, ids = world(db)
        enter(db, monkeypatch, p, ids, "20")
        db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.day == DAY0))
        pnl(db, rig, DAY0, mining="10", elec="9", kwh_m="90")  # the panel now says $17
        distribution.distribute_day(db, DAY0, "allocate")
        electricity_bill.redistribute(db, DAY1)
        assert sum((r["bill"] for r in realized(db, DAY1).values()), D(0)) == D(3)


class TestEveryViewAgrees:
    def test_statement_card_reports_and_bill_table(self, db, monkeypatch):
        p, _rig, ids = world(db)
        today_is(monkeypatch, DAY2)
        before = project.partners_statement(db, "gpu", DAY0, DAY2)
        parts_before = reports.daily_rows(db, DAY0, DAY2, kind="gpu")["totals"]["partner_parts"]
        enter(db, monkeypatch, p, ids, "20")
        statement = project.partners_statement(db, "gpu", DAY0, DAY2)
        rows = {r["id"]: r for r in statement["partners"]}
        was = {r["id"]: r for r in before["partners"]}
        assert rows[ids["A"]]["electricity"] - was[ids["A"]]["electricity"] == D(3)
        assert rows[ids["A"]]["net"] - was[ids["A"]]["net"] == D(-3)
        assert rows[ids["A"]]["owed"] - was[ids["A"]]["owed"] == D(-3)
        assert rows[ids["B"]]["owed"] - was[ids["B"]]["owed"] == D(-1)
        assert rows[ids["C"]]["owed"] == was[ids["C"]]["owed"]
        assert (rows[ids["A"]]["electricity_bill"], rows[ids["B"]]["electricity_bill"],
                rows[ids["C"]]["electricity_bill"]) == (D(3), D(1), D(0))
        assert rows[ids["A"]]["projects"][0]["electricity_bill"] == D(3)
        assert rows[ids["A"]]["electricity_bill_owed"] == D(3)
        assert statement["totals"]["electricity_bill"] == D(4)

        for pid in ids.values():  # the card over the whole history is the statement's
            card = partner_card.card(db, pid, "gpu")
            for key in ("electricity", "net", "owed", "electricity_bill",
                        "electricity_bill_owed"):
                assert card["totals"][key] == rows[pid][key], key

        report = reports.daily_rows(db, DAY0, DAY2, kind="gpu")
        parts = report["totals"]["partner_parts"]
        for pid in ids.values():
            # The page shows cents that add up (largest remainder), the report the stored
            # figures: the same money, and the bill moved both by exactly the same.
            for key in ("electricity", "net"):
                assert abs(parts[pid][key] - rows[pid][key]) < D("0.01"), key
                assert parts[pid][key] - parts_before[pid][key] == rows[pid][key] - was[pid][key]
        assert report["totals"]["electricity_cost"] == D(20)  # the bill, not the panel's $16
        assert report["electricity_bill_gap"] == D(4)
        assert report["totals"]["net_profit_actual"] == sum(
            (parts[pid]["net"] for pid in parts), D(0))
        machines = sum((m["electricity_cost"] for m in report["machines"]), D(0))
        assert machines + report["electricity_bill_gap"] == report["totals"]["electricity_cost"]
        [day1] = [r for r in report["rows"] if r["day"] == DAY1]
        assert (day1["electricity_cost"], day1["electricity_bill_gap"]) == (D(12), D(4))
        [proj] = [r for r in report["projects"] if r["project_id"] == p.id]
        assert proj["electricity_cost"] == D(20)

        [bill_row] = electricity.bill(db, "gpu")
        assert bill_row["cost_usd"] == D(20)  # «التكلفة» is the bill
        assert (bill_row["panel_cost_usd"], bill_row["gap_usd"]) == (D(16), D(4))
        assert bill_row["due_usd"] == D(20)
        assert sum((rows[pid]["electricity_bill"] for pid in ids.values()), D(0)) == \
            bill_row["gap_usd"]
        assert [x["percent"] for x in bill_row["partners"]] == [D(60), D(20), D(20)]
        # The dashboard keeps the panel's measured figure.
        assert reports.daily_rows(db, DAY0, DAY2, bills=False)["totals"][
            "electricity_cost"] == D(16)

    def test_paying_the_bill_settles_the_real_amount(self, db, monkeypatch):
        p, _rig, ids = world(db)
        enter(db, monkeypatch, p, ids, "20")
        project.pay_electricity(db, CTX, p, DAY2)
        [bill_row] = electricity.bill(db, "gpu")
        assert (bill_row["paid_usd"], bill_row["due_usd"]) == (D(20), D(0))
        assert project.unsettled(db, p)[1] == D(0)

    def test_the_bill_list(self, db, monkeypatch):
        p, _rig, ids = world(db)
        bill = enter(db, monkeypatch, p, ids, "20")
        [listed] = electricity_bill.listing(db, [p.id])
        assert (listed["id"], listed["project_id"], listed["amount_usd"], listed["gap_usd"],
                listed["panel_usd"]) == (bill.id, p.id, D(20), D(4), D(16))
        assert {x["partner_id"]: x["gap_usd"] for x in listed["partners"]} == {
            ids["A"]: D(3), ids["B"]: D(1)}
        electricity_bill.void(db, CTX, bill, "wrong")
        [listed] = electricity_bill.listing(db, [p.id])
        assert listed["voided_at"] is not None and listed["void_reason"] == "wrong"
        assert listed["gap_usd"] is None


class TestApi:
    def test_entering_and_voiding_need_the_action_password(self, api_conn, monkeypatch):
        gate = test_auth_api.TestActionPassword()
        strict, csrf = gate.setup_gate(api_conn)
        gate.set_password(strict, csrf)
        monkeypatch.setattr("app.services.accounting.business_today", lambda _db: DAY2)
        with strict.session() as s:
            p, _rig, ids = world(s)
            s.commit()
            project_id, a, b = p.id, ids["A"], ids["B"]
        body = {"project_id": project_id, "period_start": str(DAY0), "period_end": str(DAY1),
                "amount": "20", "currency": "USD", "partner_ids": [a, b]}
        preview = strict.client.get("/api/electricity-bills/preview", params={
            "project_id": project_id, "period_start": str(DAY0), "period_end": str(DAY1),
            "amount": "20", "currency": "USD", "partner_ids": [a, b]})
        assert preview.status_code == 200, preview.text
        assert preview.json()["gap_usd"] == "4.00000000"
        missing = strict.client.post("/api/electricity-bills", json=body,
                                     headers={"X-CSRF-Token": csrf})
        assert (missing.status_code, missing.json()["detail"]) == (428, "action_password_required")
        full = {"X-CSRF-Token": csrf, "X-Action-Password": gate.ACTION}
        done = strict.client.post("/api/electricity-bills", json=body, headers=full)
        assert done.status_code == 201, done.text
        bill_id = done.json()["id"]
        again = strict.client.post("/api/electricity-bills", json=body, headers=full)
        assert again.status_code == 422
        page = strict.client.get("/api/electricity/overview", params={"kind": "gpu", "days": 7})
        assert page.status_code == 200, page.text
        [row] = page.json()["bill"]
        assert (row["cost_usd"], row["gap_usd"]) == ("20.00000000", "4.00000000")
        assert [b["id"] for b in page.json()["bills"]] == [bill_id]
        url = f"/api/electricity-bills/{bill_id}/void"
        nope = strict.client.post(url, json={"reason": "x"}, headers={"X-CSRF-Token": csrf})
        assert nope.status_code == 428
        voided = strict.client.post(url, json={"reason": "wrong"}, headers=full)
        assert voided.status_code == 200, voided.text
        with strict.session() as s:
            assert s.get(ElectricityBill, bill_id).void_reason == "wrong"

    def test_a_viewer_cannot_enter_a_bill(self, api):
        csrf = logged_in(api, "v", Role.VIEWER)
        got = api.client.post("/api/electricity-bills", json={
            "project_id": 1, "period_start": str(DAY0), "period_end": str(DAY1), "amount": "20",
            "currency": "USD", "partner_ids": [1]}, headers={"X-CSRF-Token": csrf})
        assert got.status_code == 403


class TestFixRound1:
    @pytest.mark.parametrize("amount", ["14", "7"])  # the panel says $10 for November
    def test_dues_clear_once_the_real_bill_is_paid_in_full(self, db, monkeypatch, amount):
        """I1: the dues page's electricity is the bill table's, so paying the real bill (higher
        or lower than the panel's figure) in full clears the banner's electricity."""
        from app.services import dues
        from tests import test_dues_banner

        p, _rig, today, x, y = test_dues_banner.world(db, monkeypatch)
        electricity_bill.enter(db, CTX, p, date(2026, 11, 1), date(2026, 11, 30), D(amount),
                               "USD", [x, y])
        [power] = dues.banner(db, "gpu")["due"]["electricity"]
        [row] = electricity.bill(db, "gpu")
        assert power["due_usd"] == row["due_usd"] == D(amount)
        assert not power["settled"]
        project.pay_electricity(db, CTX, p, today)
        due = dues.banner(db, "gpu")["due"]
        assert due is not None  # the partners are still owed their profit
        [power] = due["electricity"]
        assert power["settled"]
        assert electricity.bill(db, "gpu")[0]["due_usd"] == 0

    def test_a_recompute_that_stops_inside_a_period_lands_the_gap_again(self, db, monkeypatch):
        """I3: the October bill (1-31 Oct) is entered; the owner recomputes 1-15 Oct after fixing
        data. 31 Oct is redistributed, so October still costs exactly the bill."""
        rig = device(db, "Rig")
        p = project.save_project(db, CTX, None, "P", [{"name": "A", "amount_usd": "300"},
                                                     {"name": "B", "amount_usd": "100"}],
                                 [rig.id], [])
        ids = [db.scalars(select(Partner.id).where(Partner.name == n)).one() for n in "AB"]
        oct10, oct31 = date(2026, 10, 10), date(2026, 10, 31)
        for day in (oct10, oct31):
            pnl(db, rig, day, mining="10", elec="8", kwh_m="80")
            distribution.distribute_day(db, day, "allocate")
        today_is(monkeypatch, date(2026, 11, 20))
        bill = electricity_bill.enter(db, CTX, p, date(2026, 10, 1), oct31, D(20), "USD", ids)
        assets = distribution.project_asset_ids(db, p.id)
        before = electricity_bill.panel_usd(db, p.id, date(2026, 10, 1), oct31)
        assert before + electricity_bill.gap_usd(db, assets) == D(20)
        # The recompute rebuilds 10 Oct from what the panel holds (no readings: no cost).
        distribution.recompute_range(db, CTX, date(2026, 10, 1), date(2026, 10, 15))
        after = electricity_bill.panel_usd(db, p.id, date(2026, 10, 1), oct31)
        assert after != before
        assert after + electricity_bill.gap_usd(db, assets) == bill.amount_usd
        [row] = electricity.bill(db, "gpu")
        assert row["cost_usd"] == D(20)

    def test_the_all_time_tab_matches_the_daily_report(self, db, monkeypatch):
        """I2: the reports page's all-time tab carries the gap as the daily report does."""
        from app.core.timeutil import utcnow
        from app.services import home

        p, _rig, ids = world(db)
        enter(db, monkeypatch, p, ids, "20")
        view = home.all_time(db, "gpu", utcnow())
        report = reports.daily_rows(db, view["from"], view["to"], kind="gpu")
        assert view["electricity_bill_gap"] == report["electricity_bill_gap"] == D(4)
        assert view["totals"]["electricity"] == report["totals"]["electricity_cost"] == D(20)
        assert view["totals"]["net"] == report["totals"]["net_profit_actual"]
        items = view["items"]
        assert sum((i["electricity"] for i in items), D(0)) + view["electricity_bill_gap"] == \
            view["totals"]["electricity"]
        assert sum((i["net"] for i in items), D(0)) - view["pool"] - view[
            "electricity_bill_gap"] == view["totals"]["net"]

    def test_the_report_rows_shared_costs_and_gap_make_the_totals(self, db, monkeypatch):
        """I2: the machine rows plus the shared costs plus the gap line equal the totals."""
        p, _rig, ids = world(db)
        enter(db, monkeypatch, p, ids, "12")  # a credit of $4
        report = reports.daily_rows(db, DAY0, DAY2, kind="gpu")
        machines = report["machines"]
        gap = report["electricity_bill_gap"]
        assert gap == D(-4)
        assert sum((m["electricity_cost"] for m in machines), D(0)) + gap == \
            report["totals"]["electricity_cost"]
        assert sum((m["net_profit_actual"] for m in machines), D(0)) - report["shared_costs"] \
            - gap == report["totals"]["net_profit_actual"]
        assert reports.day_detail(db, DAY1, "gpu")["electricity_bill_gap"] == D(-4)
        assert reports.day_detail(db, DAY0, "gpu")["electricity_bill_gap"] == 0

    def test_rows_made_on_the_pool_carry_the_ownership_percent(self, db, monkeypatch):
        p, _rig, ids = world(db)
        enter(db, monkeypatch, p, ids, "20")
        pool = electricity_bill.pool_asset(db, p.id)
        rows = {a.partner_id: a.percent for a in db.scalars(select(PartnerAllocation).where(
            PartnerAllocation.asset_id == pool.id, PartnerAllocation.day == DAY1,
            PartnerAllocation.nature == DistributionNature.REALIZED))}
        assert rows == {ids["A"]: D(60), ids["B"]: D(20)}

    def test_a_bill_whose_pool_is_gone_says_so(self, db, monkeypatch):
        from app.core.timeutil import utcnow

        p, _rig, ids = world(db)
        enter(db, monkeypatch, p, ids, "20")
        electricity_bill.pool_asset(db, p.id).archived_at = utcnow()
        db.flush()
        [listed] = electricity_bill.listing(db, [p.id])
        assert listed["not_landed"] is True
        assert (listed["gap_usd"], listed["panel_usd"]) == (None, None)

    def test_the_preview_flags_a_partner_who_joined_after_the_period(self, db, monkeypatch):
        from app.models import Asset, Contribution

        p, _rig, ids = world(db)
        for c in db.scalars(select(Contribution).join(Asset, Asset.id == Contribution.asset_id)
                            .where(Asset.project_id == p.id)):
            c.contributed_on = DAY2 if c.partner_id == ids["C"] else DAY0
        db.flush()
        today_is(monkeypatch, DAY2)
        got = electricity_bill.preview(db, p, DAY0, DAY1, D(20), "USD", list(ids.values()))
        assert {s["partner_id"]: s["joined_after"] for s in got["partners"]} == {
            ids["A"]: False, ids["B"]: False, ids["C"]: True}

"""Monthly dues (the owner's rules of 2026-11-28): each month is paid on its own, on the dues page.

The months of a partner add up to what the partners page owes them, to the cent; «تم الدفع» pays
one ended month; a paid month stays closed (a later change shows on a later month); a loss month
comes off the next positive month; payments that name no month pay the oldest months first."""

from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, select

from app.models import AuditLog, DailyDevicePnl, Partner, PartnerAllocation, PartnerTransaction
from app.models.common import Role, WithdrawalKind
from app.services import accounting, distribution, dues, partner_card, project, reports
from tests import test_auth_api
from tests.test_accounting import CTX, device
from tests.test_auth_api import logged_in
from tests.test_home import pnl

pytestmark = pytest.mark.integration

OCT_30, OCT_31 = date(2026, 10, 30), date(2026, 10, 31)
NOV, DEC, JAN = date(2026, 11, 20), date(2026, 12, 10), date(2027, 1, 7)
TODAY = date(2027, 1, 12)  # January runs; November and December have ended


def world(db, monkeypatch, days, *, today=TODAY, owners=(("X", "600"), ("Y", "400"))):
    """A project of partners (by contribution) and one rig with the given (day, mining,
    electricity) results, each day distributed. Business "today" is `today`."""
    rig = device(db, "Rig")
    p = project.save_project(db, CTX, None, "P", [{"name": n, "amount_usd": a} for n, a in owners],
                             [rig.id], [])
    db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id))
    db.execute(delete(PartnerAllocation))
    monkeypatch.setattr(accounting, "business_today", lambda _db: today)
    for day, mining, elec in days:
        add_day(db, rig, day, mining, elec)
    ids = [db.scalars(select(Partner.id).where(Partner.name == n)).one() for n, _a in owners]
    return p, rig, ids


def add_day(db, rig, day, mining, elec):
    pnl(db, rig, day, mining=mining, elec=elec)
    distribution.distribute_day(db, day, "allocate")


def lines_of(db, pid, kind="gpu"):
    return dues.partner_months(db, kind)[pid]


def page_owed(db, kind="gpu"):
    today = accounting.business_today(db)
    return {r["id"]: r["owed"] for r in project.partners_statement(db, kind, today, today)
            ["partners"]}


def page_paid(db, kind="gpu"):
    """All payments of each partner, in cents as the page counts them."""
    start = date(2026, 1, 1)
    statement = project.partners_statement(db, kind, start, accounting.business_today(db))
    return {r["id"]: r["paid"] for r in statement["partners"]}


def assert_months_add_up(db, kind="gpu"):
    """Sum over the months of each due, less all payments = the page's (and card's) owed, and
    what is open on the months adds up to it too."""
    owed, paid = page_owed(db, kind), page_paid(db, kind)
    months = dues.partner_months(db, kind)
    assert set(months) == set(owed)
    for pid, rows in months.items():
        assert sum(r["due_usd"] for r in rows.values()) - paid[pid] == owed[pid], pid
        assert sum(r["open_usd"] for r in rows.values()) == owed[pid], pid
        assert partner_card.card(db, pid, kind)["totals"]["owed"] == owed[pid]


ODD_DAYS = [(OCT_31, "10.017", "1.003"), (NOV, "110.0333", "10.0071"),
            (DEC, "33.3349", "3.0007"), (JAN, "21.1111", "2.2229")]


class TestTheMonths:
    def test_month_dues_add_up_to_the_all_time_owed_to_the_cent(self, db, monkeypatch):
        p, rig, (x, y, z) = world(db, monkeypatch, ODD_DAYS,
                                  owners=(("X", "333"), ("Y", "333"), ("Z", "334")))
        assert_months_add_up(db)
        # and still after a month is paid, an old "pay everything" press and a withdrawal
        dues.pay_month(db, CTX, "gpu", x, "2026-11")
        distribution.settle_partner(db, CTX, y, "gpu", TODAY, D("7.77"))
        distribution.record_transaction(db, CTX, partner_id=z, project_id=p.id,
                                        kind=WithdrawalKind.WITHDRAWAL, amount_usd=D("1.234"),
                                        occurred_on=TODAY)
        add_day(db, rig, date(2026, 11, 29), "0.0457", "0")  # a late reward on paid November
        assert_months_add_up(db)
        # each month's figure is its own: November with the October day, then December's
        for pid in (x, y, z):
            rows = lines_of(db, pid)
            assert list(rows) == ["2026-11", "2026-12", "2027-01"]
            assert all(r["profit_usd"] == r["profit_usd"].quantize(D("0.01"))
                       for r in rows.values())

    def test_the_october_days_roll_into_november(self, db, monkeypatch):
        _p, _rig, (x, y) = world(db, monkeypatch, [(OCT_30, "20", "0"), (OCT_31, "30", "0"),
                                                   (NOV, "50", "0")], today=date(2026, 12, 3))
        got = dues.monthly(db, "gpu")
        assert [b["month"] for b in got["months"]] == ["2026-12", "2026-11"]
        november = got["months"][1]
        assert november["from"] is None and not november["running"]
        assert {r["id"]: r["profit_usd"] for r in november["partners"]} == {
            x: D("60.00"), y: D("40.00")}
        assert got["months"][0]["running"] and got["months"][0]["partners"] == []
        assert got["open_count"] == 2 and got["open_usd"] == 100

    def test_paying_a_month_leaves_the_others_open(self, db, monkeypatch):
        p, _rig, (x, y) = world(db, monkeypatch, [(NOV, "110", "10"), (DEC, "60", "10")])
        before = lines_of(db, x)
        rows = dues.pay_month(db, CTX, "gpu", x, "2026-11", date(2027, 1, 5))
        assert [(r.kind, r.amount_usd, r.due_month, r.month_due_usd, r.project_id)
                for r in rows] == [(WithdrawalKind.SETTLEMENT, D("61.00"), date(2026, 11, 1),
                                    D("61.00"), p.id)]
        mine = lines_of(db, x)
        assert (mine["2026-11"]["status"], mine["2026-11"]["paid_on"]) == (
            "paid", date(2027, 1, 5))
        assert mine["2026-11"]["open_usd"] == 0
        assert mine["2026-12"] == before["2026-12"] and mine["2026-12"]["status"] == "open"
        assert mine["2026-12"]["open_usd"] == D("31.00")  # 36 - 5: the electricity is halved
        assert lines_of(db, y)["2026-11"]["status"] == "open"
        with pytest.raises(dues.DueError, match="already paid"):
            dues.pay_month(db, CTX, "gpu", x, "2026-11")
        got = dues.monthly(db, "gpu")
        assert got["open_count"] == 3  # X December, Y November and December
        assert_months_add_up(db)

    def test_a_running_month_is_paid_only_in_part(self, db, monkeypatch):
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10"), (JAN, "50", "0")])
        assert lines_of(db, x)["2027-01"]["status"] == "running"
        with pytest.raises(dues.DueError, match="in part"):
            dues.pay_month(db, CTX, "gpu", x, "2027-01")
        with pytest.raises(dues.DueError, match="not started"):
            dues.pay_month(db, CTX, "gpu", x, "2027-02", amount=D("1"))
        with pytest.raises(dues.DueError, match="future"):
            dues.pay_month(db, CTX, "gpu", x, "2026-11", date(2027, 1, 13))
        assert db.scalars(select(PartnerTransaction)).all() == []

    def test_a_late_adjustment_on_a_paid_month_shows_on_the_current_month(self, db,
                                                                          monkeypatch):
        _p, rig, (x, y) = world(db, monkeypatch, [(NOV, "110", "10"), (DEC, "50", "0")],
                                today=date(2026, 12, 12))
        dues.pay_month(db, CTX, "gpu", x, "2026-11")
        add_day(db, rig, date(2026, 11, 30), "5", "0")  # a late pool reward for November
        mine = lines_of(db, x)
        november, december = mine["2026-11"], mine["2026-12"]
        assert (november["status"], november["due_usd"], november["open_usd"]) == (
            "paid", D("61.00"), 0)
        assert november["profit_usd"] == D("64.00")  # the figure moved; the month stays closed
        assert december["status"] == "running"
        assert december["lines"] == [{"type": "late", "month": "2026-11",
                                      "amount_usd": D("3.00")}]
        assert december["due_usd"] == D("30.00") + 3
        # Y's November wasn't paid: it simply grew
        assert lines_of(db, y)["2026-11"]["due_usd"] == D("41.00")
        assert_months_add_up(db)
        # once December has ended and is paid, the adjustment is paid with it, not again later
        monkeypatch.setattr(accounting, "business_today", lambda _db: date(2027, 1, 2))
        rows = dues.pay_month(db, CTX, "gpu", x, "2026-12")
        assert sum(r.amount_usd for r in rows) == D("33.00")
        mine = lines_of(db, x)
        assert mine["2027-01"]["lines"] == [] and mine["2026-12"]["status"] == "paid"
        assert_months_add_up(db)

    def test_a_loss_month_comes_off_the_next_positive_month(self, db, monkeypatch):
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10"), (DEC, "0", "20"),
                                                    (JAN, "50", "0")], today=date(2027, 2, 3))
        mine = lines_of(db, x)
        december, january = mine["2026-12"], mine["2027-01"]
        assert december["profit_usd"] == D("-10.00")  # X's half of the electricity
        assert december["status"] == "loss" and december["due_usd"] == 0
        assert december["lines"] == [{"type": "moved", "month": "2027-01",
                                       "amount_usd": D("10.00")}]
        assert january["lines"] == [{"type": "loss", "month": "2026-12", "amount_usd": D("-10.00")}]
        assert (january["profit_usd"], january["due_usd"], january["status"]) == (
            D("30.00"), D("20.00"), "open")
        assert mine["2026-11"]["due_usd"] == D("61.00")  # an earlier month isn't touched
        with pytest.raises(dues.DueError, match="loss"):
            dues.pay_month(db, CTX, "gpu", x, "2026-12")
        rows = dues.pay_month(db, CTX, "gpu", x, "2027-01")
        assert sum(r.amount_usd for r in rows) == D("20.00")
        assert_months_add_up(db)

    def test_a_loss_with_nothing_positive_after_it_waits(self, db, monkeypatch):
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10"), (DEC, "0", "20")])
        december = lines_of(db, x)["2026-12"]
        assert (december["status"], december["due_usd"]) == ("loss", D("-10.00"))
        assert lines_of(db, x)["2026-11"]["status"] == "open"  # never taken off an earlier month
        assert_months_add_up(db)

    def test_an_old_payment_without_a_month_fills_the_oldest_months_first(self, db, monkeypatch):
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10"), (DEC, "60", "10")])
        distribution.settle_partner(db, CTX, x, "gpu", date(2026, 12, 2), D("65"))
        mine = lines_of(db, x)
        assert (mine["2026-11"]["status"], mine["2026-11"]["paid_usd"]) == ("settled", D("61.00"))
        assert (mine["2026-12"]["status"], mine["2026-12"]["paid_usd"],
                mine["2026-12"]["open_usd"]) == ("open", D("4.00"), D("27.00"))
        rows = dues.pay_month(db, CTX, "gpu", x, "2026-12")
        assert sum(r.amount_usd for r in rows) == D("27.00")
        assert lines_of(db, x)["2026-12"]["due_usd"] == D("31.00")  # 4 of it paid before
        assert_months_add_up(db)

    def test_undoing_a_payment_reopens_the_month(self, db, monkeypatch):
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10")])
        rows = dues.pay_month(db, CTX, "gpu", x, "2026-11")
        distribution.undo_transaction(db, CTX, rows[0], "a mistake")
        november = lines_of(db, x)["2026-11"]
        assert (november["status"], november["open_usd"]) == ("open", D("61.00"))
        assert_months_add_up(db)

    def test_a_month_paid_over_two_projects_is_one_press(self, db, monkeypatch):
        p, rig, (x, _y) = world(db, monkeypatch, [])
        rig2 = device(db, "Rig-2")
        q = project.save_project(db, CTX, None, "Q", [{"name": "X", "amount_usd": "100"}],
                                 [rig2.id], [])
        db.execute(delete(DailyDevicePnl))
        pnl(db, rig2, NOV, mining="7")
        add_day(db, rig, NOV, "110", "10")
        rows = dues.pay_month(db, CTX, "gpu", x, "2026-11")
        assert {r.project_id: r.amount_usd for r in rows} == {p.id: D("61.00"), q.id: D("7.00")}
        assert len({r.reference for r in rows}) == 1
        distribution.undo_transaction(db, CTX, rows[1], "a mistake")  # undoes both
        assert lines_of(db, x)["2026-11"]["open_usd"] == D("68.00")


class TestOtherViews:
    def test_the_partners_page_on_a_month(self, db, monkeypatch):
        _p, _rig, (x, y) = world(db, monkeypatch, [(NOV, "110", "10"), (DEC, "60", "10"),
                                                   (JAN, "20", "0")])
        dues.pay_month(db, CTX, "gpu", x, "2026-11")
        statement = project.partners_statement(db, "gpu", date(2026, 12, 1), date(2026, 12, 31))
        dues.month_view(db, "gpu", "2026-12", statement)
        rows = {r["id"]: r for r in statement["partners"]}
        assert (rows[x]["owed"], rows[x]["month"]["status"]) == (D("31.00"), "open")
        assert rows[x]["all_owed"] == D("43.00")  # December and January
        assert statement["month"] == {"month": "2026-12", "running": False,
                                      "earlier_open_usd": D("39.00"),  # Y's November
                                      "adjustments": dict.fromkeys(("fee", "late", "loss"), 0)}
        assert statement["totals"]["owed"] == D("50.00")
        now = project.partners_statement(db, "gpu", date(2027, 1, 1), TODAY)
        dues.month_view(db, "gpu", "2027-01", now)
        assert now["month"]["running"] is True
        assert now["month"]["earlier_open_usd"] == D("31.00") + D("39.00") + D("19.00")

    def test_the_partner_card_lists_the_open_months(self, db, monkeypatch):
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10"), (DEC, "60", "10"),
                                                    (JAN, "20", "0")])
        dues.pay_month(db, CTX, "gpu", x, "2026-11")
        card = partner_card.card(db, x, "gpu")
        assert card["open_months"] == [{"month": "2026-12", "open_usd": D("31.00")}]
        assert card["totals"]["owed"] == D("43.00")  # still all time

    def test_the_banner_line_is_settled_once_its_month_is_paid(self, db, monkeypatch):
        p, _rig, (x, y) = world(db, monkeypatch, [(NOV, "110", "10")], today=date(2026, 12, 2))
        dues.pay_month(db, CTX, "gpu", x, "2026-11")
        due = dues.banner(db, "gpu")["due"]
        assert {r["id"]: r["settled"] for r in due["partners"]} == {x: True, y: False}
        dues.pay_month(db, CTX, "gpu", y, "2026-11")
        project.pay_electricity(db, CTX, p, date(2026, 12, 2))
        assert dues.banner(db, "gpu")["due"] is None

    def test_the_electricity_per_month(self, db, monkeypatch):
        p, _rig, _ids = world(db, monkeypatch, [(NOV, "110", "10"), (DEC, "60", "4"),
                                                (JAN, "20", "1")])
        project.pay_electricity(db, CTX, p, TODAY, D("12"))
        got = {b["month"]: b["electricity"] for b in dues.monthly(db, "gpu")["months"]}
        assert [(e["cost_usd"], e["paid_usd"], e["open_usd"], e["status"])
                for e in got["2026-11"]] == [(D("10.00"), D("10.00"), 0, "paid")]
        assert [(e["cost_usd"], e["paid_usd"], e["open_usd"], e["status"])
                for e in got["2026-12"]] == [(D("4.00"), D("2.00"), D("2.00"), "open")]
        assert got["2027-01"][0]["status"] == "running"


class TestRoutes:
    def test_read_and_pay_with_the_action_password_and_audit(self, api_conn, monkeypatch):
        gate = test_auth_api.TestActionPassword()
        strict, csrf = gate.setup_gate(api_conn)
        gate.set_password(strict, csrf)
        with strict.session() as s:
            _p, _rig, (x, _y) = world(s, monkeypatch, [(NOV, "110", "10")])
            s.commit()
        got = strict.client.get("/api/dues?kind=gpu")
        assert got.status_code == 200, got.text
        assert got.json()["open_count"] == 2
        assert strict.client.get("/api/dues/count?kind=gpu").json() == {
            "open_count": 2, "open_usd": "100.00"}
        body = {"kind": "gpu", "partner_id": x, "month": "2026-11"}
        missing = strict.client.post("/api/dues/pay", json=body, headers={"X-CSRF-Token": csrf})
        assert (missing.status_code, missing.json()["detail"]) == (428, "action_password_required")
        headers = {"X-CSRF-Token": csrf, "X-Action-Password": gate.ACTION}
        running = strict.client.post("/api/dues/pay", json={**body, "month": "2027-01"},
                                     headers=headers)
        assert running.status_code == 422 and "running" in running.json()["detail"]
        done = strict.client.post("/api/dues/pay", json=body, headers=headers)
        assert done.status_code == 201, done.text
        [row] = done.json()
        assert (row["amount_usd"], row["due_month"]) == ("61.00000000", "2026-11-01")
        with strict.session() as s:
            [logged] = s.scalars(select(AuditLog).where(
                AuditLog.entity_type == "partner_transaction")).all()
            assert logged.action == "create" and logged.new_values["due_month"] == "2026-11-01"
        last = strict.client.get("/api/undo/last").json()["last"]
        undo = strict.client.post("/api/undo", json={"key": last["key"]}, headers=headers)
        assert undo.status_code == 200, undo.text
        assert strict.client.get("/api/dues?kind=gpu").json()["open_count"] == 2
        part = strict.client.post("/api/dues/pay", json={
            **body, "amount_usd": "5.00", "notes": "سفر"}, headers=headers)
        assert part.status_code == 201, part.text
        assert {(r["due_month"], r["notes"]) for r in part.json()} == {("2026-11-01", "سفر")}
        november = strict.client.get("/api/dues?kind=gpu").json()["months"][-1]
        [mine] = [p for p in november["partners"] if p["id"] == x]
        assert (mine["status"], D(mine["open_usd"])) == ("open", D("56"))
        assert mine["payments"][0]["notes"] == "سفر" and november["due_on"] == "2026-12-01"

    def test_a_viewer_cannot_pay(self, api):
        csrf = logged_in(api, "v", Role.VIEWER)
        r = api.client.post("/api/dues/pay", json={"kind": "gpu", "partner_id": 1,
                                                   "month": "2026-11"},
                            headers={"X-CSRF-Token": csrf})
        assert r.status_code == 403

    def test_the_statement_on_a_month(self, api, monkeypatch):
        csrf = logged_in(api, "boss", Role.ADMIN)
        assert csrf
        monkeypatch.setattr(reports, "business_today", lambda _db: TODAY)
        with api.session() as s:
            world(s, monkeypatch, [(NOV, "110", "10"), (JAN, "20", "0")])
            s.commit()
        month = api.client.get("/api/partners/statement?kind=gpu&preset=this_month").json()
        assert month["month"]["running"] is True and month["month"]["month"] == "2027-01"
        assert month["totals"]["owed"] == "20.00" and month["totals"]["all_owed"] == "120.00"
        whole = api.client.get("/api/partners/statement?kind=gpu&from=2026-11-01&to=2026-11-30")
        assert whole.json()["month"]["month"] == "2026-11"
        assert "month" not in api.client.get(
            "/api/partners/statement?kind=gpu&preset=all").json()


class TestFixRound1:
    def test_a_second_press_waits_for_the_first_then_records_nothing(self, db, monkeypatch,
                                                                     migrated_engine):
        """I-1: a press holds a lock per side and partner until it commits; the next press reads
        the month as paid and records nothing."""
        from sqlalchemy import text

        _p, _rig, (x, y) = world(db, monkeypatch, [(NOV, "110", "10")])
        dues.pay_month(db, CTX, "gpu", x, "2026-11")
        with migrated_engine.connect() as other:  # another request, at the same time
            held = text("SELECT pg_try_advisory_xact_lock(hashtext(:k))")
            assert other.scalar(held, {"k": dues.lock_key("gpu", x)}) is False
            assert other.scalar(held, {"k": dues.lock_key("gpu", y)}) is True  # others go on
            other.rollback()
        count = len(db.scalars(select(PartnerTransaction)).all())
        with pytest.raises(dues.DueError, match="already paid"):
            dues.pay_month(db, CTX, "gpu", x, "2026-11")
        assert len(db.scalars(select(PartnerTransaction)).all()) == count

    def test_electricity_months_add_up_to_the_cent_and_paying_each_clears_the_banner(
            self, db, monkeypatch):
        """I-2: 10.004 a month. The months are 10.00 and 10.01 (the cents of 20.008 less the
        cents of 10.004), paying each at the figure shown clears its banner."""
        p, _rig, (x, y) = world(db, monkeypatch, [(NOV, "110", "10.004"), (DEC, "60", "10.004")],
                                today=date(2026, 12, 2))
        for pid in (x, y):
            dues.pay_month(db, CTX, "gpu", pid, "2026-11")
        [power] = dues.banner(db, "gpu")["due"]["electricity"]
        assert power["due_usd"] == D("10.00")
        project.pay_electricity(db, CTX, p, date(2026, 12, 2), power["due_usd"])
        assert dues.banner(db, "gpu")["due"] is None
        monkeypatch.setattr(accounting, "business_today", lambda _db: date(2027, 1, 3))
        months = {b["month"]: b["electricity"] for b in dues.monthly(db, "gpu")["months"]}
        assert [e["cost_usd"] for e in months["2026-11"] + months["2026-12"]] == [
            D("10.00"), D("10.01")]
        statement = project.partners_statement(db, "gpu", date(2027, 1, 1), date(2027, 1, 3))
        [all_time] = statement["electricity"]
        open_ = sum(e["open_usd"] for m in months.values() for e in m)
        assert open_ == all_time["due_usd"].quantize(D("0.01")) == D("10.01")
        for pid in (x, y):
            dues.pay_month(db, CTX, "gpu", pid, "2026-12")
        [power] = dues.banner(db, "gpu")["due"]["electricity"]
        assert power["due_usd"] == D("10.01")
        project.pay_electricity(db, CTX, p, date(2027, 1, 3), power["due_usd"])
        assert dues.banner(db, "gpu")["due"] is None
        assert project.partners_statement(db, "gpu", date(2027, 1, 1), date(2027, 1, 3))[
            "electricity"][0]["due_usd"].quantize(D("0.01")) == 0

    def test_the_banner_shows_the_dues_page_figures(self, db, monkeypatch):
        """I-3: the banner's line of (partner, month) is the dues page's, lines included, with
        November open and December paid."""
        _p, rig, (x, y) = world(db, monkeypatch, [(NOV, "110", "10"), (DEC, "60", "10")],
                                today=date(2026, 12, 3))
        dues.pay_month(db, CTX, "gpu", x, "2026-11")
        add_day(db, rig, date(2026, 11, 30), "5", "0")  # a late reward: on X's December
        monkeypatch.setattr(accounting, "business_today", lambda _db: date(2027, 1, 5))
        dues.pay_month(db, CTX, "gpu", y, "2026-12")  # Y: November open, December paid
        page = {r["id"]: r for b in dues.monthly(db, "gpu")["months"] if b["month"] == "2026-12"
                for r in b["partners"]}
        due = dues.banner(db, "gpu")["due"]
        assert due["month"] == "2026-12"
        for r in due["partners"]:
            mine = page[r["id"]]
            assert (r["owed_usd"], r["open_usd"], r["lines"], r["status"], r["profit_usd"]) == (
                mine["due_usd"], mine["open_usd"], mine["lines"], mine["status"],
                mine["profit_usd"])
        rx, ry = (next(r for r in due["partners"] if r["id"] == pid) for pid in (x, y))
        assert rx["lines"] == [{"type": "late", "month": "2026-11", "amount_usd": D("3.00")}]
        assert (rx["owed_usd"], rx["settled"]) == (D("34.00"), False)
        assert (ry["status"], ry["owed_usd"], ry["settled"]) == ("paid", D("19.00"), True)
        assert dues.partner_months(db, "gpu")[y]["2026-11"]["status"] == "open"

    def test_a_withdrawal_naming_no_project_is_not_a_months_payment(self, db, monkeypatch):
        """M-2: as with a project, it counts on the running month, not on November."""
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10")])
        distribution.record_transaction(db, CTX, partner_id=x, kind=WithdrawalKind.WITHDRAWAL,
                                        amount_usd=D("61"), occurred_on=TODAY)
        mine = lines_of(db, x)
        assert mine["2026-11"]["status"] == "open"
        assert mine["2027-01"]["paid_usd"] == D("61.00")
        assert_months_add_up(db)


@pytest.mark.usefixtures("with_fee")
class TestFee:
    """The fixed platform and withdrawal fee (the owner, 2026-12-01): $1.25 from each partner's
    month with a profit, from the first due month on, as a transaction of its own."""

    _ensure = staticmethod(dues.ensure_fees)

    def _open_adds_up(self, db):
        owed = page_owed(db)
        for pid, rows in dues.partner_months(db, "gpu").items():
            assert sum(r["open_usd"] for r in rows.values()) == owed[pid], pid
            assert partner_card.card(db, pid, "gpu")["totals"]["owed"] == owed[pid]

    def test_each_month_with_a_profit_loses_the_fee_once(self, db, monkeypatch):
        _p, _rig, (x, y) = world(db, monkeypatch, [(NOV, "110", "10"), (JAN, "50", "0")])
        before = lines_of(db, x)  # SIM-11: the fee shows as soon as the month is read
        assert dues.ensure_fees(db, CTX, "gpu") == 4  # X and Y, November and January
        assert dues.ensure_fees(db, CTX, "gpu") == 0  # never twice
        after = lines_of(db, x)
        for month in ("2026-11", "2027-01"):
            assert after[month]["due_usd"] == before[month]["due_usd"]
            assert after[month]["due_usd"] == before[month]["profit_usd"] - dues.MONTHLY_FEE
            for lines in (before, after):
                assert {"type": "fee", "month": month, "amount_usd": -dues.MONTHLY_FEE} in (
                    lines[month]["lines"])
        assert not any(line["type"] == "fee" for line in after["2026-12"]["lines"])  # no profit
        fees = db.scalars(select(PartnerTransaction).where(
            PartnerTransaction.kind == WithdrawalKind.FEE)).all()
        assert {f.partner_id for f in fees} == {x, y} and all(f.amount_usd == D("1.25")
                                                              for f in fees)
        self._open_adds_up(db)

    def test_paying_takes_the_fee_first(self, db, monkeypatch):
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10")])
        read = lines_of(db, x)["2026-11"]
        due = read["due_usd"]  # SIM-11: the due read before paying already has the fee off
        assert due == read["profit_usd"] - dues.MONTHLY_FEE
        rows = dues.pay_month(db, CTX, "gpu", x, "2026-11")
        assert sum(r.amount_usd for r in rows) == due
        line = lines_of(db, x)["2026-11"]
        assert line["status"] == "paid" and line["due_usd"] == due
        self._open_adds_up(db)

    def test_a_month_paid_before_its_fee_gives_it_to_the_next_month(self, db, monkeypatch):
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10"), (JAN, "50", "0")])
        monkeypatch.setattr(dues, "ensure_fees", lambda *a, **k: 0)
        dues.pay_month(db, CTX, "gpu", x, "2026-11")
        monkeypatch.setattr(dues, "ensure_fees", self._ensure)
        paid = lines_of(db, x)["2026-11"]["due_usd"]
        dues.ensure_fees(db, CTX, "gpu")
        lines = lines_of(db, x)
        assert lines["2026-11"]["status"] == "paid" and lines["2026-11"]["due_usd"] == paid
        # November's fee lands on the next unpaid month as a late change, beside its own fee
        assert {"type": "late", "month": "2026-11", "amount_usd": -dues.MONTHLY_FEE} in (
            lines["2026-12"]["lines"] + lines["2027-01"]["lines"])
        self._open_adds_up(db)


@pytest.mark.usefixtures("with_fee")
class TestFeeRules:
    """The owner sets the fee (2026-12-01): when, how much, fixed or a percentage, for everyone
    or one partner; months not paid yet follow, paid ones keep theirs."""

    def fee(self, db, pid, month):
        return next((-line["amount_usd"] for line in lines_of(db, pid)[month]["lines"]
                     if line["type"] == "fee"), D(0))

    def test_a_percentage_and_one_partners_own_fee(self, db, monkeypatch):
        _p, _rig, (x, y) = world(db, monkeypatch, [(NOV, "110", "10"), (JAN, "50", "0")])
        dues.set_fee_rules(db, CTX, "gpu", "2026-11", {"mode": "percent", "value": "10"},
                           {str(y): {"mode": "fixed", "value": "2"}}, None)
        profit = lines_of(db, x)["2026-11"]["profit_usd"]
        assert self.fee(db, x, "2026-11") == (profit / 10).quantize(D("0.01"))
        assert self.fee(db, y, "2026-11") == D("2.00")
        TestFee()._open_adds_up(db)

    def test_a_change_from_a_month_on_leaves_the_months_before(self, db, monkeypatch):
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10"), (JAN, "50", "0")])
        dues.ensure_fees(db, CTX, "gpu")
        assert self.fee(db, x, "2026-11") == self.fee(db, x, "2027-01") == D("1.25")
        dues.set_fee_rules(db, CTX, "gpu", "2027-01", {"mode": "fixed", "value": "3"}, {}, None)
        assert self.fee(db, x, "2026-11") == D("1.25") and self.fee(db, x, "2027-01") == D("3.00")
        # and switched off from January: its fee goes, November's stays
        dues.set_fee_rules(db, CTX, "gpu", "2027-01", {"mode": "none"}, {}, None)
        assert self.fee(db, x, "2027-01") == 0 and self.fee(db, x, "2026-11") == D("1.25")
        assert dues.fee_rules(db, "gpu")["versions"][-1]["from"] == "2027-01"
        TestFee()._open_adds_up(db)

    def test_a_paid_month_keeps_its_fee(self, db, monkeypatch):
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10"), (JAN, "50", "0")])
        dues.pay_month(db, CTX, "gpu", x, "2026-11")
        dues.set_fee_rules(db, CTX, "gpu", "2026-11", {"mode": "fixed", "value": "5"}, {}, None)
        assert self.fee(db, x, "2026-11") == D("1.25")  # closed with it
        assert self.fee(db, x, "2027-01") == D("5.00")

    def test_bad_rules_are_refused(self, db):
        for rule in ({"mode": "percent", "value": "150"}, {"mode": "fixed", "value": "-1"},
                     {"mode": "other"}):
            with pytest.raises(dues.FeeError):
                dues.set_fee_rules(db, CTX, "gpu", "2026-11", rule, {}, None)

    def test_the_routes_with_the_action_password(self, api_conn, monkeypatch):
        gate = test_auth_api.TestActionPassword()
        strict, csrf = gate.setup_gate(api_conn)
        gate.set_password(strict, csrf)
        with strict.session() as s:
            _p, _rig, (x, _y) = world(s, monkeypatch, [(NOV, "110", "10")])
            s.commit()
        got = strict.client.get("/api/dues/fees?kind=gpu").json()
        assert got["versions"][0]["default"] == {"mode": "fixed", "value": "1.25"}
        assert {p["id"] for p in got["partners"]} >= {x}
        body = {"kind": "gpu", "from_month": "2026-12",
                "default": {"mode": "percent", "value": "5"},
                "partners": {str(x): {"mode": "none"}}}
        assert strict.client.post("/api/dues/fees", json=body,
                                  headers={"X-CSRF-Token": csrf}).status_code == 428
        saved = strict.client.post("/api/dues/fees", json=body, headers={
            "X-CSRF-Token": csrf, "X-Action-Password": gate.ACTION})
        assert saved.status_code == 200, saved.text
        last = saved.json()["versions"][-1]
        assert last["from"] == "2026-12" and last["partners"][str(x)]["mode"] == "none"


@pytest.mark.usefixtures("with_fee")
class TestFeeSides:
    def test_a_partner_on_both_sides_keeps_each_sides_fee(self, db, monkeypatch):
        """Seen live on 2026-12-05: the ASIC pass (no profit there, so no fee) read the GPU fee as
        its own and voided it, and the GPU pass added it back, every sync. Each side reads its
        own fees now."""
        # The ASIC project first: saving a project works the days out again.
        project.save_project(db, CTX, None, "ASIC", [{"name": "X", "amount_usd": "600"}],
                             [], [], kind="asic")
        gpu, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10")])
        for _ in range(3):
            dues.ensure_fees(db, CTX, "gpu")
            dues.ensure_fees(db, CTX, "asic")
        gpu_fees = db.scalars(select(PartnerTransaction).where(
            PartnerTransaction.kind == WithdrawalKind.FEE, PartnerTransaction.partner_id == x,
            PartnerTransaction.project_id == gpu.id)).all()
        assert [f.voided_at for f in gpu_fees] == [None]  # one, never voided and re-added
        fees = [line for line in lines_of(db, x)["2026-11"]["lines"] if line["type"] == "fee"]
        assert fees == [{"type": "fee", "month": "2026-11", "amount_usd": -dues.MONTHLY_FEE}]


class TestInstallNeutral:
    """SIM-05 / ACC-12 / SIM-11 / SIM-12 (round 7): a new install charges no fee and its dues start
    with its books; a month paid in full reads as paid on the partners page's month view."""

    def test_a_new_install_has_no_fee(self, db, monkeypatch):
        monkeypatch.setattr(dues, "DEFAULT_FIRST_MONTH", None)
        world(db, monkeypatch, [(DEC, "60", "10")])
        rules = dues.fee_rules(db, "gpu")
        assert rules["versions"] == [{"from": "2026-12", "default": {"mode": "none", "value": "0"},
                                      "partners": {}}]
        assert dues.ensure_fees(db, CTX, "gpu") == 0

    def test_the_first_due_month_is_the_books_first(self, db, monkeypatch):
        """Books from October: October is due on its own (no owner's 2026-11 in the code)."""
        monkeypatch.setattr(dues, "DEFAULT_FIRST_MONTH", None)
        _p, _rig, (x, _y) = world(db, monkeypatch, [(OCT_30, "20", "0"), (NOV, "110", "10")])
        assert dues.first_due_month(db) == "2026-10"
        months = lines_of(db, x)
        assert months["2026-10"]["due_usd"] == D("12.00")
        assert months["2026-11"]["due_usd"] == D("61.00")
        dues.pay_month(db, CTX, "gpu", x, "2026-10")
        assert lines_of(db, x)["2026-10"]["status"] == "paid"

    def test_a_stored_first_month_wins(self, db, monkeypatch):
        from datetime import UTC, datetime

        from app.models import AppSetting

        monkeypatch.setattr(dues, "DEFAULT_FIRST_MONTH", None)
        _p, _rig, (x, _y) = world(db, monkeypatch, [(OCT_30, "20", "0"), (NOV, "110", "10")])
        db.add(AppSetting(key=dues.FIRST_MONTH_KEY, value="2026-11",
                          effective_from=datetime(2000, 1, 1, tzinfo=UTC)))
        db.flush()
        assert dues.first_due_month(db) == "2026-11"
        assert set(lines_of(db, x)) == {"2026-11", "2026-12", "2027-01"}
        assert lines_of(db, x)["2026-11"]["due_usd"] == D("73.00")  # October rolls in

    def test_the_fee_note_is_no_fixed_language(self, db, monkeypatch, with_fee):
        world(db, monkeypatch, [(NOV, "110", "10")])
        dues.ensure_fees(db, CTX, "gpu")
        fees = db.scalars(select(PartnerTransaction).where(
            PartnerTransaction.kind == WithdrawalKind.FEE)).all()
        assert fees and all(f.notes is None for f in fees)

    def test_a_month_paid_in_full_reads_as_paid(self, db, monkeypatch):
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10"), (DEC, "60", "10")])
        dues.pay_month(db, CTX, "gpu", x, "2026-11")
        statement = project.partners_statement(db, "gpu", date(2026, 11, 1), date(2026, 11, 30))
        dues.month_view(db, "gpu", "2026-11", statement)
        row = next(r for r in statement["partners"] if r["id"] == x)
        assert (row["due"], row["paid"], row["owed"]) == (D("61.00"), D("61.00"), D("0"))
        assert row["month"]["status"] == "paid"

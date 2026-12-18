"""Round 3, F3: the due-date banner - what's due on the 1st for the month before, until it's paid
or dismissed, and the reminder from the 28th."""

from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, select

from app.models import AuditLog, DailyDevicePnl, Partner, PartnerAllocation
from app.models.common import DistributionNature, Role, WithdrawalKind
from app.services import accounting, distribution, dues, project
from tests import test_auth_api
from tests.test_accounting import CTX, device
from tests.test_auth_api import logged_in
from tests.test_home import pnl

pytestmark = pytest.mark.integration


# The first due date is 2026-12-01, for November 2026, with the October days rolled into it.
DUE_DAY = date(2026, 12, 2)
OCT_DAY = date(2026, 10, 31)
NOV_DAY = date(2026, 11, 20)
DEC_DAY = date(2026, 12, 10)


def world(db, monkeypatch, *, october=False):
    """A project with partners X (60%) and Y (40%), a profitable November day and the electricity
    it used, not yet paid (and, with `october`, a day of the panel's first days too). Business
    "today" is then 2 December 2026, the day after the first due date."""
    rig = device(db, "Rig")
    p = project.save_project(db, CTX, None, "P", [{"name": "X", "amount_usd": "600"},
                                                 {"name": "Y", "amount_usd": "400"}],
                             [rig.id], [])
    db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id))
    db.execute(delete(PartnerAllocation))
    days = [(OCT_DAY, "50", "5")] if october else []
    for day, mining, elec in [*days, (NOV_DAY, "110", "10")]:
        pnl(db, rig, day, mining=mining, elec=elec)
        distribution.distribute_day(db, day, "allocate")
    x, y = (db.scalars(select(Partner.id).where(Partner.name == n)).one() for n in "XY")
    monkeypatch.setattr(accounting, "business_today", lambda _db: DUE_DAY)
    return p, rig, DUE_DAY, x, y


def owed_of(due):
    return {r["id"]: r["owed_usd"] for r in due["partners"]}


def row_of(due, pid):
    return next(r for r in due["partners"] if r["id"] == pid)


class TestBanner:
    def test_lists_last_months_month_end_dues(self, db, monkeypatch):
        p, _rig, today, x, y = world(db, monkeypatch)
        due = dues.banner(db, "gpu")["due"]
        assert due["month"] == "2026-11"
        assert due["due_on"] == date(2026, 12, 1)
        # nothing happened since the month ended, so it is the partners page's due now
        statement = project.partners_statement(db, "gpu", today, today)
        assert owed_of(due) == {r["id"]: r["owed"] for r in statement["partners"]}
        assert set(owed_of(due)) == {x, y} and sum(owed_of(due).values()) == 100
        assert [e["due_usd"] for e in due["electricity"]] == [D(10)]
        assert due["electricity_due_usd"] == 10
        assert not any(r["settled"] for r in due["partners"])

    def test_never_a_due_for_october(self, db, monkeypatch):
        world(db, monkeypatch, october=True)
        for day in (date(2026, 11, 1), date(2026, 11, 2), date(2026, 11, 26)):
            assert dues.banner(db, "gpu", day)["due"] is None

    def test_the_first_due_takes_in_the_october_days(self, db, monkeypatch):
        _p, _rig, _today, x, y = world(db, monkeypatch, october=True)
        due = dues.banner(db, "gpu")["due"]
        assert due["month"] == "2026-11" and due["from"] is None
        # 145 = (110 - 10) + (50 - 5): both days are the month's profit
        assert sum(r["profit_usd"] for r in due["partners"]) == 145
        for r in due["partners"]:
            assert r["lines"] == [] and r["owed_usd"] == r["profit_usd"] == r["open_usd"]
        # days before the electricity rule: 60/40 before electricity, the electricity equally
        assert row_of(due, x)["profit_usd"] == D("88.50")  # 30 - 2.5 + 66 - 5
        assert row_of(due, y)["profit_usd"] == D("56.50")  # 20 - 2.5 + 44 - 5
        [power] = due["electricity"]
        assert (power["month_usd"], power["paid_usd"], power["due_usd"]) == (15, 0, 15)

    def test_a_later_month_is_that_months_own_due(self, db, monkeypatch):
        """December's lines are December's alone (the dues page's): November, paid or not, stays
        November's; the electricity payments cover the oldest month first."""
        p, rig, today, x, y = world(db, monkeypatch)
        distribution.settle_partner(db, CTX, x, "gpu", today)  # X is paid November on 2 Dec
        project.pay_electricity(db, CTX, p, today, D("4"))  # part of November's electricity
        pnl(db, rig, DEC_DAY, mining="33", elec="3")
        distribution.distribute_day(db, DEC_DAY, "allocate")
        jan2 = date(2027, 1, 2)
        due = dues.banner(db, "gpu", jan2)["due"]
        assert due["month"] == "2026-12" and due["from"] == date(2026, 12, 1)
        december = {pid: sum(a.net_usd for a in db.scalars(select(PartnerAllocation).where(
            PartnerAllocation.day == DEC_DAY, PartnerAllocation.partner_id == pid,
            PartnerAllocation.nature == DistributionNature.REALIZED))) for pid in (x, y)}
        rx, ry = row_of(due, x), row_of(due, y)
        for pid, r in ((x, rx), (y, ry)):
            assert r["owed_usd"] == r["profit_usd"] == december[pid].quantize(D("0.01"))
            assert r["status"] == "open" and r["paid_usd"] == 0
        assert sum(r["owed_usd"] for r in due["partners"]) == 30
        [power] = due["electricity"]
        # December used 3; the 4 paid went to November's 10
        assert (power["month_usd"], power["paid_usd"], power["due_usd"]) == (3, 0, 3)

    def test_the_first_due_with_electricity_paid_in_november(self, db, monkeypatch):
        """Paid before 1 Dec counts against the first due month: never a negative "unpaid"."""
        p, _rig, _today, x, _y = world(db, monkeypatch)
        project.pay_electricity(db, CTX, p, date(2026, 11, 25), D("4"))
        distribution.record_transaction(db, CTX, partner_id=x, project_id=p.id,
                                        kind=WithdrawalKind.DISTRIBUTION_PAID,
                                        amount_usd=D("20"), occurred_on=date(2026, 11, 28))
        due = dues.banner(db, "gpu")["due"]
        [power] = due["electricity"]
        assert (power["month_usd"], power["paid_usd"], power["due_usd"]) == (10, 4, 6)
        rx = row_of(due, x)
        assert (rx["profit_usd"], rx["paid_usd"], rx["owed_usd"], rx["open_usd"]) == (
            D("61.00"), D("20.00"), D("61.00"), D("41.00"))

    def test_a_partial_payment_stays_unsettled_and_a_full_one_settles(self, db, monkeypatch):
        p, _rig, today, x, y = world(db, monkeypatch)
        due_x = owed_of(dues.banner(db, "gpu")["due"])[x]
        distribution.settle_partner(db, CTX, x, "gpu", today, D("10"))
        due = dues.banner(db, "gpu")["due"]
        row = row_of(due, x)
        assert (row["settled"], row["owed_usd"], row["open_usd"]) == (False, due_x, due_x - 10)
        distribution.settle_partner(db, CTX, x, "gpu", today)  # the rest
        distribution.settle_partner(db, CTX, y, "gpu", today)
        due = dues.banner(db, "gpu")["due"]
        assert all(r["settled"] for r in due["partners"])
        assert owed_of(due)[x] == due_x  # still the month's due, shown as it was
        project.pay_electricity(db, CTX, p, today)  # the electricity was the last line
        assert dues.banner(db, "gpu")["due"] is None

    def test_paid_in_full_on_the_months_last_day_is_settled_on_the_1st(self, db, monkeypatch):
        p, _rig, _today, x, y = world(db, monkeypatch)
        last = date(2026, 11, 30)
        distribution.settle_partner(db, CTX, x, "gpu", last)
        distribution.settle_partner(db, CTX, y, "gpu", last)
        project.pay_electricity(db, CTX, p, last)
        assert dues.banner(db, "gpu")["due"] is None
        november = [rows["2026-11"] for rows in dues.partner_months(db, "gpu").values()]
        assert all(r["open_usd"] == 0 and r["status"] == "settled" for r in november)

    def test_a_withdrawal_is_not_a_payment(self, db, monkeypatch):
        p, _rig, today, x, _y = world(db, monkeypatch)
        due_x = owed_of(dues.banner(db, "gpu")["due"])[x]
        distribution.record_transaction(db, CTX, partner_id=x, project_id=p.id,
                                        kind=WithdrawalKind.WITHDRAWAL, amount_usd=due_x,
                                        occurred_on=today)
        due = dues.banner(db, "gpu")["due"]
        assert row_of(due, x)["settled"] is False

    def test_dismissed_for_that_month_only(self, db, monkeypatch):
        _p, rig, _today, _x, _y = world(db, monkeypatch)
        pnl(db, rig, DEC_DAY, mining="33", elec="3")
        distribution.distribute_day(db, DEC_DAY, "allocate")
        month = dues.banner(db, "gpu")["due"]["month"]
        dues.dismiss(db, CTX, "gpu", month, "due", None)
        dues.dismiss(db, CTX, "gpu", month, "due", None)  # twice is once
        assert dues.dismissed(db, "gpu") == [f"{month}:due"]
        assert dues.banner(db, "gpu")["due"] is None
        assert dues.dismissed(db, "asic") == []  # the other side keeps its own
        # next month's dues show again
        assert dues.banner(db, "gpu", date(2027, 1, 1))["due"]["month"] == "2026-12"

    def test_hiding_the_reminder_leaves_that_months_banner_on_the_1st(self, db, monkeypatch):
        world(db, monkeypatch)
        dues.dismiss(db, CTX, "gpu", "2026-11", "reminder", None)
        due = dues.banner(db, "gpu", date(2026, 12, 1))["due"]
        assert due is not None and due["month"] == "2026-11"

    def test_reminder_from_the_28th(self, db):
        assert dues.banner(db, "gpu", date(2026, 11, 27))["reminder"] is None
        r = dues.banner(db, "gpu", date(2026, 11, 28))["reminder"]
        assert r == {"month": "2026-11", "due_on": date(2026, 12, 1), "days_left": 3}
        assert dues.banner(db, "gpu", date(2026, 12, 31))["reminder"]["days_left"] == 1
        dues.dismiss(db, CTX, "gpu", "2026-11", "reminder", None)
        assert dues.banner(db, "gpu", date(2026, 11, 29))["reminder"] is None

    def test_nothing_to_show_without_partners(self, db):
        got = dues.banner(db, "asic", date(2026, 11, 26))
        assert got["due"] is None and got["reminder"] is None


class TestRoutes:
    def test_read_and_dismiss(self, api):
        csrf = logged_in(api, "boss", Role.ADMIN)
        r = api.client.get("/api/dues/banner?kind=gpu")
        assert r.status_code == 200 and set(r.json()) >= {"due", "reminder"}
        assert api.client.get("/api/dues/banner?kind=x").status_code == 422
        bad = api.client.post("/api/dues/banner/dismiss", json={"kind": "gpu", "month": "2026-13"},
                              headers={"X-CSRF-Token": csrf})
        assert bad.status_code == 422
        ok = api.client.post("/api/dues/banner/dismiss", json={"kind": "gpu", "month": "2026-10"},
                             headers={"X-CSRF-Token": csrf})
        assert ok.status_code == 200, ok.text
        reminder = api.client.post(
            "/api/dues/banner/dismiss",
            json={"kind": "gpu", "month": "2026-11", "what": "reminder"},
            headers={"X-CSRF-Token": csrf})
        assert reminder.status_code == 200, reminder.text
        with api.session() as s:
            assert dues.dismissed(s, "gpu") == ["2026-10:due", "2026-11:reminder"]
            logged = s.scalars(select(AuditLog).where(
                AuditLog.entity_id == dues.DISMISSED + "gpu").order_by(AuditLog.id)).all()
            assert [(a.action, a.entity_type) for a in logged] == [
                ("set_setting", "app_setting")] * 2

    def test_a_viewer_cannot_dismiss(self, api):
        csrf = logged_in(api, "v", Role.VIEWER)
        r = api.client.post("/api/dues/banner/dismiss", json={"kind": "gpu", "month": "2026-10"},
                            headers={"X-CSRF-Token": csrf})
        assert r.status_code == 403

    def test_dismissing_asks_for_the_action_password(self, api_conn):
        gate = test_auth_api.TestActionPassword()
        strict, csrf = gate.setup_gate(api_conn)
        gate.set_password(strict, csrf)
        body = {"kind": "gpu", "month": "2026-10"}
        missing = strict.client.post("/api/dues/banner/dismiss", json=body,
                                     headers={"X-CSRF-Token": csrf})
        assert (missing.status_code, missing.json()["detail"]) == (428, "action_password_required")
        done = strict.client.post("/api/dues/banner/dismiss", json=body,
                                  headers={"X-CSRF-Token": csrf, "X-Action-Password": gate.ACTION})
        assert done.status_code == 200, done.text

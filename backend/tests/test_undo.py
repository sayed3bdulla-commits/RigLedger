"""Undo the last action from Settings (the owner's request of 2026-11-29): the newest request a
person made, undone through each service's own way back, one step at a time, with the action
password; an action with no safe way back is named and refused."""

from datetime import date
from decimal import Decimal as D
from itertools import count

import pytest
from sqlalchemy import select

from app.models import AppSetting, AuditLog, Expense, PartnerTransaction, User
from app.models.common import ExpenseAllocation, ExpenseCategory, Role
from app.services import audit, catalog, dues, undo
from app.services.audit import AuditContext
from tests import test_auth_api
from tests.test_monthly_dues import NOV, lines_of, world

pytestmark = pytest.mark.integration
_n = count(1)


def owner(db) -> int:
    u = User(username=f"owner{next(_n)}", display_name="O", password_hash="x", role=Role.ADMIN)
    db.add(u)
    db.flush()
    return u.id


def ctx(user_id: int) -> AuditContext:
    """One request of that person: its own request id, as every HTTP request has."""
    return AuditContext(user_id=user_id, request_id=f"req-{next(_n)}")


class TestUndo:
    def test_a_month_payment_is_taken_back_then_the_action_before_is_next(self, db, monkeypatch):
        _p, _rig, (x, _y) = world(db, monkeypatch, [(NOV, "110", "10")])
        me = owner(db)
        expense = catalog.create_expense(
            db, ctx(me), incurred_on=NOV, category=ExpenseCategory.COOLING, description="مروحة",
            amount_usd="5", allocation=ExpenseAllocation.EQUAL_PER_DEVICE)
        rows = dues.pay_month(db, ctx(me), "gpu", x, "2026-11")
        assert lines_of(db, x)["2026-11"]["status"] == "paid"
        last = undo.last_action(db)
        assert last["supported"] and {s["entity_type"] for s in last["steps"]} == {
            "partner_transaction"}
        assert last["steps"][0]["detail"]["amount_usd"] == str(rows[0].amount_usd.quantize(
            D("0.01")))
        undo.undo_last(db, ctx(me), last["key"])
        assert all(db.get(PartnerTransaction, r.id).voided_at for r in rows)
        assert lines_of(db, x)["2026-11"]["status"] == "open"
        # the next undo is the expense entered before it
        before = undo.last_action(db)
        assert [s["entity_type"] for s in before["steps"]] == ["expense"]
        with pytest.raises(undo.UndoError):  # the payment is no longer the last action
            undo.undo_last(db, ctx(me), last["key"])
        undo.undo_last(db, ctx(me), before["key"])
        assert db.get(Expense, expense.id).voided_at is not None

    def test_a_setting_goes_back_to_its_value_before(self, db):
        me = owner(db)
        key = next(iter(catalog.SETTING_VALIDATORS))
        old = catalog.current_settings(db, None).get(key)
        if old is None:
            pytest.skip("no stored value to go back to")
        audit.record(db, ctx(me), "set_setting", "app_setting", key, {"value": old},
                     {"value": "something else"})
        db.add(AppSetting(key=key, value="something else", effective_from=date(2030, 1, 1)))
        db.flush()
        last = undo.last_action(db)
        assert last["supported"]
        undo.undo_last(db, ctx(me), last["key"])
        newest = db.scalars(select(AppSetting).where(AppSetting.key == key)
                            .order_by(AppSetting.id.desc())).first()
        assert newest.value == old and newest.reason == undo.REASON

    def test_an_action_with_no_way_back_is_named_and_refused(self, db):
        me = owner(db)
        audit.record(db, ctx(me), "update", "device", 1, {"name": "A"}, {"name": "B"})
        db.flush()
        last = undo.last_action(db)
        assert not last["supported"] and last["refused"] == "update device"
        with pytest.raises(undo.UndoError):
            undo.undo_last(db, ctx(me), last["key"])

    def test_signing_in_is_not_an_action_and_nothing_left_is_none(self, db):
        me = owner(db)
        audit.record(db, ctx(me), "login", "user", me)
        db.flush()
        last = undo.last_action(db)
        assert last is None or last["steps"][0]["action"] != "login"
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "login")) is not None


class TestApi:
    def test_last_and_undo_with_the_action_password(self, api_conn, monkeypatch):
        gate = test_auth_api.TestActionPassword()
        strict, csrf = gate.setup_gate(api_conn)
        gate.set_password(strict, csrf)
        with strict.session() as s:
            _p, _rig, (x, _y) = world(s, monkeypatch, [(NOV, "110", "10")])
            s.commit()
        headers = {"X-CSRF-Token": csrf, "X-Action-Password": gate.ACTION}
        paid = strict.client.post("/api/dues/pay", json={"kind": "gpu", "partner_id": x,
                                                         "month": "2026-11"}, headers=headers)
        assert paid.status_code == 201, paid.text
        last = strict.client.get("/api/undo/last").json()["last"]
        assert last["supported"] and last["steps"][0]["entity_type"] == "partner_transaction"
        body = {"key": last["key"]}
        missing = strict.client.post("/api/undo", json=body, headers={"X-CSRF-Token": csrf})
        assert missing.status_code == 428
        done = strict.client.post("/api/undo", json=body, headers=headers)
        assert done.status_code == 200, done.text
        assert done.json()["undone"]["key"] == last["key"]
        assert strict.client.post("/api/undo", json=body, headers=headers).status_code == 409
        with strict.session() as s:
            assert all(r.voided_at for r in s.scalars(select(PartnerTransaction)))

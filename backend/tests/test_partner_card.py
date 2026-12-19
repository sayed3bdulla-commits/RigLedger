"""The partner card: everything about one partner on one side, the same figures as the partners
page, and where their own electricity price is set."""

from datetime import timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, select

from app.models import FxRate, Partner, PartnerAllocation
from app.models.common import DistributionNature, Role, WithdrawalKind
from app.services import distribution, ownership, partner_card, partner_price, project
from tests import test_auth_api
from tests.test_accounting import CTX
from tests.test_auth_api import logged_in
from tests.test_partner_price import DAY1, DAY2, day_of, priced, today_is, two_projects, world

pytestmark = pytest.mark.integration


class TestCard:
    def test_card_totals_equal_the_statement(self, db, monkeypatch):
        p, rig, ids = world(db)
        today_is(monkeypatch, DAY1)
        partner_price.set_price(db, CTX, ids["A"], D("0.05"), "USD")
        for back in range(3):
            day_of(db, rig, DAY1 - timedelta(days=back))
        distribution.record_transaction(db, CTX, partner_id=ids["A"], project_id=p.id,
                                        kind=WithdrawalKind.SETTLEMENT, amount_usd=D(2),
                                        occurred_on=DAY1)
        card = partner_card.card(db, ids["A"], "gpu")
        first = DAY1 - timedelta(days=2)
        statement = project.partners_statement(db, "gpu", first, DAY1)
        row = next(r for r in statement["partners"] if r["id"] == ids["A"])
        for key in ("contributed", "revenue", "fees", "electricity", "expenses", "net", "paid",
                    "owed", "price_diff"):
            assert card["totals"][key] == row[key], key
        assert card["recovery"] == row["recovery"]
        assert (card["id"], card["name"]) == (ids["A"], "A")
        [proj] = card["projects"]
        assert proj["id"] == p.id and proj["percent"] == D(75)
        assert proj["owed"] == row["projects"][0]["owed"]
        assert proj["net"] == row["projects"][0]["total_net"]
        price = card["electricity"]["price"]
        assert (price["amount"], price["currency"], price["usd_per_kwh"], price["since"]) == (
            D("0.05"), "USD", D("0.05"), DAY1)
        assert card["electricity"]["saved_usd"] == D(2)  # only DAY1 is priced: $4 at the tariff, $2
        assert [h["effective_from"] for h in card["electricity"]["history"]] == [DAY1]
        [paid] = card["payments"]
        assert (paid["amount_usd"], paid["project"]) == (D(2), "P")

    def test_card_daily_is_their_last_30_days(self, db, monkeypatch):
        _p, rig, ids = world(db)
        today_is(monkeypatch, DAY1)
        for back in (0, 5, 29, 30, 35):
            day_of(db, rig, DAY1 - timedelta(days=back))
        daily = partner_card.card(db, ids["B"], "gpu")["daily"]
        assert len(daily) == 30
        assert daily[0]["day"] == DAY1 - timedelta(days=29) and daily[-1]["day"] == DAY1
        nets = {d["day"]: d["net"] for d in daily}
        # B has 1/4 of the income and half the electricity, every day
        assert nets[DAY1] == nets[DAY1 - timedelta(days=5)] == D("2.5") - D(4)
        assert nets[DAY1 - timedelta(days=29)] == D("2.5") - D(4)
        assert nets[DAY1 - timedelta(days=1)] == 0
        assert sum(nets.values()) == D("-4.5")

    def test_a_partner_with_nothing_on_this_side(self, db, monkeypatch):
        world(db)
        today_is(monkeypatch, DAY1)
        z = ownership.create_partner(db, CTX, code="Z", name="Z")
        card = partner_card.card(db, z.id, "asic")
        assert card["totals"]["owed"] == 0 and card["projects"] == [] and card["payments"] == []
        assert card["electricity"]["price"] is None
        with pytest.raises(LookupError):
            partner_card.card(db, 10**9, "gpu")

    def test_local_without_any_rate_is_refused(self, db, monkeypatch):
        _p, _rig, ids = world(db)
        today_is(monkeypatch, DAY1)
        db.execute(delete(FxRate).where(FxRate.base == "LOCAL"))
        with pytest.raises(partner_price.PriceError, match="no rate"):
            partner_price.set_price(db, CTX, ids["A"], D("0.010"), "BHD")
        assert partner_price.price_on(db, ids["A"], DAY1) is None


def _partner(api):
    with api.session() as s:
        pid = ownership.create_partner(s, CTX, code="P9", name="Nine").id
        s.commit()
    return pid


class TestApi:
    def test_setting_a_price_needs_the_action_password(self, api_conn):
        gate = test_auth_api.TestActionPassword()
        strict, csrf = gate.setup_gate(api_conn)
        gate.set_password(strict, csrf)
        pid = _partner(strict)
        url = f"/api/partners/{pid}/electricity-price"
        body = {"amount": "0.05", "currency": "USD"}
        missing = strict.client.post(url, json=body, headers={"X-CSRF-Token": csrf})
        assert (missing.status_code, missing.json()["detail"]) == (428, "action_password_required")
        done = strict.client.post(url, json=body,
                                  headers={"X-CSRF-Token": csrf, "X-Action-Password": gate.ACTION})
        assert done.status_code == 200, done.text
        price = done.json()["electricity"]["price"]
        assert (price["amount"], price["currency"]) == ("0.05000000", "USD")
        bad = strict.client.post(url, json={"amount": "-1", "currency": "USD"},
                                 headers={"X-CSRF-Token": csrf, "X-Action-Password": gate.ACTION})
        assert bad.status_code == 422
        cleared = strict.client.post(url, json={"amount": None, "currency": "USD"},
                                     headers={"X-CSRF-Token": csrf,
                                              "X-Action-Password": gate.ACTION})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["electricity"]["price"] is None

    def test_viewer_can_read_the_card(self, api):
        pid = _partner(api)
        csrf = logged_in(api, "v", Role.VIEWER)
        got = api.client.get(f"/api/partners/{pid}/card", params={"kind": "gpu"})
        assert got.status_code == 200, got.text
        assert got.json()["name"] == "Nine"
        assert api.client.get("/api/partners/999999/card").status_code == 404
        refused = api.client.post(f"/api/partners/{pid}/electricity-price",
                                  json={"amount": "0.05", "currency": "USD"},
                                  headers={"X-CSRF-Token": csrf})
        assert refused.status_code == 403


def test_realized_only_in_daily(db, monkeypatch):
    _p, rig, ids = world(db)
    today_is(monkeypatch, DAY1)
    day_of(db, rig, DAY1)
    estimated = db.scalars(select(PartnerAllocation).where(
        PartnerAllocation.partner_id == ids["B"],
        PartnerAllocation.nature == DistributionNature.ESTIMATED)).all()
    assert estimated  # there are estimate rows, and the card ignores them
    assert partner_card.card(db, ids["B"], "gpu")["daily"][-1]["net"] == D("-1.5")
    assert db.get(Partner, ids["B"]).name == "B"


class TestCardProjects:
    def test_each_project_shows_what_applies_today_and_why(self, db, monkeypatch):
        p, q, _rig, _rig2, ids = two_projects(db)
        r = project.save_project(db, CTX, None, "R", [{"name": "A", "amount_usd": "50"}], [], [])
        priced(db, monkeypatch, ids["A"], "0.08")
        priced(db, monkeypatch, ids["A"], "0.05", on=DAY2, project_id=p.id)
        priced(db, monkeypatch, ids["A"], "0.06", on=DAY2, project_id=r.id)
        priced(db, monkeypatch, ids["A"], None, on=DAY2, project_id=r.id)
        elec = partner_card.card(db, ids["A"], "gpu")["electricity"]
        assert (elec["price"]["amount"], elec["price"]["since"]) == (D("0.08"), DAY1)
        got = {x["id"]: x for x in elec["projects"]}
        assert got[p.id]["name"] == "P" and got[p.id]["applies"] == "own"
        assert (got[p.id]["price"]["amount"], got[p.id]["price"]["usd_per_kwh"],
                got[p.id]["price"]["since"]) == (D("0.05"), D("0.05"), DAY2)
        assert got[q.id]["applies"] == "all"
        assert (got[q.id]["price"]["amount"], got[q.id]["price"]["since"]) == (D("0.08"), DAY1)
        assert got[r.id]["applies"] == "all"  # its own price was cleared
        assert [h["project"] for h in elec["history"]] == ["P", None]

    def test_without_any_price_every_project_pays_the_tariff(self, db, monkeypatch):
        p, q, _rig, _rig2, ids = two_projects(db)
        today_is(monkeypatch, DAY1)
        elec = partner_card.card(db, ids["A"], "gpu")["electricity"]
        assert elec["price"] is None
        assert {(x["id"], x["price"], x["applies"]) for x in elec["projects"]} == {
            (p.id, None, "tariff"), (q.id, None, "tariff")}


class TestApiProjects:
    def test_a_project_price_and_a_foreign_project(self, api):
        with api.session() as s:
            mine = project.save_project(s, CTX, None, "Mine", [{"name": "Nine",
                                                                "amount_usd": "100"}], [], [])
            other = project.save_project(s, CTX, None, "Other", [{"name": "Ten",
                                                                  "amount_usd": "100"}], [], [])
            pid = s.scalars(select(Partner.id).where(Partner.name == "Nine")).one()
            mine_id, other_id = mine.id, other.id
            s.commit()
        csrf = logged_in(api, "m", Role.PARTNER_MANAGER)
        url = f"/api/partners/{pid}/electricity-price"
        done = api.client.post(url, json={"amount": "0.05", "currency": "USD",
                                          "project_id": mine_id},
                               headers={"X-CSRF-Token": csrf})
        assert done.status_code == 200, done.text
        elec = done.json()["electricity"]
        assert elec["price"] is None
        [row] = elec["projects"]
        assert (row["id"], row["applies"], row["price"]["amount"]) == (mine_id, "own",
                                                                       "0.05000000")
        assert elec["history"][0]["project_id"] == mine_id
        assert elec["history"][0]["project"] == "Mine"
        refused = api.client.post(url, json={"amount": "0.05", "currency": "USD",
                                             "project_id": other_id},
                                  headers={"X-CSRF-Token": csrf})
        assert refused.status_code == 422
        everything = api.client.post(url, json={"amount": "0.07", "currency": "USD",
                                                "project_id": None},
                                     headers={"X-CSRF-Token": csrf})
        assert everything.status_code == 200, everything.text
        elec = everything.json()["electricity"]
        assert elec["price"]["amount"] == "0.07000000"
        assert elec["projects"][0]["applies"] == "all"

    def test_modes(self, api):
        with api.session() as s:
            mine = project.save_project(s, CTX, None, "Mine", [{"name": "Nine",
                                                                "amount_usd": "100"}], [], [])
            pid = s.scalars(select(Partner.id).where(Partner.name == "Nine")).one()
            mine_id = mine.id
            s.commit()
        csrf = logged_in(api, "m", Role.PARTNER_MANAGER)
        url = f"/api/partners/{pid}/electricity-price"

        def post(body):
            return api.client.post(url, json=body, headers={"X-CSRF-Token": csrf})

        assert post({"amount": "0.07"}).status_code == 200
        got = post({"mode": "tariff", "project_id": mine_id})
        assert got.status_code == 200, got.text
        elec = got.json()["electricity"]
        assert (elec["price"]["amount"], elec["projects"][0]["applies"]) == ("0.07000000", "tariff")
        assert elec["history"][0]["use_tariff"] is True
        got = post({"mode": "follow_all", "project_id": mine_id})
        assert got.json()["electricity"]["projects"][0]["applies"] == "all"
        assert post({"mode": "follow_all"}).status_code == 422
        assert post({"mode": "price", "project_id": mine_id}).status_code == 422
        got = post({"amount": None})  # no mode: all back to the tariff, as before
        assert got.json()["electricity"]["price"] is None

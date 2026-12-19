"""The owner's rule of 2026-11-27: a partner can have their own electricity price per kWh (USD or
the local currency), from the day it is set. They pay their part of the kWh at that price; the
gap to the real tariff is charged to nobody, and nobody else's figures move."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.core.timeutil import accounting_day_bounds
from app.models import (
    DailyDevicePnl,
    FxRate,
    Partner,
    PartnerAllocation,
    PartnerElectricityPrice,
)
from app.models.common import DistributionNature, OperatingState
from app.services import accounting, distribution, partner_price, project
from tests.test_accounting import CTX, device, rate, snapshots, tariff
from tests.test_home import pnl

pytestmark = pytest.mark.integration

DAY0 = date(2026, 11, 19)
DAY1 = date(2026, 11, 20)
DAY2 = date(2026, 11, 21)


def today_is(monkeypatch, day):
    monkeypatch.setattr(accounting, "business_today", lambda _db: day)


def world(db):
    """Project P: A and B own one rig 3 : 1; electricity comes off them equally."""
    rig = device(db, "Rig")
    p = project.save_project(db, CTX, None, "P", [{"name": "A", "amount_usd": "300"},
                                                 {"name": "B", "amount_usd": "100"}], [rig.id], [])
    db.execute(delete(PartnerAllocation))
    ids = {n: db.scalars(select(Partner.id).where(Partner.name == n)).one() for n in "AB"}
    return p, rig, ids


def day_of(db, rig, day, policy="allocate", *, mining="10", elec="8", kwh="80"):
    """One day of the rig: 80 kWh at the real tariff of $0.10, then the split."""
    db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id,
                                            DailyDevicePnl.day == day))
    pnl(db, rig, day, mining=mining, elec=elec, kwh_m=kwh)
    distribution.distribute_day(db, day, policy)


def realized(db, day):
    out: dict[int, dict[str, D]] = {}
    for a in db.scalars(select(PartnerAllocation).where(
            PartnerAllocation.day == day, PartnerAllocation.nature == DistributionNature.REALIZED)):
        row = out.setdefault(a.partner_id, dict.fromkeys(("electricity", "net"), D(0)))
        row["electricity"] += a.electricity_usd
        row["net"] += a.net_usd
    return out


def priced(db, monkeypatch, pid, amount, currency="USD", on=DAY1, project_id=None):
    today_is(monkeypatch, on)
    if amount is None:
        return partner_price.clear_price(db, CTX, pid, project_id)
    return partner_price.set_price(db, CTX, pid, D(amount), currency, project_id)


class TestOwnPrice:
    def test_a_partner_without_a_price_is_charged_as_before(self, db, monkeypatch):
        _p, rig, ids = world(db)
        day_of(db, rig, DAY1)
        before = realized(db, DAY1)[ids["B"]]
        assert before == {"electricity": D(4), "net": D("-1.5")}  # half the electricity
        priced(db, monkeypatch, ids["A"], "0.05")
        day_of(db, rig, DAY1)
        assert realized(db, DAY1)[ids["B"]] == before

    def test_own_price_charges_their_kwh_at_their_price(self, db, monkeypatch):
        _p, rig, ids = world(db)
        priced(db, monkeypatch, ids["A"], "0.05")
        day_of(db, rig, DAY1)
        a = realized(db, DAY1)[ids["A"]]
        assert a["electricity"] == D(80) * D("0.5") * D("0.05") == D(2)  # their equal half
        assert a["net"] == D("7.5") - D(2)

    def test_local_price_uses_the_stored_rate(self, db, monkeypatch):
        _p, rig, ids = world(db)
        db.execute(delete(FxRate).where(FxRate.base == "LOCAL"))
        db.add(FxRate(base="LOCAL", quote="USD", rate=D("2.65"), source="test",
                      as_of=datetime(2026, 11, 1, tzinfo=UTC)))
        db.flush()
        priced(db, monkeypatch, ids["A"], "0.010", "LOCAL")
        assert partner_price.usd_per_kwh_on(db, ids["A"], DAY1) == D("0.0265")
        day_of(db, rig, DAY1)
        assert realized(db, DAY1)[ids["A"]]["electricity"] == D(40) * D("0.0265")

    def test_local_before_any_rate_uses_the_earliest(self, db, monkeypatch):
        _p, _rig, ids = world(db)
        db.execute(delete(FxRate).where(FxRate.base == "LOCAL"))
        db.add(FxRate(base="LOCAL", quote="USD", rate=D("2.65"), source="test",
                      as_of=datetime(2026, 11, 1, tzinfo=UTC)))
        db.flush()
        priced(db, monkeypatch, ids["A"], "0.010", "LOCAL", on=date(2026, 10, 1))
        assert partner_price.usd_per_kwh_on(db, ids["A"], date(2026, 10, 5)) == D("0.0265")

    def test_days_before_the_price_do_not_move(self, db, monkeypatch):
        _p, rig, ids = world(db)
        day_of(db, rig, DAY0)
        before = realized(db, DAY0)
        priced(db, monkeypatch, ids["A"], "0.05")
        day_of(db, rig, DAY0)
        assert realized(db, DAY0) == before
        assert partner_price.price_on(db, ids["A"], DAY0) is None
        assert partner_price.price_on(db, ids["A"], DAY1) == (D("0.05"), "USD")

    def test_the_gap_is_charged_to_nobody(self, db, monkeypatch):
        _p, rig, ids = world(db)
        day_of(db, rig, DAY1)
        before = realized(db, DAY1)
        priced(db, monkeypatch, ids["A"], "0.05")
        day_of(db, rig, DAY1)
        after = realized(db, DAY1)
        assert after[ids["B"]] == before[ids["B"]]
        assert after[ids["A"]]["net"] - before[ids["A"]]["net"] == D(4) - D(2)
        row = db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id,
                                                      DailyDevicePnl.day == DAY1)).one()
        assert row.electricity_cost == D(8)
        assert partner_price.saved_usd(db, ids["A"]) == D(2)

    def test_zero_tariff_day_still_charges_the_price(self, db, monkeypatch):
        _p, rig, ids = world(db)
        priced(db, monkeypatch, ids["A"], "0.05")
        tariff(db, "0", since=DAY0)
        rate(db, rig, power_w_mining=1000)
        start = accounting_day_bounds(DAY1, "Asia/Bahrain")[0]
        snapshots(db, rig, OperatingState.RUNNING, start, 10)  # 10 h at 1 kW: 10 kWh, $0
        distribution.recompute_range(db, CTX, DAY1, DAY1)
        row = db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id,
                                                      DailyDevicePnl.day == DAY1)).one()
        assert (row.energy_kwh_estimated, row.electricity_cost) == (D(10), D(0))
        got = realized(db, DAY1)
        assert got[ids["A"]]["electricity"] == D(10) * D("0.5") * D("0.05")
        assert got[ids["B"]]["electricity"] == D(0)

    def test_same_day_twice_replaces(self, db, monkeypatch):
        _p, _rig, ids = world(db)
        priced(db, monkeypatch, ids["A"], "0.05")
        priced(db, monkeypatch, ids["A"], "0.04")
        rows = db.scalars(select(PartnerElectricityPrice).where(
            PartnerElectricityPrice.partner_id == ids["A"])).all()
        assert [(r.effective_from, r.amount, r.currency) for r in rows] == [
            (DAY1, D("0.04"), "USD")]

    def test_clear_returns_to_the_tariff(self, db, monkeypatch):
        _p, rig, ids = world(db)
        priced(db, monkeypatch, ids["A"], "0.05")
        priced(db, monkeypatch, ids["A"], None, on=DAY2)
        assert partner_price.price_on(db, ids["A"], DAY2) is None
        assert partner_price.usd_per_kwh_on(db, ids["A"], DAY2) is None
        day_of(db, rig, DAY2)
        assert realized(db, DAY2)[ids["A"]]["electricity"] == D(4)
        assert [(h["effective_from"], h["amount"]) for h in partner_price.history(db, ids["A"])] \
            == [(DAY2, None), (DAY1, D("0.05"))]

    def test_one_price_in_two_projects(self, db, monkeypatch):
        _p, rig, ids = world(db)
        rig2 = device(db, "Rig 2")
        project.save_project(db, CTX, None, "Q", [{"name": "A", "amount_usd": "100"},
                                                 {"name": "C", "amount_usd": "100"}], [rig2.id], [])
        assert db.scalar(select(Partner.id).where(Partner.name == "A")) == ids["A"]
        priced(db, monkeypatch, ids["A"], "0.05")
        db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.day == DAY1))
        pnl(db, rig, DAY1, mining="10", elec="8", kwh_m="80")
        pnl(db, rig2, DAY1, mining="10", elec="4", kwh_m="40")
        distribution.distribute_day(db, DAY1, "allocate")
        # 40 kWh on P and 20 on Q, at $0.05
        assert realized(db, DAY1)[ids["A"]]["electricity"] == D(60) * D("0.05")

    def test_carry_forward_keeps_their_own_electricity(self, db, monkeypatch):
        _p, rig, ids = world(db)
        day_of(db, rig, DAY1, "carry_forward")
        before = realized(db, DAY1)
        priced(db, monkeypatch, ids["A"], "0.05")
        day_of(db, rig, DAY1, "carry_forward")
        after = realized(db, DAY1)
        assert after[ids["A"]]["electricity"] == D(2)
        assert after[ids["B"]] == before[ids["B"]]
        assert after[ids["A"]]["net"] >= before[ids["A"]]["net"]

    def test_netted_electricity_is_not_charged_again(self, db, monkeypatch):
        _p, rig, ids = world(db)
        priced(db, monkeypatch, ids["A"], "0.05")
        db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id))
        row = pnl(db, rig, DAY1, mining="10", elec="0", kwh_m="80")
        row.electricity_already_netted = True
        db.flush()
        distribution.distribute_day(db, DAY1, "allocate")
        assert realized(db, DAY1)[ids["A"]]["electricity"] == D(0)

    def test_refused_values(self, db, monkeypatch):
        _p, _rig, ids = world(db)
        with pytest.raises(partner_price.PriceError):
            priced(db, monkeypatch, ids["A"], "-0.01")
        with pytest.raises(partner_price.PriceError):
            priced(db, monkeypatch, ids["A"], "0.01", "EUR")
        assert db.scalars(select(PartnerElectricityPrice)).all() == []

    def test_set_price_recomputes_today(self, db, monkeypatch):
        _p, rig, ids = world(db)
        today = DAY1
        today_is(monkeypatch, today)
        tariff(db, "0.10", since=DAY0)
        rate(db, rig, power_w_mining=1000)
        start = accounting_day_bounds(today, "Asia/Bahrain")[0]
        snapshots(db, rig, OperatingState.RUNNING, start, 10)
        distribution.recompute_range(db, CTX, today, today)
        assert realized(db, today)[ids["A"]]["electricity"] == D("0.5")
        partner_price.set_price(db, CTX, ids["A"], D("0.05"), "USD")
        assert realized(db, today)[ids["A"]]["electricity"] == D("0.25")
        assert realized(db, today - timedelta(days=1)) == {}


def two_projects(db):
    """P as in `world`, and Q: A and C own a second rig 1 : 1. A is in both."""
    p, rig, ids = world(db)
    rig2 = device(db, "Rig 2")
    q = project.save_project(db, CTX, None, "Q", [{"name": "A", "amount_usd": "100"},
                                                 {"name": "C", "amount_usd": "100"}], [rig2.id], [])
    ids["C"] = db.scalars(select(Partner.id).where(Partner.name == "C")).one()
    return p, q, rig, rig2, ids


def both_days(db, rig, rig2, day):
    """80 kWh on P ($8 at the tariff) and 40 kWh on Q ($4): A has 40 kWh on P and 20 on Q."""
    db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.day == day))
    pnl(db, rig, day, mining="10", elec="8", kwh_m="80")
    pnl(db, rig2, day, mining="10", elec="4", kwh_m="40")
    distribution.distribute_day(db, day, "allocate")


def electricity_by_project(db, day, pid, *projects):
    """`pid`'s realized electricity on `day` in each of these projects."""
    out = []
    for proj in projects:
        assets = distribution.project_asset_ids(db, proj.id)
        out.append(sum((a.electricity_usd for a in db.scalars(select(PartnerAllocation).where(
            PartnerAllocation.day == day, PartnerAllocation.partner_id == pid,
            PartnerAllocation.asset_id.in_(assets),
            PartnerAllocation.nature == DistributionNature.REALIZED))), D(0)))
    return tuple(out)


class TestPerProjectPrice:
    """The owner's request of 2026-11-27: each project can have its own price for a partner, or
    one price for all their projects. The last one set wins, from its day."""

    def test_a_project_price_applies_to_that_project_only(self, db, monkeypatch):
        p, q, rig, rig2, ids = two_projects(db)
        priced(db, monkeypatch, ids["A"], "0.05", project_id=p.id)
        both_days(db, rig, rig2, DAY1)
        assert electricity_by_project(db, DAY1, ids["A"], p, q) == (D(2), D(2))
        assert partner_price.price_on(db, ids["A"], DAY1, q.id) is None
        assert partner_price.price_on(db, ids["A"], DAY1) is None  # no "all" price

    def test_all_covers_every_project(self, db, monkeypatch):
        p, q, rig, rig2, ids = two_projects(db)
        priced(db, monkeypatch, ids["A"], "0.05")
        both_days(db, rig, rig2, DAY1)
        assert electricity_by_project(db, DAY1, ids["A"], p, q) == (D(2), D(1))

    def test_a_later_all_overrides_an_earlier_project_price(self, db, monkeypatch):
        p, q, rig, rig2, ids = two_projects(db)
        priced(db, monkeypatch, ids["A"], "0.05", project_id=p.id)
        priced(db, monkeypatch, ids["A"], "0.08", on=DAY2)
        both_days(db, rig, rig2, DAY1)
        both_days(db, rig, rig2, DAY2)
        assert electricity_by_project(db, DAY1, ids["A"], p, q) == (D(2), D(2))
        assert electricity_by_project(db, DAY2, ids["A"], p, q) == (D("3.2"), D("1.6"))

    def test_all_set_later_the_same_day_overrides_too(self, db, monkeypatch):
        p, q, rig, rig2, ids = two_projects(db)
        priced(db, monkeypatch, ids["A"], "0.05", project_id=p.id)
        priced(db, monkeypatch, ids["A"], "0.08")
        both_days(db, rig, rig2, DAY1)
        assert electricity_by_project(db, DAY1, ids["A"], p, q) == (D("3.2"), D("1.6"))

    def test_a_later_project_price_overrides_all_for_that_project_only(self, db, monkeypatch):
        p, q, rig, rig2, ids = two_projects(db)
        priced(db, monkeypatch, ids["A"], "0.08")
        priced(db, monkeypatch, ids["A"], "0.05", on=DAY2, project_id=p.id)
        both_days(db, rig, rig2, DAY2)
        assert electricity_by_project(db, DAY2, ids["A"], p, q) == (D(2), D("1.6"))
        assert partner_price.price_on(db, ids["A"], DAY2) == (D("0.08"), "USD")

    def test_clearing_a_project_falls_back_to_all(self, db, monkeypatch):
        p, q, rig, rig2, ids = two_projects(db)
        priced(db, monkeypatch, ids["A"], "0.08")
        priced(db, monkeypatch, ids["A"], "0.05", project_id=p.id)
        priced(db, monkeypatch, ids["A"], None, on=DAY2, project_id=p.id)
        both_days(db, rig, rig2, DAY2)
        assert electricity_by_project(db, DAY2, ids["A"], p, q) == (D("3.2"), D("1.6"))
        assert partner_price.applies_on(db, ids["A"], DAY2, p.id)[1] == "all"

    def test_clearing_a_project_without_all_falls_back_to_the_tariff(self, db, monkeypatch):
        p, q, rig, rig2, ids = two_projects(db)
        priced(db, monkeypatch, ids["A"], "0.05", project_id=p.id)
        priced(db, monkeypatch, ids["A"], None, on=DAY2, project_id=p.id)
        both_days(db, rig, rig2, DAY2)
        assert electricity_by_project(db, DAY2, ids["A"], p, q) == (D(4), D(2))
        assert partner_price.applies_on(db, ids["A"], DAY2, p.id) == (None, "tariff")
        # a later "all" still reaches that project
        priced(db, monkeypatch, ids["A"], "0.08", on=DAY2)
        both_days(db, rig, rig2, DAY2)
        assert electricity_by_project(db, DAY2, ids["A"], p, q) == (D("3.2"), D("1.6"))

    def test_clearing_a_project_with_no_own_price_writes_nothing(self, db, monkeypatch):
        p, _q, _rig, _rig2, ids = two_projects(db)
        priced(db, monkeypatch, ids["A"], "0.08")
        priced(db, monkeypatch, ids["A"], None, on=DAY2, project_id=p.id)
        rows = db.scalars(select(PartnerElectricityPrice)).all()
        assert [(r.project_id, r.amount) for r in rows] == [(None, D("0.08"))]

    def test_same_day_replaces_and_moves_to_the_end(self, db, monkeypatch):
        p, q, rig, rig2, ids = two_projects(db)
        priced(db, monkeypatch, ids["A"], "0.08")
        priced(db, monkeypatch, ids["A"], "0.05", project_id=p.id)
        priced(db, monkeypatch, ids["A"], "0.04", project_id=p.id)
        rows = db.scalars(select(PartnerElectricityPrice).order_by(
            PartnerElectricityPrice.id)).all()
        assert [(r.project_id, r.amount) for r in rows] == [(None, D("0.08")), (p.id, D("0.04"))]
        # "all" set again that day replaces its row, which now comes last: it wins over P's
        priced(db, monkeypatch, ids["A"], "0.07")
        rows = db.scalars(select(PartnerElectricityPrice).order_by(
            PartnerElectricityPrice.id)).all()
        assert [(r.project_id, r.amount) for r in rows] == [(p.id, D("0.04")), (None, D("0.07"))]
        both_days(db, rig, rig2, DAY1)
        assert electricity_by_project(db, DAY1, ids["A"], p, q) == (D("2.8"), D("1.4"))

    def test_a_project_the_partner_is_not_in_is_refused(self, db, monkeypatch):
        p, q, _rig, _rig2, ids = two_projects(db)
        with pytest.raises(partner_price.PriceError, match="project"):
            priced(db, monkeypatch, ids["B"], "0.05", project_id=q.id)
        with pytest.raises(partner_price.PriceError, match="project"):
            priced(db, monkeypatch, ids["C"], None, project_id=p.id)
        assert db.scalars(select(PartnerElectricityPrice)).all() == []

    def test_history_names_the_scope(self, db, monkeypatch):
        p, _q, _rig, _rig2, ids = two_projects(db)
        priced(db, monkeypatch, ids["A"], "0.08")
        priced(db, monkeypatch, ids["A"], "0.05", on=DAY2, project_id=p.id)
        assert [(h["effective_from"], h["project_id"], h["project"], h["amount"])
                for h in partner_price.history(db, ids["A"])] == [
            (DAY2, p.id, "P", D("0.05")), (DAY1, None, None, D("0.08"))]

    def test_one_all_row_per_partner_and_day(self, db):
        _p, _rig, ids = world(db)
        for _ in range(2):
            db.add(PartnerElectricityPrice(partner_id=ids["A"], effective_from=DAY1,
                                           amount=D("0.05"), currency="USD"))
        with pytest.raises(IntegrityError):
            db.flush()


class TestProjectModes:
    """Fix round 1: one project can go to the grid tariff while a price for all is set, and back
    to following the price for all."""

    def test_one_project_on_the_tariff_while_all_is_priced(self, db, monkeypatch):
        p, q, rig, rig2, ids = two_projects(db)
        priced(db, monkeypatch, ids["A"], "0.08")
        today_is(monkeypatch, DAY2)
        partner_price.set_tariff(db, CTX, ids["A"], p.id)
        both_days(db, rig, rig2, DAY2)
        # P at the real cost (half of $8), Q still on the price for all
        assert electricity_by_project(db, DAY2, ids["A"], p, q) == (D(4), D("1.6"))
        assert partner_price.applies_on(db, ids["A"], DAY2, p.id) == (None, "tariff")
        assert partner_price.price_on(db, ids["A"], DAY2) == (D("0.08"), "USD")
        [row] = [h for h in partner_price.history(db, ids["A"]) if h["project_id"] == p.id]
        assert (row["amount"], row["use_tariff"]) == (None, True)

        partner_price.follow_all(db, CTX, ids["A"], p.id)
        both_days(db, rig, rig2, DAY2)
        assert electricity_by_project(db, DAY2, ids["A"], p, q) == (D("3.2"), D("1.6"))
        assert partner_price.applies_on(db, ids["A"], DAY2, p.id)[1] == "all"

    def test_tariff_when_already_on_it_writes_nothing(self, db, monkeypatch):
        p, _q, _rig, _rig2, ids = two_projects(db)
        today_is(monkeypatch, DAY1)
        partner_price.set_tariff(db, CTX, ids["A"], p.id)
        partner_price.follow_all(db, CTX, ids["A"], p.id)
        assert db.scalars(select(PartnerElectricityPrice)).all() == []

    def test_a_later_all_still_overrides_a_project_on_the_tariff(self, db, monkeypatch):
        p, q, rig, rig2, ids = two_projects(db)
        today_is(monkeypatch, DAY1)
        partner_price.set_tariff(db, CTX, ids["A"], p.id)  # nothing to do yet: no price at all
        priced(db, monkeypatch, ids["A"], "0.08")
        today_is(monkeypatch, DAY1)
        partner_price.set_tariff(db, CTX, ids["A"], p.id)
        priced(db, monkeypatch, ids["A"], "0.07", on=DAY2)
        both_days(db, rig, rig2, DAY2)
        assert electricity_by_project(db, DAY2, ids["A"], p, q) == (D("2.8"), D("1.4"))

    def test_follow_all_is_for_a_project(self, db, monkeypatch):
        _p, _q, _rig, _rig2, ids = two_projects(db)
        today_is(monkeypatch, DAY1)
        with pytest.raises(partner_price.PriceError):
            partner_price.follow_all(db, CTX, ids["A"], None)

    def test_tariff_is_only_marked_on_a_project_row(self, db):
        _p, _rig, ids = world(db)
        db.add(PartnerElectricityPrice(partner_id=ids["A"], effective_from=DAY1, amount=None,
                                       currency="USD", use_tariff=True))
        with pytest.raises(IntegrityError):
            db.flush()

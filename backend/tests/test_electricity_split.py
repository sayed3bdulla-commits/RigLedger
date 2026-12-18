"""Electricity comes off every partner of an asset equally on every day: on 2026-11-27 the owner
took back the split by percents or ownership of 2026-11-26 (their own price per kWh is how a
partner pays less). And removing a project that has nothing on the books."""

from datetime import UTC, date, datetime
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, select

from app.models import (
    AppSetting,
    Asset,
    DailyDevicePnl,
    Partner,
    PartnerAllocation,
    Project,
)
from app.models.common import (
    DistributionNature,
    Role,
)
from app.services import distribution, project
from tests.test_accounting import CTX, device
from tests.test_auth_api import logged_in
from tests.test_home import pnl

pytestmark = pytest.mark.integration

BEFORE = date(2026, 11, 19)
AFTER = date(2026, 11, 21)


def world(db, x="929", y="71"):
    """Project P with X (92.9%) and Y (7.1%) holding one rig; no results yet."""
    rig = device(db, "Rig")
    p = project.save_project(db, CTX, None, "P", [{"name": "X", "amount_usd": x},
                                                 {"name": "Y", "amount_usd": y}], [rig.id], [])
    db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id))
    db.execute(delete(PartnerAllocation))
    ids = [db.scalars(select(Partner.id).where(Partner.name == n)).one() for n in "XY"]
    return p, rig, ids


def balances_on(db, p):
    """Each partner's balance on the project, as the projects page shows it."""
    view = next(v for v in project.overview(db)["projects"] if v["id"] == p.id)
    return {r["id"]: r["balance_usd"] for r in view["partners"]}


def realized(db, day):
    return {a.partner_id: a for a in db.scalars(select(PartnerAllocation).where(
        PartnerAllocation.day == day, PartnerAllocation.nature == DistributionNature.REALIZED))}


class TestEqualSplit:
    def test_electricity_comes_off_every_partner_equally_on_every_day(self, db):
        _p, rig, (x, y) = world(db)
        for day in (BEFORE, AFTER):
            pnl(db, rig, day, mining="10", elec="8", other="1")
            distribution.distribute_day(db, day, "allocate")
            got = realized(db, day)
            assert got[x].electricity_usd == got[y].electricity_usd == D(4)
            assert got[x].revenue_usd == D("9.29")  # income still by ownership
            assert got[x].net_usd + got[y].net_usd == D(1)

    def test_a_small_partner_pays_half_the_electricity(self, db):
        # What the owner wants back on 2026-11-27: Y (7.1%) is negative on this day; their own
        # price per kWh is how they pay less.
        _p, rig, (_x, y) = world(db)
        pnl(db, rig, AFTER, mining="10", elec="8")
        distribution.distribute_day(db, AFTER, "allocate")
        assert realized(db, AFTER)[y].net_usd == D("0.71") - D(4)

    def test_the_old_rule_setting_is_ignored(self, db):
        _p, rig, (x, y) = world(db)
        db.add(AppSetting(key="electricity_split_from", value=BEFORE.isoformat(),
                          effective_from=datetime.now(UTC), reason="test"))
        db.flush()
        pnl(db, rig, AFTER, mining="10", elec="8")
        distribution.distribute_day(db, AFTER, "allocate")
        got = realized(db, AFTER)
        assert got[x].electricity_usd == got[y].electricity_usd == D(4)

    def test_the_project_form_no_longer_takes_an_electricity_percent(self, api):
        csrf = logged_in(api, "boss", Role.ADMIN)
        with api.session() as s:
            rig = device(s, "Rig").id
            s.commit()
        body = {"name": "P", "device_ids": [rig], "partners": [
            {"name": "A", "amount_usd": "60", "electricity_percent": "70"},
            {"name": "B", "amount_usd": "40", "electricity_percent": "20"}]}
        ok = api.client.post("/api/projects", json=body, headers={"X-CSRF-Token": csrf})
        assert ok.status_code == 200, ok.text  # an old page's extra field is ignored
        [view] = ok.json()["projects"]
        assert "electricity_custom" not in view
        assert all("electricity_percent" not in r for r in view["partners"])


class TestRemoveProject:
    """Archiving and deleting with money on the books: tests/test_project_archive.py."""

    def test_an_empty_project_is_deleted(self, db):
        p = Project(name="RTX 5090", kind="gpu")
        db.add(p)
        db.flush()
        pool = project._pool(db, CTX, p)  # noqa: SLF001
        assert not project.has_history(db, p)
        assert project.delete_project(db, CTX, p) == "deleted"
        db.expire_all()
        assert db.get(Project, p.id) is None and db.get(Asset, pool.id) is None

    def test_the_route_says_which(self, api):
        csrf = logged_in(api, "boss", Role.ADMIN)
        with api.session() as s:
            empty = Project(name="Empty", kind="gpu")
            s.add(empty)
            s.commit()
            pid = empty.id
        r = api.client.delete(f"/api/projects/{pid}", headers={"X-CSRF-Token": csrf})
        assert r.status_code == 200, r.text
        assert r.json()["removed"] == "deleted"
        with api.session() as s:
            assert s.get(Project, pid) is None


class TestReportForOnePartner:
    def test_each_partners_own_day_matches_their_allocation(self, db):
        from app.services import reports

        _p, rig, (x, y) = world(db)
        for day, mining in ((BEFORE, "10"), (AFTER, "6")):
            pnl(db, rig, day, mining=mining, elec="2", fees="1")
            distribution.distribute_day(db, day, "allocate")
        report = reports.daily_rows(db, BEFORE, AFTER, kind="gpu")
        for row in report["rows"]:
            for pid, a in realized(db, row["day"]).items():
                assert row["partner_parts"][pid] == {
                    "revenue": a.revenue_usd, "fees": a.fees_usd, "electricity": a.electricity_usd,
                    "expenses": a.expenses_usd, "net": a.net_usd}
                assert row["partners"][pid] == a.net_usd
        totals = report["totals"]
        for pid in (x, y):
            assert totals["partner_parts"][pid]["net"] == totals["partners"][pid]
        assert sum(t["net"] for t in totals["partner_parts"].values()) == D(10)

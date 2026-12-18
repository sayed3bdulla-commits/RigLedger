"""Round 3, part E: the reports' per-project and all-time tabs, and partners' capital recovery."""

from datetime import timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, select

from app.core.timeutil import utcnow
from app.models import DailyDevicePnl, DeviceGpu, Expense, Partner, PartnerAllocation, Project
from app.models.common import AssetKind, ExpenseAllocation, ExpenseCategory, OwnershipMethod, Role
from app.services import accounting, cards, distribution, home, ownership, project, reports
from tests.test_accounting import CTX, device
from tests.test_auth_api import logged_in
from tests.test_cards import NOW as CARDS_NOW
from tests.test_cards import A, installed, seen
from tests.test_home import asic, pnl

pytestmark = pytest.mark.integration

MONEY = ("rental_revenue_actual", "mining_revenue_actual", "mining_revenue_unconfirmed", "fees",
         "electricity_cost", "other_expenses", "net_profit_actual")


def new_project(db, name, kind="gpu"):
    p = Project(name=name, kind=kind)
    db.add(p)
    db.flush()
    return p


def asset_in(db, project_, *, device_id=None, card=None, name="a"):
    a = ownership.create_asset(
        db, CTX, kind=AssetKind.GPU_CARD if card else AssetKind.DEVICE, name=name,
        ownership_method=OwnershipMethod.FIXED_PERCENT, device_id=device_id,
        device_gpu_id=card.id if card else None)
    a.project_id = project_.id if project_ else None
    db.flush()
    return a


def pool_in(db, project_, day, amount):
    pool = ownership.create_asset(db, CTX, kind=AssetKind.SHARED_POOL, name=f"Pool {amount}",
                                  ownership_method=OwnershipMethod.FIXED_PERCENT)
    pool.project_id = project_.id
    db.add(Expense(incurred_on=day, category=ExpenseCategory.INTERNET, description="isp",
                   amount_usd=D(amount), allocation=ExpenseAllocation.SHARED_POOL,
                   asset_id=pool.id))
    db.flush()


def by_project(rep):
    return {r["project_id"]: r for r in rep["projects"]}


class TestPerProject:
    def test_projects_add_up_to_the_report_totals(self, db):
        day = accounting.business_today(db) - timedelta(days=3)
        alpha, beta = new_project(db, "Alpha"), new_project(db, "Beta")
        whole = device(db, "Whole")  # held whole by Alpha
        asset_in(db, alpha, device_id=whole.id)
        split = device(db, "Split", cards=2)  # one card in each project
        c0, c1 = db.scalars(select(DeviceGpu).where(DeviceGpu.device_id == split.id)
                            .order_by(DeviceGpu.slot)).all()
        asset_in(db, alpha, card=c0, name="c0")
        asset_in(db, beta, card=c1, name="c1")
        nobody = device(db, "Nobody's")  # no asset: its days go to no project
        for d in (day, day + timedelta(days=1)):
            pnl(db, whole, d, rental="6", mining="4", unconfirmed="1", fees="0.5", elec="2")
            pnl(db, split, d, rental="10", mining="3", elec="1", other="1")
            pnl(db, nobody, d, mining="2", elec="0.5")
        pool_in(db, beta, day, "1.5")

        rep = reports.daily_rows(db, day, day + timedelta(days=1), kind="gpu")
        rows = by_project(rep)
        assert list(rows) == [alpha.id, beta.id, None]
        assert rows[alpha.id]["name"] == "Alpha" and rows[None]["name"] is None
        for k in MONEY:
            assert sum((r[k] for r in rep["projects"]), D(0)) == rep["totals"][k], k
        # whole machine to Alpha, the split machine half each, the pool's expense to Beta
        assert rows[alpha.id]["rental_revenue_actual"] == 12 + 10
        assert rows[beta.id]["rental_revenue_actual"] == 10
        assert rows[beta.id]["other_expenses"] == D("1") + D("1.5")
        assert rows[beta.id]["net_profit_actual"] == 2 * D("5.5") - D("1.5")
        assert rows[None]["net_profit_actual"] == 2 * D("1.5")
        assert rows[alpha.id]["days"] == 4 and rows[None]["days"] == 2
        assert rows[alpha.id]["income"] == 2 * (6 + 4 + 1) + 2 * D("6.5")

    def test_one_project_report_has_only_that_project(self, db):
        day = accounting.business_today(db) - timedelta(days=1)
        alpha, beta = new_project(db, "Alpha"), new_project(db, "Beta")
        split = device(db, "Split", cards=2)
        c0, c1 = db.scalars(select(DeviceGpu).where(DeviceGpu.device_id == split.id)
                            .order_by(DeviceGpu.slot)).all()
        asset_in(db, alpha, card=c0, name="c0")
        asset_in(db, beta, card=c1, name="c1")
        pnl(db, split, day, rental="10", mining="3", elec="1")
        rep = reports.daily_rows(db, day, day, project_id=beta.id, kind="gpu")
        (only,) = rep["projects"]
        assert only["project_id"] == beta.id
        for k in MONEY:
            assert only[k] == rep["totals"][k], k
        assert only["net_profit_actual"] == 6


class TestMovedMachine:
    def test_days_before_the_move_go_to_the_old_project_and_after_to_the_new(self, db):
        rig = device(db, name="Rig")
        cards.detect(db, CTX, rig, [seen(0, A)], CARDS_NOW)
        old = project.save_project(db, CTX, None, "Old", [{"name": "X", "amount_usd": "1"}],
                                   [rig.id], [])
        new = project.save_project(db, CTX, None, "New", [{"name": "Y", "amount_usd": "1"}],
                                   [], [])
        today = accounting.business_today(db)
        [card] = installed(db, rig)
        card.installed_on = today - timedelta(days=30)
        db.flush()
        start = today - timedelta(days=4)
        project.move_device(db, CTX, rig, new, start)
        db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id))
        first = today - timedelta(days=6)
        for i in range(6):  # 2 days before the move, 4 from it
            pnl(db, rig, first + timedelta(days=i), rental="10", mining="2", elec="1")

        rep = reports.daily_rows(db, first, today - timedelta(days=1), kind="gpu")
        rows = by_project(rep)
        assert set(rows) == {old.id, new.id}
        assert (rows[old.id]["days"], rows[new.id]["days"]) == (2, 4)
        assert rows[old.id]["rental_revenue_actual"] == 20
        assert rows[new.id]["rental_revenue_actual"] == 40
        assert rows[old.id]["net_profit_actual"] == 22 and rows[new.id]["net_profit_actual"] == 44
        for k in MONEY:
            assert sum((r[k] for r in rep["projects"]), D(0)) == rep["totals"][k], k
        # the per-machine tab: one row per card, each with its own days and share
        old_row, new_row = rep["machines"]
        assert (old_row["project"], old_row["days"], old_row["net_profit_actual"]) == ("Old", 2, 22)
        assert (new_row["project"], new_row["days"], new_row["net_profit_actual"]) == ("New", 4, 44)
        assert old_row["device_id"] == new_row["device_id"] == rig.id
        assert old_row["asset_id"] != new_row["asset_id"]
        for k in MONEY:
            assert sum((r[k] for r in rep["machines"]), D(0)) == rep["totals"][k], k
        # no results on the move's day: the rows still hold their own days
        db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id,
                                                DailyDevicePnl.day == start))
        gap = reports.daily_rows(db, first, today - timedelta(days=1), kind="gpu")
        assert [r["days"] for r in gap["machines"]] == [2, 3]
        pnl(db, rig, start, rental="10", mining="2", elec="1")
        # each project's own report agrees with its row
        for p in (old, new):
            own = reports.daily_rows(db, first, today - timedelta(days=1), project_id=p.id,
                                     kind="gpu")
            assert own["totals"]["net_profit_actual"] == rows[p.id]["net_profit_actual"]

    def test_a_machine_that_did_not_move_has_one_row(self, db):
        day = accounting.business_today(db) - timedelta(days=2)
        alpha = new_project(db, "Alpha")
        whole = device(db, "Whole")
        asset_in(db, alpha, device_id=whole.id)
        pnl(db, whole, day, mining="1")
        pnl(db, whole, day + timedelta(days=1), mining="1")
        (machine,) = reports.daily_rows(db, day, day + timedelta(days=1))["machines"]
        assert (machine["name"], machine["project"], machine["days"]) == ("Whole", "Alpha", 2)

    def test_a_two_card_machine_gives_each_card_its_share_exactly(self, db):
        day = accounting.business_today(db) - timedelta(days=2)
        alpha, beta = new_project(db, "Alpha"), new_project(db, "Beta")
        split = device(db, "Split", cards=2)
        c0, c1 = db.scalars(select(DeviceGpu).where(DeviceGpu.device_id == split.id)
                            .order_by(DeviceGpu.slot)).all()
        asset_in(db, alpha, card=c0, name="c0")
        asset_in(db, beta, card=c1, name="c1")
        pnl(db, split, day, rental="10", mining="3", elec="1")
        pool_in(db, beta, day, "1.5")
        rep = reports.daily_rows(db, day, day, kind="gpu")
        first, second = rep["machines"]
        assert (first["project"], second["project"]) == ("Alpha", "Beta")
        assert first["rental_revenue_actual"] == second["rental_revenue_actual"] == 5
        assert rep["shared_costs"] == D("1.5")
        for k in MONEY:
            shared = rep["shared_costs"]
            plus = shared if k == "other_expenses" else -shared if k == "net_profit_actual" else 0
            assert sum((r[k] for r in rep["machines"]), D(0)) + plus == rep["totals"][k], k
        own = reports.daily_rows(db, day, day, project_id=beta.id, kind="gpu")
        (only,) = own["machines"]
        assert only["project"] == "Beta" and only["rental_revenue_actual"] == 5

    def test_a_project_holding_two_of_three_cards_splits_them_evenly(self, db):
        day = accounting.business_today(db) - timedelta(days=2)
        x, y = new_project(db, "X"), new_project(db, "Y")
        rig = device(db, "Trio", cards=3)
        a, b, c = db.scalars(select(DeviceGpu).where(DeviceGpu.device_id == rig.id)
                             .order_by(DeviceGpu.slot)).all()
        asset_in(db, x, card=a, name="a")
        asset_in(db, x, card=b, name="b")
        asset_in(db, y, card=c, name="c")
        pnl(db, rig, day, rental="9", mining="3", elec="1.5")
        own = reports.daily_rows(db, day, day, project_id=x.id, kind="gpu")
        first, second = own["machines"]
        assert first["rental_revenue_actual"] == second["rental_revenue_actual"] == 3
        assert first["mining_revenue_actual"] == second["mining_revenue_actual"] == 1
        assert first["electricity_cost"] == second["electricity_cost"] == D("0.5")
        for k in MONEY:
            assert sum((r[k] for r in own["machines"]), D(0)) == own["totals"][k], k
        for k in ("energy_kwh_measured", "energy_kwh_estimated"):
            assert sum((r[k] for r in own["machines"]), D(0)) == own["totals"][k], k


class TestAllTime:
    def test_cards_add_up_to_the_all_time_totals_and_match_the_dashboard(self, db):
        today = accounting.business_today(db)
        two = device(db, "Two", cards=2)
        one = device(db, "One", cards=1)
        bare = device(db, "Bare")  # no card on record: its own line
        miner = asic(db, "Miner 1")  # the other side
        for i in (5, 3, 1):
            d = today - timedelta(days=i)
            pnl(db, two, d, rental="8", mining="2", unconfirmed="1", fees="1", elec="2")
            pnl(db, one, d, mining="3", elec="1")
            pnl(db, miner, d, mining="50")
        pnl(db, bare, today - timedelta(days=1), mining="1")
        gp = new_project(db, "G")
        pool_in(db, gp, today - timedelta(days=3), "0.75")

        view = home.all_time(db, "gpu", utcnow())
        totals, items = view["totals"], view["items"]
        assert view["pool"] == D("0.75")
        assert sum((i["rental"] for i in items), D(0)) == totals["rental"] == 24
        assert sum((i["mining"] for i in items), D(0)) == totals["mining"] == 9 + 9 + 1
        assert sum((i["electricity"] for i in items), D(0)) == totals["electricity"] == 9
        assert sum((i["net"] for i in items), D(0)) - view["pool"] == totals["net"]
        # the totals are the reports page's "all" period for this side
        start, end = reports.resolve_period(db, "all", None, None)
        rep = reports.daily_rows(db, start, end, kind="gpu")["totals"]
        assert totals["net"] == rep["net_profit_actual"]
        assert totals["rental"] == rep["rental_revenue_actual"]
        assert totals["days"] == 3
        # one card of the two-card rig: half of each of its days
        k0 = home._card_ident(db.scalars(select(DeviceGpu).where(  # noqa: SLF001
            DeviceGpu.device_id == two.id).order_by(DeviceGpu.slot)).first())
        card = next(i for i in items if i["key"] == k0)
        assert (card["rental"], card["mining"], card["electricity"], card["net"]) == (
            12, D("4.5"), 3, 12)
        assert card["days"] == 3 and card["net_per_day"] == 4
        assert any(i["key"] == f"device:{bare.id}" and i["name"] == "Bare" for i in items)
        # read again (closed days from the cache): the same figures
        assert home.all_time(db, "gpu", utcnow()) == view
        home.clear_kwh_cache()
        assert home.all_time(db, "gpu", utcnow()) == view
        # the dashboard over 90 days sees the same per card
        dash = home.view(db, "gpu", 90, utcnow())
        sources = {s["key"]: s for s in dash["sources"]["items"]}
        for i in items:
            assert dash["period_totals"][i["key"]] == i["net"]
            assert (sources[i["key"]]["rental_usd"], sources[i["key"]]["mining_usd"]) == (
                i["rental"], i["mining"])
        # the ASIC side: one item per machine
        asic_view = home.all_time(db, "asic", utcnow())
        got = [(i["name"], i["net"], i["days"]) for i in asic_view["items"]]
        assert got == [("Miner 1", 150, 3)]

    def test_route(self, api):
        logged_in(api, "v", Role.VIEWER)
        r = api.client.get("/api/reports/all-time?kind=gpu")
        assert r.status_code == 200 and r.json()["items"] == []
        assert api.client.get("/api/reports/all-time?kind=x").status_code == 422


class TestCapitalRecovery:
    def setup(self, db):
        rig = device(db, "Rig")
        p = project.save_project(db, CTX, None, "P", [{"name": "X", "amount_usd": "600"},
                                                     {"name": "Y", "amount_usd": "400"}],
                                 [rig.id], [])
        today = accounting.business_today(db)
        db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id))
        db.execute(delete(PartnerAllocation))  # only the days below have results
        for back, net in ((40, "100"), (10, "50"), (5, "50")):
            day = today - timedelta(days=back)
            pnl(db, rig, day, mining=net)
            distribution.distribute_day(db, day, "allocate")
        x, y = (db.scalars(select(Partner.id).where(Partner.name == n)).one() for n in "XY")
        return p, today, x, y

    def test_recovered_remaining_and_days_left(self, db):
        p, today, x, y = self.setup(db)
        st = project.partners_statement(db, "gpu", today - timedelta(days=60), today)
        rows = {r["id"]: r for r in st["partners"]}
        rx, ry = rows[x]["recovery"], rows[y]["recovery"]
        assert (rx["capital"], rx["recovered"], rx["remaining"]) == (600, 120, 480)
        assert (rx["recent_net"], rx["recent_days"], rx["avg_daily"]) == (60, 2, 30)
        assert rx["days_left"] == 16 and rx["recovered_pct"] == D("20.0")
        assert (ry["recovered"], ry["remaining"], ry["days_left"]) == (80, 320, 16)
        # the same per project (one project here)
        (px,) = rows[x]["projects"]
        assert px["recovery"]["recovered"] == 120 and px["recovery"]["days_left"] == 16
        # due is unchanged: what they earned less what they were paid
        assert rows[x]["owed"] == 120 and rows[y]["owed"] == 80

    def test_paying_out_does_not_change_recovery_but_changes_due(self, db):
        p, today, x, _y = self.setup(db)
        before = {r["id"]: r for r in project.partners_statement(
            db, "gpu", today - timedelta(days=60), today)["partners"]}
        distribution.settle_partner(db, CTX, x, "gpu", today, D("100"))
        after = {r["id"]: r for r in project.partners_statement(
            db, "gpu", today - timedelta(days=60), today)["partners"]}
        assert after[x]["recovery"] == before[x]["recovery"]
        assert after[x]["owed"] == before[x]["owed"] - 100
        # the dashboard's (overview's) due figure is the statement's
        shown = {r["id"]: r["shown"]["owed"] for r in project.overview(db, "gpu")["partners"]}
        assert shown[x] == after[x]["owed"]

    def test_no_recent_share_means_no_days_left(self, db):
        rig = device(db, "Rig")
        project.save_project(db, CTX, None, "P", [{"name": "X", "amount_usd": "600"}],
                             [rig.id], [])
        today = accounting.business_today(db)
        db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id))
        day = today - timedelta(days=3)
        pnl(db, rig, day, elec="2")  # a loss
        distribution.distribute_day(db, day, "allocate")
        (row,) = project.partners_statement(db, "gpu", today, today)["partners"]
        assert row["recovery"]["days_left"] is None
        assert row["recovery"]["remaining"] == 602 and row["recovery"]["recovered_pct"] == 0

    def test_recovered_when_the_share_passes_the_capital(self):
        r = project._recovery(D(100), D(150), D(10), 2)  # noqa: SLF001
        assert (r["remaining"], r["days_left"], r["recovered_pct"]) == (0, 0, D("100.0"))


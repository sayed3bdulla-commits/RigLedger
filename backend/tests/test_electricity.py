"""The electricity page (panel redesign): every figure equals the same figure elsewhere.

Month cost = the dashboard's month electricity = the reports page = the electricity summary;
per-machine kWh and cost = the machines' daily_device_pnl rows; the bill = the partners page.
Business day = Asia/Bahrain (UTC+3) from 00:00, as in test_accounting.
"""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from app.api import project as project_api
from app.models.common import Role
from app.services import accounting, electricity, home, reports
from tests import test_integrations
from tests.test_accounting import device
from tests.test_home import NOW, TODAY, asic, pnl

pytestmark = pytest.mark.integration

MONTH_START = date(2026, 10, 1)


@pytest.fixture
def frozen(monkeypatch):
    for module in (accounting, reports, project_api):
        monkeypatch.setattr(module, "utcnow", lambda: NOW)


def seed(db):
    a, b = device(db, "Rig-A", cards=1), device(db, "Rig-B", cards=1)
    miner1 = asic(db, "Miner 1")
    rows = [
        pnl(db, a, TODAY, rental="6", mining="3", unconfirmed="1", fees="0.5", elec="2",
            kwh_m="18", kwh_e="2"),
        pnl(db, a, MONTH_START, mining="4", elec="1.25", kwh_e="12.5"),
        pnl(db, b, TODAY, mining="2.25", elec="0.75", kwh_m="7.5"),
        pnl(db, b, date(2026, 9, 20), mining="9", elec="3", kwh_m="30"),  # last month
        pnl(db, miner1, TODAY, mining="50", elec="9", kwh_m="90"),  # the other side
    ]
    return (a, b, miner1), rows


def view(db, kind="gpu", days=30, **override):
    summary = {**project_api.electricity_summary(db, kind), **override}
    return electricity.overview(db, kind, days, summary), summary


class TestFiguresAgree:
    def test_month_and_today_equal_dashboard_reports_and_summary(self, db, frozen):
        seed(db)
        v, summary = view(db)
        dash = home.view(db, "gpu", 30, NOW)
        rep = reports.daily_rows(db, MONTH_START, TODAY, kind="gpu")["totals"]
        month_kwh = rep["energy_kwh_measured"] + rep["energy_kwh_estimated"]
        income = (rep["rental_revenue_actual"] + rep["mining_revenue_actual"]
                  + rep["mining_revenue_unconfirmed"])
        assert v["month"]["cost_usd"] == dash["month"]["electricity"] == rep["electricity_cost"]
        assert v["month"]["cost_usd"] == summary["this_month"]["cost_usd"] == D("4")
        assert v["month"]["kwh"] == dash["month"]["kwh"] == month_kwh
        assert v["month"]["kwh"] == summary["this_month"]["kwh"] == D("40")
        assert v["month"]["income_usd"] == dash["month"]["revenue"] == income == D("16.25")
        assert v["month"]["share_pct"] == (D("4") * 100 / D("16.25")).quantize(D("0.1"))
        assert v["today"] == {"kwh": dash["today"]["kwh"], "cost_usd": dash["today"]["electricity"]}
        assert v["today"]["cost_usd"] == summary["today"]["cost_usd"] == D("2.75")

    def test_each_machine_is_its_rows(self, db, frozen):
        (a, b, miner1), _rows = seed(db)
        v, summary = view(db)
        machines = {m["id"]: m for m in v["machines"]}
        assert set(machines) == {a.id, b.id}  # the ASIC is on the other side
        assert (machines[a.id]["month_kwh"], machines[a.id]["month_cost_usd"]) == (D("32.5"),
                                                                                   D("3.25"))
        assert machines[a.id]["month_income_usd"] == D("14")
        assert machines[a.id]["share_pct"] == D("23.2")
        assert (machines[b.id]["month_kwh"], machines[b.id]["month_cost_usd"]) == (D("7.5"),
                                                                                   D("0.75"))
        assert (machines[a.id]["today_kwh"], machines[a.id]["today_cost_usd"]) == (D("20"), D("2"))
        assert sum(m["month_cost_usd"] for m in v["machines"]) == v["month"]["cost_usd"]
        assert sum(m["month_kwh"] for m in v["machines"]) == v["month"]["kwh"]
        assert sum(m["month_income_usd"] for m in v["machines"]) == v["month"]["income_usd"]
        old = {m["id"]: m for m in summary["machines"]}
        for m in v["machines"]:
            assert m["month_kwh"] == old[m["id"]]["this_month"]["kwh"]
            assert m["month_cost_usd"] == old[m["id"]]["this_month"]["cost_usd"]
            assert m["avg_kwh_per_day"] == old[m["id"]]["avg_kwh_per_day"]

    def test_the_chart_is_each_machine_day(self, db, frozen):
        (a, b, _miner), rows = seed(db)
        v, _ = view(db, days=7)
        week = [TODAY - timedelta(days=i) for i in range(6, -1, -1)]
        assert [d["day"] for d in v["daily"]] == week
        assert [s["key"] for s in v["series"]] == [f"device:{a.id}", f"device:{b.id}"]
        last = v["daily"][-1]
        assert last["kwh"] == {f"device:{a.id}": D("20"), f"device:{b.id}": D("7.5")}
        assert last["cost"] == {f"device:{a.id}": D("2"), f"device:{b.id}": D("0.75")}
        assert v["period_totals"]["cost"][f"device:{a.id}"] == D("3.25")  # Oct 1 and 5
        assert v["period_totals"]["cost"][f"device:{b.id}"] == D("0.75")  # Sep 20 is outside
        month = view(db, days=30)[0]
        assert month["period_totals"]["kwh"][f"device:{b.id}"] == D("37.5")  # Sep 20 is inside
        wide = view(db, days=90)[0]
        assert wide["period_totals"]["cost"][f"device:{b.id}"] == D("3.75")
        assert sum(sum(d["cost"].values()) for d in wide["daily"]) == sum(
            r.electricity_cost for r in rows[:4])

    def test_machines_keep_the_dashboard_order(self, db, frozen):
        first, second = asic(db, "Miner-B"), asic(db, "Miner-A")
        pnl(db, second, TODAY, mining="1", elec="0.5", kwh_m="5")
        pnl(db, first, TODAY, mining="1", elec="0.25", kwh_m="2.5")
        v, _ = view(db, kind="asic")
        dash = home.view(db, "asic", 30, NOW)
        assert [(s["key"], s["index"]) for s in v["series"]] == [
            (s["key"], s["index"]) for s in dash["series"]]
        assert [m["index"] for m in v["machines"]] == [0, 1]

    def test_local_and_projection_from_the_stored_rate(self, db, frozen):
        seed(db)
        v, _ = view(db, local_usd=D("2.5"), projected_month_usd=D("10"),
                    projected_month_kwh=D("100"))
        assert v["month"]["cost_local"] == D("1.600")
        assert v["projection"] == {"kwh": D("100"), "usd": D("10"), "local": D("4.000")}
        none, _ = view(db, local_usd=None)
        assert none["month"]["cost_local"] is None and none["local_usd"] is None

    def test_no_income_no_share(self, db, frozen):
        a = device(db, "Rig-Q", cards=1)
        pnl(db, a, TODAY, elec="1", kwh_m="10")
        v, _ = view(db)
        assert v["month"]["share_pct"] is None and v["machines"][0]["share_pct"] is None

    def test_one_day_and_all_days(self, db, frozen):
        (a, b, _miner), rows = seed(db)
        one, _ = view(db, days=1)
        assert [d["day"] for d in one["daily"]] == [TODAY] and one["window"] == 1
        assert one["period_totals"]["kwh"] == {f"device:{a.id}": D("20"),
                                               f"device:{b.id}": D("7.5")}
        assert one["period_totals"]["cost"] == one["daily"][0]["cost"]
        # From the side's first row (Rig-B's 20 September; the ASIC's rows are the other side's).
        ever, _ = view(db, days="all")
        assert ever["window"] == "all"
        start = date(2026, 9, 20)
        assert [d["day"] for d in ever["daily"]] == [
            start + timedelta(days=i) for i in range((TODAY - start).days + 1)]
        assert sum(sum(d["cost"].values()) for d in ever["daily"]) == sum(
            r.electricity_cost for r in rows[:4])
        assert ever["period_totals"]["cost"] == {f"device:{a.id}": D("3.25"),
                                                 f"device:{b.id}": D("3.75")}
        # Only the window changes: the month, today and the machines stay as they were.
        month, _ = view(db, days=30)
        for k in ("month", "today", "machines", "bill"):
            assert ever[k] == month[k] == one[k]
        asic_ever, _ = view(db, kind="asic", days="all")
        assert [d["day"] for d in asic_ever["daily"]] == [TODAY]

    def test_all_days_with_no_rows_is_today(self, db, frozen):
        device(db, "Rig-New", cards=1)
        v, _ = view(db, days="all")
        assert [d["day"] for d in v["daily"]] == [TODAY]

    def test_rejects_other_windows(self, db, frozen):
        for days in (14, 0, "ever"):
            with pytest.raises(ValueError):
                view(db, days=days)


class TestBill:
    page = test_integrations.TestPartnersPage()

    def test_bill_is_the_partners_statement_and_its_button(self, api):
        client, when = self.page.setup(api)
        r = client.get("/api/electricity/overview?kind=gpu&days=7")
        assert r.status_code == 200, r.text
        body = r.json()
        statement = self.page.statement(client)

        def mine(rows):
            return [{k: e[k] for k in ("project_id", "project", "kwh", "cost_usd", "paid_usd",
                                       "due_usd")} for e in rows]

        assert mine(body["bill"]) == mine(statement["electricity"])
        main = body["bill"][0]
        assert D(main["cost_usd"]) == 3 and D(main["due_usd"]) == 3 and D(main["paid_usd"]) == 0
        assert D(body["bill_due_usd"]) == sum(D(e["due_usd"]) for e in statement["electricity"])
        paid = client.post("/api/electricity-payments",
                           json={"project_id": main["project_id"], "paid_on": when})
        assert paid.status_code == 201
        after = client.get("/api/electricity/overview?kind=gpu&days=7").json()
        assert mine(after["bill"]) == mine(self.page.statement(client)["electricity"])
        assert D(after["bill"][0]["due_usd"]) == 0 and D(after["bill"][0]["paid_usd"]) == 3
        # The month's cost on this page is the dashboard's.
        dash = client.get("/api/dashboard/home?kind=gpu&days=30").json()
        assert D(after["month"]["cost_usd"]) == D(dash["month"]["electricity"])
        assert "E-" not in r.text

    def test_route_validation_and_login(self, api):
        assert api.client.get("/api/electricity/overview").status_code == 401
        from tests.test_auth_api import logged_in

        logged_in(api, "viewer9", Role.VIEWER)
        assert api.client.get("/api/electricity/overview?kind=gpu&days=30").status_code == 200
        assert api.client.get("/api/electricity/overview?kind=gpu&days=14").status_code == 422
        for days in ("1", "all"):
            r = api.client.get(f"/api/electricity/overview?kind=gpu&days={days}")
            assert r.status_code == 200 and str(r.json()["window"]) == days
        for days in ("ever", "-1", "7.0", ""):
            assert api.client.get(
                f"/api/electricity/overview?kind=gpu&days={days}").status_code == 422
        assert api.client.get("/api/electricity/overview?kind=cpu").status_code == 422

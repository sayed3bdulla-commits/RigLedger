"""The earnings and machines page (GET /api/earnings): every figure equals the same figure
elsewhere. The world is the overview tests' (two partners, a rig rented on Clore, a miner, a Salad
machine with two entries, an ASIC on the other side); "now" is 10 December 2026, 12:00 Bahrain."""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.api import project as project_api
from app.core.timeutil import accounting_day_bounds
from app.models import DailyDevicePnl, Device, DeviceGpu
from app.models.common import Role
from app.services import (
    accounting,
    earnings_page,
    electricity,
    electricity_bill,
    home,
    overview,
    reports,
    uptime,
)
from tests.test_accounting import CTX, device
from tests.test_auth_api import logged_in
from tests.test_home import pnl, pool_expense, readings
from tests.test_overview_page import (
    ASIC_FIRST,
    FIRST,
    NOW,
    SALAD_RATE,
    TODAY,
    YESTERDAY,
    at,
    ck,
    days_from,
    seed,
    seed_asic,
)
from tests.test_overview_page import frozen as frozen  # noqa: PLC0414 - a fixture

pytestmark = pytest.mark.integration

Q8 = D("1e-8")


def page(db, span=30, kind="gpu", devices=None):
    return earnings_page.earnings(db, kind, span, NOW,
                                  earnings_page.parse_devices(devices) if devices else None)


def total(values) -> D:
    return sum(values, D(0))


def rows_of(db, *devices):
    return db.scalars(select(DailyDevicePnl).where(
        DailyDevicePnl.device_id.in_([d.id for d in devices]))).all()


class TestChart:
    def test_net_is_the_dashboards_chart(self, db, frozen):
        seed(db)
        pool_expense(db, "gpu", YESTERDAY, "0.75")
        got, dash = page(db, 30), home.view(db, "gpu", 30, NOW)
        assert [{k: s[k] for k in ("key", "name", "index")} for s in got["series"]] == dash[
            "series"]
        assert [(d["day"], d["net"]) for d in got["daily"]] == [
            (d["day"], d["values"]) for d in dash["daily"]]
        assert got["totals"]["net"] == dash["period_totals"]
        # The shared expense is a last series of its own, on the net side only.
        assert got["series"][-1] == {"key": "pool", "name": "pool", "index": 3, "source": "none"}
        assert got["totals"]["net"]["pool"] == D("-0.75") and got["totals"]["gross"]["pool"] == 0
        assert "pool" not in [m["key"] for m in got["machines"]]

    def test_gross_is_what_the_reports_count_as_revenue(self, db, frozen):
        w = seed(db)
        got = page(db, 30)
        key = {d.id: ck(db, d) for d in (w.clore, w.miner, w.chef)}
        by_day = {d["day"]: d for d in got["daily"]}
        seen = rows_of(db, w.clore, w.miner, w.chef)
        assert len(seen) >= 33
        for p in seen:  # one card a machine: its series is its row
            day = by_day[p.day]
            k = key[p.device_id]
            assert day["gross"][k] == p.rental_revenue_actual + p.mining_revenue_actual
            # no fee or expense here: what is left after electricity is the net
            assert day["net"][k] == day["gross"][k] - p.electricity_cost
        assert by_day[TODAY]["gross"][key[w.clore.id]] == D("2.25")
        assert by_day[YESTERDAY]["gross"][key[w.miner.id]] == D("2.40")
        # Salad's actual money is income: the 6.00 of its entries, all on its two busy days.
        salad = {d["day"]: d["gross"][key[w.chef.id]] for d in got["daily"]}
        assert total(salad.values()) == 6
        assert {d for d, v in salad.items() if v} == {date(2026, 12, 8), YESTERDAY}

    def test_days_add_up_to_the_totals_and_to_the_reports(self, db, frozen):
        seed(db)
        pool_expense(db, "gpu", date(2026, 12, 5), "1.10")
        for span in (7, 30, "all"):
            got = page(db, span)
            for side in ("gross", "net"):
                for s in got["series"]:
                    assert got["totals"][side][s["key"]] == total(
                        d[side][s["key"]] for d in got["daily"]), (span, side)
            rep = reports.daily_rows(db, got["from"], got["to"], kind="gpu", bills=False)["totals"]
            assert total(got["totals"]["net"].values()) == rep["net_profit_actual"]
            assert total(got["totals"]["gross"].values()) == (
                rep["rental_revenue_actual"] + rep["mining_revenue_actual"]
                + rep["mining_revenue_unconfirmed"])

    def test_cards_of_one_machine_share_its_day(self, db, frozen):
        """Income equally, electricity by what each card drew; both add up to the machine's row."""
        dev = device(db, "Two cards", cards=2)
        readings(db, dev, 0, at(YESTERDAY, 1), 120, "300")
        readings(db, dev, 1, at(YESTERDAY, 1), 120, "100")
        row = pnl(db, dev, YESTERDAY, rental="6", mining="3.00000001", fees="0.5", elec="2",
                  other="0.5", kwh_m="20")
        keys = [home._card_ident(c) for c in db.scalars(select(DeviceGpu).where(
            DeviceGpu.device_id == dev.id).order_by(DeviceGpu.slot))]
        got = page(db, 7)
        day = next(d for d in got["daily"] if d["day"] == YESTERDAY)
        assert total(day["gross"].values()) == D("9.00000001")
        assert abs(day["gross"][keys[0]] - day["gross"][keys[1]]) <= Q8
        assert total(day["net"].values()) == row.net_profit_actual
        machines = {m["key"]: m for m in got["machines"]}
        assert [machines[k]["electricity_30"] for k in keys] == [D("1.5"), D("0.5")]
        assert [machines[k]["kwh_30"] for k in keys] == [D(15), D(5)]
        assert {machines[k]["device_id"] for k in keys} == {dev.id}


class TestRange:
    def test_each_range_ends_today_and_all_starts_at_the_sides_first_day(self, db, frozen):
        seed(db)
        seed_asic(db)
        for span in (7, 30, 90, 365):
            got = page(db, span)
            assert got["range"] == span
            assert [d["day"] for d in got["daily"]] == days_from(
                TODAY - timedelta(days=span - 1))
            assert (got["from"], got["to"]) == (got["daily"][0]["day"], TODAY)
        ever = page(db, "all")
        assert (ever["range"], ever["from"]) == ("all", FIRST)  # not the ASIC's earlier day
        assert [d["day"] for d in ever["daily"]] == days_from(FIRST)
        assert page(db, "all", "asic")["from"] == ASIC_FIRST

    def test_only_the_chart_follows_the_range(self, db, frozen):
        seed(db)
        week, year, ever = page(db, 7), page(db, 365), page(db, "all")
        for k in ("kpis", "projections", "consistency", "machines", "electricity", "series"):
            assert week[k] == year[k] == ever[k], k

    def test_all_with_no_rows_is_today(self, db, frozen):
        got = page(db, "all")
        assert [d["day"] for d in got["daily"]] == [TODAY]
        assert got["kpis"]["lifetime"] == 0 and got["kpis"]["net_per_day"] is None
        assert got["consistency"]["best"] is None and got["consistency"]["average"] is None
        assert got["projections"]["recent"]["days"] == 0

    def test_other_ranges_are_refused(self, db):
        for bad in (14, 1, 0, "ever"):
            with pytest.raises(ValueError, match="range must be"):
                page(db, bad)
        for bad in ("14", "", "-7", "7.0", "ALL", "٧"):
            with pytest.raises(ValueError, match="range must be"):
                earnings_page.parse_range(bad)
        assert [earnings_page.parse_range(x) for x in ("7", "365", "all")] == [7, 365, "all"]


class TestKpisAndProjections:
    def test_income_windows_and_the_whole_time(self, db, frozen):
        w = seed(db)
        pnl(db, w.clore, date(2026, 9, 1), rental="100", elec="1", kwh_m="10")  # before 30 days
        got, over = page(db, 7), overview.overview(db, "gpu", None, NOW)
        kpis = got["kpis"]
        assert kpis["per_hour"] == over["kpis"]["per_hour"]
        assert kpis["d1"] == over["kpis"]["last_24h"] and kpis["d7"] == over["kpis"]["last_7d"]
        assert kpis["d7"] == total(got["totals"]["gross"].values())
        month = page(db, 30)
        assert kpis["d30"] == total(month["totals"]["gross"].values())
        ever = home.all_time(db, "gpu", NOW)["totals"]
        assert kpis["lifetime"] == ever["rental"] + ever["mining"] == kpis["d30"] + 100
        assert kpis["net_per_day"] == ever["net_per_day"]

    def test_projection_at_the_current_pace(self, db, frozen):
        seed(db)
        now, over = page(db)["projections"]["current"], overview.overview(db, "gpu", None, NOW)
        assert now["d1"] == {"gross": over["projections"]["day"],
                             "net": over["projections"]["net_day"]}
        for k, times in (("d7", 7), ("d30", 30), ("year", 365)):
            assert now[k] == {x: now["d1"][x] * times for x in ("gross", "net")}
        assert now["d1"]["gross"] > SALAD_RATE * 24  # the Salad machine and the others

    def test_projection_at_the_last_days_average(self, db, frozen):
        """Today isn't over, so it is left out: the seven days before it."""
        seed(db)
        got = page(db, 30)
        recent = got["projections"]["recent"]
        days = [d for d in got["daily"] if TODAY - timedelta(days=7) <= d["day"] < TODAY]
        assert recent["days"] == len(days) == 7
        for side in ("gross", "net"):
            average = (total(v for d in days for v in d[side].values()) / 7).quantize(Q8)
            assert recent["d1"][side] == average
            assert recent["year"][side] == average * 365

    def test_the_average_counts_only_days_with_results(self, db, frozen):
        dev = device(db, "New", cards=1)
        for day, mining in ((YESTERDAY, "3"), (TODAY - timedelta(days=3), "5"), (TODAY, "99")):
            pnl(db, dev, day, mining=mining, elec="1", kwh_m="10")
        recent = page(db, 7)["projections"]["recent"]
        assert recent["days"] == 2
        assert recent["d1"] == {"gross": D(4), "net": D(3)}

    def test_a_running_machine_with_no_rate_and_no_past_is_left_out_not_a_loss(self, db, frozen):
        # The coordinator, 2026-12-18: its electricity never goes in without its income.
        dev = device(db, "New", cards=1)
        readings(db, dev, 0, NOW - timedelta(minutes=5), 5, "100")
        pnl(db, dev, TODAY, elec="1", kwh_m="10")  # 0.10 a kWh
        got = page(db, 7)
        assert got["kpis"]["per_hour"] is None
        current = got["projections"]["current"]
        assert current["d1"] == {"gross": 0, "net": 0}
        assert current["unpriced"] == [got["machines"][0]["key"]]

    def test_a_running_machine_with_no_rate_is_paced_on_its_recent_days(self, db, frozen):
        """The demo, 2026-12-18: an RTX 4090 mining ~2.94 a day with no live rate projected
        -0.98 a day (no income, a whole day of electricity)."""
        dev, other = device(db, "4090", cards=1), device(db, "3080", cards=1)
        for d in (dev, other):
            readings(db, d, 0, NOW - timedelta(minutes=5), 5, "100")  # 2.40 kWh a day
        for back, gross in ((1, "3"), (2, "2.82"), (4, "3")):  # 3 completed days with rows
            pnl(db, dev, TODAY - timedelta(days=back), mining=gross, elec="1", kwh_m="10")
        pnl(db, dev, TODAY - timedelta(days=12), mining="70")  # outside the window
        pnl(db, dev, TODAY, elec="1", kwh_m="10")  # 0.10 a kWh today
        key = next(m["key"] for m in page(db, 7)["machines"] if m["device_id"] == dev.id)
        for got in (page(db, 7, devices=key), page(db, 7)):
            assert got["kpis"]["per_hour"] == (D("2.94") / 24).quantize(D("1e-8"))
            assert got["kpis"]["estimate"] is True
            row = next(m for m in got["machines"] if m["key"] == key)
            assert (row["per_hour"] is not None, row["estimate"]) == (True, True)
            current = got["projections"]["current"]
            # Its income less its own day of electricity (100 W x 24 h x 0.10); the 3080, with
            # no rate and no past, is in neither.
            assert current["d1"] == {"gross": D("2.94"), "net": D("2.94") - D("0.24")}
            assert current["d30"]["net"] == (D("2.94") - D("0.24")) * 30
        assert page(db, 7)["projections"]["current"]["unpriced"] == [
            m["key"] for m in page(db, 7)["machines"] if m["device_id"] == other.id]


class TestConsistency:
    def test_thirty_days_with_gaps(self, db, frozen):
        dev, other = device(db, "One", cards=1), device(db, "Two", cards=1)
        pnl(db, dev, YESTERDAY, mining="5", elec="1")
        pnl(db, other, YESTERDAY, mining="2", elec="1")
        pnl(db, dev, TODAY - timedelta(days=4), mining="1", elec="3")  # a loss
        pnl(db, dev, TODAY - timedelta(days=6), mining="1", elec="1")  # nothing left
        pnl(db, dev, TODAY - timedelta(days=30), mining="70")  # the day before the window
        pool_expense(db, "gpu", YESTERDAY, "0.50")
        pool_expense(db, "gpu", TODAY - timedelta(days=9), "4")  # no machine row that day
        got = page(db, 7)["consistency"]
        days = {d["day"]: d["net"] for d in got["days"]}
        assert list(days) == days_from(TODAY - timedelta(days=29))
        assert {d: v for d, v in days.items() if v is not None} == {
            YESTERDAY: D("4.5"), TODAY - timedelta(days=4): -2, TODAY - timedelta(days=6): 0}
        assert got["best"] == {"day": YESTERDAY, "net": D("4.5")}
        assert got["average"] == (D("2.5") / 3).quantize(Q8)
        assert (got["earning_days"], got["recorded_days"]) == (1, 3)

    def test_the_grid_is_the_reports_net_of_each_day(self, db, frozen):
        seed(db)
        got = page(db, 90)["consistency"]
        assert got["recorded_days"] == 21 == got["earning_days"]
        for d in got["days"]:
            rep = reports.daily_rows(db, d["day"], d["day"], kind="gpu", bills=False)
            assert d["net"] == (rep["totals"]["net_profit_actual"] if d["day"] >= FIRST else None)


class TestMachines:
    def test_each_machines_figures(self, db, frozen):
        w = seed(db)
        pnl(db, w.clore, date(2026, 9, 1), rental="100", elec="1", kwh_m="10")  # outside
        got = page(db, 90)
        machines = {m["device_id"]: m for m in got["machines"]}
        assert [m["key"] for m in got["machines"]] == [s["key"] for s in got["series"]]
        assert {d: (m["source"], m["coin"], m["state"]) for d, m in machines.items()} == {
            w.clore.id: ("clore", None, "rented"), w.miner.id: ("mining", "PRL", "mining"),
            w.chef.id: ("salad", None, "salad")}
        assert machines[w.chef.id]["per_hour"] == SALAD_RATE
        assert machines[w.clore.id]["per_hour"] == D("4.50") / 24
        start = accounting_day_bounds(TODAY - timedelta(days=29), "Asia/Bahrain", 0)[0]
        for dev in (w.clore, w.miner, w.chef):
            m = machines[dev.id]
            own = {p.day: p for p in rows_of(db, dev)}

            def income(first, own=own):
                return total(p.rental_revenue_actual + p.mining_revenue_actual
                             for d, p in own.items() if d >= first)

            assert m["d7"] == income(TODAY - timedelta(days=6))
            assert m["d30"] == income(TODAY - timedelta(days=29))
            window = [p for d, p in own.items() if d >= TODAY - timedelta(days=29)]
            assert m["kwh_30"] == total(p.energy_kwh_measured + p.energy_kwh_estimated
                                        for p in window) > 0
            assert m["electricity_30"] == total(p.electricity_cost for p in window) > 0
            assert m["net_30"] == m["d30"] - m["electricity_30"]
            up = uptime.device_uptime(db, db.get(Device, dev.id), start, NOW, NOW)["percent"]
            assert m["uptime_pct"] == D(str(up))
        for k in ("d7", "d30"):
            assert total(m[k] for m in got["machines"]) == got["kpis"][k]
        assert abs(total(m["d1"] for m in got["machines"]) - got["kpis"]["d1"]) <= 3 * Q8

    def test_an_asics_energy_is_the_electricity_pages(self, db, frozen):
        miner1 = seed_asic(db)
        got = page(db, 30, "asic")
        use = electricity.overview(db, "asic", 30, {})["period_totals"]
        (m,) = got["machines"]
        key = f"device:{miner1.id}"
        assert (m["key"], m["device_id"], m["name"]) == (key, miner1.id, "Miner 1")
        assert (m["kwh_30"], m["electricity_30"]) == (use["kwh"][key], use["cost"][key]) == (80, 4)
        assert (m["d1"], m["d30"], m["net_30"]) == (3, 3, -1)  # the November row is older
        assert (m["state"], m["uptime_pct"]) == ("stopped", None)  # it has never reported
        assert page(db, "all", "asic")["kpis"]["lifetime"] == 8

    def test_a_card_taken_out_keeps_its_past_only(self, db, frozen):
        dev = device(db, "Swapped", cards=1)
        old = db.scalars(select(DeviceGpu).where(DeviceGpu.device_id == dev.id)).one()
        gone = TODAY - timedelta(days=10)
        old.removed_on = gone
        new = DeviceGpu(device_id=dev.id, slot=1, installed_on=gone)
        db.add(new)
        db.flush()
        pnl(db, dev, gone - timedelta(days=1), mining="7")
        pnl(db, dev, YESTERDAY, mining="2")
        readings(db, dev, 1, NOW - timedelta(minutes=5), 5, "100")
        got = page(db, 7)
        machines = {m["key"]: m for m in got["machines"]}
        was, now = machines[home._card_ident(old)], machines[home._card_ident(new)]
        assert (was["state"], was["source"], was["uptime_pct"]) == ("stopped", "none", None)
        assert (was["d7"], was["d30"], now["d30"]) == (0, 7, 2)
        assert now["state"] != "stopped" and now["uptime_pct"] is not None

    def test_a_machine_just_added_is_listed(self, db, frozen):
        """No card, reading or row yet: the dashboard's power list has it, so the table does."""
        dev = device(db, "Just added")
        got = page(db, 7)
        (m,) = got["machines"]
        assert (m["key"], m["state"], m["d30"]) == (f"device:{dev.id}", "stopped", 0)
        assert got["series"][0]["key"] == m["key"]
        assert list(got["daily"][0]["gross"]) == [m["key"]]


class TestElectricity:
    def test_the_card_is_the_electricity_pages(self, db, frozen, monkeypatch):
        seed(db)
        monkeypatch.setattr(project_api, "utcnow", lambda: NOW)
        theirs = electricity.overview(db, "gpu", 30, project_api.electricity_summary(db, "gpu"))
        assert page(db)["electricity"] == {
            "month_kwh": theirs["month"]["kwh"], "month_cost": theirs["month"]["cost_usd"],
            "bill_due": theirs["bill_due_usd"], "tariff_usd_per_kwh": D("0.10"),
            "side_wide": True}
        assert theirs["bill_due_usd"] > 0

    def test_a_real_bill_is_in_what_is_due(self, db, frozen):
        w = seed(db)
        before = page(db)["electricity"]["bill_due"]
        first, last = date(2026, 11, 20), date(2026, 11, 30)
        panel = electricity_bill.panel_usd(db, w.main.id, first, last)
        electricity_bill.enter(db, CTX, w.main, first, last, D("50"), "USD",
                               [w.amal.id, w.badr.id])
        gap = 50 - panel
        assert gap > 0
        assert page(db)["electricity"]["bill_due"] == before + gap


class TestRoute:
    def test_shape(self, api, frozen):
        logged_in(api, "viewer1", Role.VIEWER)
        with api.session() as s:
            seed(s)
            s.commit()
        r = api.client.get("/api/earnings?kind=gpu&range=7")
        assert r.status_code == 200, r.text
        body = r.json()
        assert "E-" not in r.text
        assert set(body) == {"kind", "as_of", "range", "from", "to", "devices", "kpis", "series",
                             "daily", "totals", "projections", "consistency", "machines",
                             "electricity"}
        assert body["devices"] is None
        assert body["range"] == 7 and body["to"] == TODAY.isoformat()
        assert set(body["kpis"]) == {"per_hour", "estimate", "d1", "d7", "d30", "lifetime",
                                     "net_per_day"}
        assert set(body["series"][0]) == {"key", "name", "index", "source"}
        keys = {s["key"] for s in body["series"]}
        assert set(body["daily"][0]) == {"day", "gross", "net"}
        assert set(body["daily"][0]["gross"]) == set(body["totals"]["net"]) == keys
        pairs = {"d1", "d7", "d30", "year"}
        assert set(body["projections"]["current"]) == pairs | {"unpriced"}
        assert set(body["projections"]["recent"]) == pairs | {"days"}
        assert set(body["projections"]["current"]["d1"]) == {"gross", "net"}
        assert set(body["consistency"]) == {"days", "best", "average", "earning_days",
                                            "recorded_days"}
        assert body["consistency"]["days"][0] == {"day": "2026-11-11", "net": None,
                                                  "gross": None, "state": "empty"}
        assert body["consistency"]["days"][-1]["state"] == "today"
        assert set(body["machines"][0]) == {
            "key", "device_id", "name", "source", "coin", "state", "per_hour", "estimate", "d1",
            "d7", "d30", "kwh_30", "electricity_30", "net_30", "uptime_pct"}
        assert set(body["electricity"]) == {"month_kwh", "month_cost", "bill_due",
                                            "tariff_usd_per_kwh", "side_wide"}
        for value in (body["kpis"]["d7"], body["machines"][0]["uptime_pct"],
                      body["machines"][0]["kwh_30"], body["totals"]["net"][min(keys)]):
            assert isinstance(value, str)
        assert api.client.get("/api/earnings?kind=gpu&range=all").json()["range"] == "all"

    def test_validation_and_login(self, api):
        assert api.client.get("/api/earnings?range=30").status_code == 401
        logged_in(api, "viewer2", Role.VIEWER)
        for span in ("7", "30", "90", "365", "all"):
            r = api.client.get(f"/api/earnings?kind=asic&range={span}")
            assert r.status_code == 200 and str(r.json()["range"]) == span
        for span in ("14", "1", "ever", "-7", "7.0", ""):
            assert api.client.get(f"/api/earnings?kind=gpu&range={span}").status_code == 422, span
        assert api.client.get("/api/earnings?kind=cpu&range=7").status_code == 422


def test_a_year_costs_no_query_per_day(db, frozen):
    """The range changes how many rows are read, not how many statements."""
    from sqlalchemy import event

    seed(db)
    count = [0]

    def bump(*_args):
        count[0] += 1

    conn = db.connection()
    spent = {}
    page(db, 7)  # fills what is cached per process
    event.listen(conn, "before_cursor_execute", bump)
    try:
        for span in (7, 365):
            count[0] = 0
            page(db, span)
            spent[span] = count[0]
    finally:
        event.remove(conn, "before_cursor_execute", bump)
    assert spent[365] == spent[7]
    assert accounting.business_today(db) == TODAY


class TestChoiceOfMachines:
    """One selector changes everything (R4-H): every figure is the chosen machines' own, and the
    machines one at a time add up to all of them (the shared pool is only in "all")."""

    def pages(self, db, span):
        full = page(db, span)
        keys = [m["key"] for m in full["machines"]]
        return full, keys, {k: earnings_page.earnings(db, "gpu", span, NOW, [k]) for k in keys}

    def test_one_machine_at_a_time_adds_up_to_all(self, db, frozen):
        seed(db)
        pool_expense(db, "gpu", YESTERDAY, "0.75")
        for span in (7, 30, "all"):
            full, keys, parts = self.pages(db, span)
            assert len(keys) == 3 and full["devices"] is None
            for k, got in parts.items():
                assert got["devices"] == [k]
                assert [s["key"] for s in got["series"]] == [k]  # no pool
                assert [m["key"] for m in got["machines"]] == [k]
                assert set(got["totals"]["net"]) == {k}
                assert got["machines"][0] == next(m for m in full["machines"] if m["key"] == k)
            for field in ("d7", "d30", "lifetime"):
                assert total(p["kpis"][field] for p in parts.values()) == full["kpis"][field]
            assert abs(total(p["kpis"]["d1"] for p in parts.values())
                       - full["kpis"]["d1"]) <= 3 * Q8
            assert abs(total(p["kpis"]["per_hour"] or 0 for p in parts.values())
                       - full["kpis"]["per_hour"]) <= 3 * Q8
            for side in ("gross", "net"):
                for k in keys:
                    assert parts[k]["totals"][side][k] == full["totals"][side][k]
            pool = full["totals"]["net"]["pool"]
            assert pool == D("-0.75")
            assert total(p["totals"]["net"][k] for k, p in parts.items()) + pool == total(
                full["totals"]["net"].values())
            for x in ("month_kwh", "month_cost"):
                assert total(p["electricity"][x] for p in parts.values()) == full[
                    "electricity"][x] > 0
            for p in parts.values():
                assert p["electricity"]["bill_due"] == full["electricity"]["bill_due"]
                assert p["electricity"]["side_wide"] is True
            # Pace a day before electricity adds up; after it, each pays its own draw.
            assert total(p["projections"]["current"]["d1"]["gross"] for p in parts.values()) == (
                full["projections"]["current"]["d1"]["gross"])
            assert abs(total(p["projections"]["current"]["d1"]["net"] for p in parts.values())
                       - full["projections"]["current"]["d1"]["net"]) <= D("0.03")
            # The 30-day grid: income adds up each day; the net too once the pool is in.
            for i, day in enumerate(full["consistency"]["days"]):
                cells = [p["consistency"]["days"][i] for p in parts.values()]
                assert {c["day"] for c in cells} == {day["day"]}
                if day["gross"] is None:
                    assert all(c["gross"] is None for c in cells)
                    continue
                assert total(c["gross"] or 0 for c in cells) == day["gross"]
                pool_day = D("-0.75") if day["day"] == YESTERDAY else 0
                assert total(c["net"] or 0 for c in cells) + pool_day == day["net"]

    def test_net_a_day_and_the_recent_average_of_a_choice(self, db, frozen):
        w = seed(db)
        key = ck(db, w.miner)
        got = earnings_page.earnings(db, "gpu", 30, NOW, [key])
        ever = home.all_time(db, "gpu", NOW)
        (item,) = [i for i in ever["items"] if i["key"] == key]
        assert got["kpis"]["net_per_day"] == item["net_per_day"]  # its own days only
        assert got["kpis"]["lifetime"] == item["rental"] + item["mining"] == 9 * D("2.40")
        recent = got["projections"]["recent"]
        days = [d for d in got["daily"] if TODAY - timedelta(days=7) <= d["day"] < TODAY]
        assert recent["days"] == 7
        assert recent["d1"]["gross"] == D("2.40")
        assert recent["d1"]["net"] == (total(d["net"][key] for d in days) / 7).quantize(Q8)

    def test_two_machines_and_all_of_them(self, db, frozen):
        w = seed(db)
        pool_expense(db, "gpu", YESTERDAY, "0.75")
        full = page(db, 30)
        keys = [m["key"] for m in full["machines"]]
        two = earnings_page.earnings(db, "gpu", 30, NOW, keys[:2])
        assert two["devices"] == keys[:2] and len(two["machines"]) == 2
        assert two["kpis"]["d30"] == total(m["d30"] for m in full["machines"][:2])
        # Every machine chosen (the pool too, or not) is "all": the page as it was.
        for every in (keys, [*reversed(keys), "pool"]):
            assert earnings_page.earnings(db, "gpu", 30, NOW, every) == full
        assert ck(db, w.chef) in keys

    def test_unknown_machine(self, db, frozen):
        seed(db)
        with pytest.raises(earnings_page.UnknownDevice):
            earnings_page.earnings(db, "gpu", 30, NOW, ["card:nope"])
        assert earnings_page.parse_devices(" a, b ,a,,") == ["a", "b"]
        assert earnings_page.parse_devices("") is None
        assert earnings_page.parse_devices(None) is None

    def test_route(self, api, frozen):
        logged_in(api, "viewer3", Role.VIEWER)
        with api.session() as s:
            w = seed(s)
            key = ck(s, w.miner)
            s.commit()
        r = api.client.get(f"/api/earnings?kind=gpu&range=7&devices={key}")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["devices"] == [key] and [m["key"] for m in body["machines"]] == [key]
        bad = api.client.get("/api/earnings?kind=gpu&range=7&devices=card:nope")
        assert (bad.status_code, bad.json()["detail"]) == (422, "unknown_device")
        assert api.client.get("/api/earnings?kind=gpu&range=7&devices=").json()["devices"] is None


class TestConsistencyCells:
    def test_each_cell_has_its_income_net_and_state(self, db, frozen):
        dev = device(db, "One", cards=1)
        pnl(db, dev, YESTERDAY, mining="5", elec="1")
        pnl(db, dev, TODAY - timedelta(days=2), mining="1", elec="3")
        pnl(db, dev, TODAY, mining="1", elec="2")
        cells = {c["day"]: c for c in page(db, 7)["consistency"]["days"]}
        assert len(cells) == 30 and list(cells) == sorted(cells)
        assert cells[YESTERDAY] == {"day": YESTERDAY, "net": D(4), "gross": D(5),
                                    "state": "profit"}
        assert cells[TODAY - timedelta(days=2)]["state"] == "loss"
        assert cells[TODAY - timedelta(days=3)] == {"day": TODAY - timedelta(days=3),
                                                    "net": None, "gross": None, "state": "empty"}
        assert cells[TODAY] == {"day": TODAY, "net": D(-1), "gross": D(1), "state": "today"}

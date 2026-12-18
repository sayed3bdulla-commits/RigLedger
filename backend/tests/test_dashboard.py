"""Mining vs rental comparison (GPU.md §7) and dashboard data (§9)."""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from app.core.timeutil import utcnow
from app.models.common import OperatingState, PricePeriodDb, RevenueSource, RevenueStream, Role
from app.services import comparison, dashboard, distribution, reports
from tests.test_accounting import (
    CTX,
    DAY,
    NOW,
    device,
    device_asset,
    local,
    partners,
    rate,
    rental,
    revenue,
    snapshots,
    tariff,
)
from tests.test_auth_api import logged_in

pytestmark = pytest.mark.integration
END = date(2026, 10, 31)


def rig_with_history(db):
    """Oct 1: 10 h rented earning $36.50 and 10 h mining earning $32.50."""
    dev = device(db)
    rate(
        db,
        dev,
        power_w_rental=1000,
        power_w_mining=1000,
        power_w_idle=100,
        mining_recognition="platform_reported",
    )
    tariff(db, "0.10")
    rental(db, dev, local(0), local(10))
    snapshots(db, dev, OperatingState.RUNNING, local(10), 10)
    revenue(db, dev, stream=RevenueStream.RENTAL, source=RevenueSource.CSV_IMPORT, gross="36.50")
    revenue(db, dev, gross="32.50")
    distribution.recompute_range(db, CTX, DAY, DAY, NOW)
    return dev


class TestComparison:
    def test_gpu_md_example_rental_higher_per_comparable_hour(self, db):
        res = comparison.compare_device(db, rig_with_history(db), DAY, END)
        # 3.65/h and 3.25/h before power; 1 kW x $0.10 = $0.10/h in both modes
        assert res["rental"]["net_per_hour"] == D("3.55")
        assert res["mining"]["net_per_hour"] == D("3.15")
        assert res["rental_minus_mining_per_hour"] == D("0.40")
        assert res["higher"] == "rental" and res["reliability"] == "actual"
        assert res["occupancy_percent"] == 50  # 10 h of 20 observed, never assumed 24 h

    def test_day_priced_rental_is_converted_to_per_hour(self, db):
        dev = device(db)
        rate(
            db,
            dev,
            rental_price=D("87.6"),
            rental_price_currency="USD",
            rental_price_period=PricePeriodDb.DAY,
            rental_fee_percent=D(5),
        )
        res = comparison.compare_device(db, dev, DAY, END)
        assert res["rental"]["source"] == "configured"
        assert res["rental"]["net_per_hour"] == D("3.65") * D("0.95")  # not 87.60/hour
        assert res["comparable"] is False and res["higher"] is None
        assert res["reliability"] == "none"

    def test_scenarios_respect_occupancy_and_fixed_costs(self, db):
        dev = rig_with_history(db)
        res = comparison.compare_device(
            db,
            dev,
            DAY,
            END,
            {
                "medium": {
                    "occupancy_percent": "50",
                    "uptime_percent": "100",
                    "fixed_costs_usd_per_day": "1",
                }
            },
        )
        s = res["scenarios"]["medium"]
        assert s["rented_hours_per_day"] == 12
        # rental only earns for 12 h and pays idle power (100 W = $0.01/h) for the other 12 h
        assert (
            s["strategies"]["rental_only"]["per_day"] == D(12) * D("3.55") - D(12) * D("0.01") - 1
        )
        assert s["strategies"]["mining_only"]["per_day"] == D(24) * D("3.15") - 1
        assert s["strategies"]["rental_then_mining"]["per_day"] == (
            D(12) * D("3.55") + D(12) * D("3.15") - 1
        )
        assert s["best"] == "rental_then_mining"
        assert s["strategies"]["mining_only"]["per_month"] == (D(24) * D("3.15") - 1) * 30

    def test_three_scenarios_are_ordered(self, db):
        res = comparison.compare_device(db, rig_with_history(db), DAY, END)
        days = [
            res["scenarios"][k]["strategies"]["rental_then_mining"]["per_day"]
            for k in ("conservative", "medium", "optimistic")
        ]
        assert days[0] < days[1] < days[2]

    def test_invalid_assumption_rejected(self, db):
        dev = rig_with_history(db)
        with pytest.raises(comparison.ComparisonError):
            comparison.compare_device(db, dev, DAY, END, {"medium": {"occupancy_percent": "120"}})


class TestDashboard:
    def test_summary_totals_and_no_invented_sync(self, db, monkeypatch):
        p1, p2 = partners(db, 2)
        dev = device(db, cards=1, card_price="500")
        device_asset(db, dev, {p1: "50", p2: "50"})
        revenue(db, dev, gross="10")
        distribution.recompute_range(db, CTX, DAY, DAY, NOW)
        monkeypatch.setattr(reports, "business_today", lambda _db: DAY)
        s = dashboard.summary(db)
        assert s["today"]["revenue"] == 10 and s["month"]["net_profit"] == 10
        assert s["device_cost_usd"] == 500
        assert s["last_successful_sync"] is None
        assert s["devices"]["unknown"] == 1  # no snapshot: never assumed running
        assert [b["balance_usd"] for b in s["partners"]] == [5, 5]

    def test_device_states_use_fresh_snapshots_only(self, db):
        fresh, stale, down = device(db, "Fresh"), device(db, "Stale"), device(db, "Down")
        snapshots(db, fresh, OperatingState.RENTED, utcnow() - timedelta(minutes=30), 1)
        snapshots(db, stale, OperatingState.RENTED, utcnow() - timedelta(days=2), 1)
        snapshots(
            db, down, OperatingState.RUNNING, utcnow() - timedelta(minutes=30), 1, online=False
        )
        assert dashboard.device_states(db) == {
            "available": 0,
            "rented": 1,
            "mining": 0,
            "problem": 1,
            "unknown": 1,
        }

    def test_charts_have_every_day_and_flag_no_data(self, db):
        assert dashboard.charts(db, None, DAY, date(2026, 10, 3))["has_data"] is False
        rig = rig_with_history(db)
        c = dashboard.charts(db, None, DAY, date(2026, 10, 3))
        assert c["has_data"] is True and len(c["days"]) == 3
        d0 = c["days"][0]
        assert (d0["rental"], d0["mining"]) == (D("36.50"), D("32.50"))
        assert c["devices"][0]["id"] == rig.id and c["days"][1]["computed"] is False


class TestApi:
    def test_endpoints_and_permissions(self, api):
        logged_in(api, "viewer1", Role.VIEWER)
        s = api.client.get("/api/dashboard/summary")
        assert s.status_code == 200 and "E-" not in s.text
        assert s.json()["last_successful_sync"] is None
        c = api.client.get("/api/dashboard/charts?preset=last_7_days").json()
        assert len(c["days"]) == 7 and c["has_data"] is False
        assert api.client.get("/api/dashboard/charts?preset=nope").status_code == 422

    def test_comparison_endpoint(self, api):
        csrf = logged_in(api)
        h = {"X-CSRF-Token": csrf}
        dev = api.client.post(
            "/api/devices", json={"name": "R", "device_type": "gpu_rig"}, headers=h
        ).json()
        api.client.post(
            f"/api/devices/{dev['id']}/rates",
            headers=h,
            json={
                "effective_from": "2026-01-01",
                "rental_price": "24",
                "rental_price_currency": "USD",
                "rental_price_period": "day",
                "mining_estimate_usd_per_hour": "0.5",
            },
        )
        r = api.client.post(
            f"/api/comparison/{dev['id']}",
            headers=h,
            json={
                "start": "2026-10-01",
                "end": "2026-10-31",
                "scenarios": {"medium": {"occupancy_percent": "25"}},
            },
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert D(body["rental"]["net_per_hour"]) == 1 and body["reliability"] == "configured"
        assert D(body["scenarios"]["medium"]["assumptions"]["occupancy_percent"]) == 25
        bad = api.client.post(
            f"/api/comparison/{dev['id']}",
            headers=h,
            json={
                "start": "2026-10-01",
                "end": "2026-10-31",
                "scenarios": {"medium": {"nope": "1"}},
            },
        )
        assert bad.status_code == 422
        assert api.client.post("/api/comparison/999999", headers=h, json={}).status_code == 404

"""Salad's public demand monitor: parsing a real reply (tests/salad_demand.json, read 2026-12-17),
matching our card models to Salad's GPU names, the hourly sampler, and the demand views."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.core.config import Settings
from app.integrations import salad as salad_api
from app.integrations.base import IntegrationError
from app.models import Device, DeviceGpu, GpuModel, SaladDemandSample
from app.models.common import DeviceType
from app.services import salad, sync

REPLY = json.loads((Path(__file__).parent / "salad_demand.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
HOST = "app-api.salad.com"


def rows():
    return salad_api.parse(REPLY)


# ---------------------------------------------------------------- parsing


def test_parses_every_gpu_of_the_real_reply_with_exact_figures():
    got = {r.name: r for r in rows()}
    assert len(got) == 44
    r3090 = got["NVIDIA GeForce RTX 3090"]
    assert (r3090.display_name, r3090.tier, r3090.tier_name, r3090.utilization_pct) == (
        "NVIDIA RTX 3090", "high", "High", D(97))
    assert (r3090.avg, r3090.top25, r3090.min, r3090.max, r3090.ram_gb) == (
        D("0.10445574537194141"), D("0.1273169385342996"), D("0.072"), D("0.16"), 32)
    assert got["NVIDIA GeForce RTX 3060"].display_name == "NVIDIA RTX 3060"  # sent with a space
    assert got["NVIDIA GeForce RTX 4080"].variant_names == ()  # sent as [""]
    assert got["NVIDIA GeForce RTX 4070"].variant_names == ("NVIDIA GeForce RTX 4070 SUPER",)
    assert got["NVIDIA GeForce RTX 5070 Ti Laptop GPU"].utilization_pct == D(184)  # not clamped
    assert got["NVIDIA GeForce RTX A5000"].avg == 0


def test_odd_rows_are_skipped_and_a_non_list_refused():
    got = salad_api.parse([{"name": ""}, "x", {"name": "NVIDIA GeForce RTX 3090",
                                               "utilizationPct": "n/a", "earningRates": None},
                           {"name": "NVIDIA GeForce RTX 3090"}])
    assert [(r.name, r.utilization_pct, r.avg) for r in got] == [
        ("NVIDIA GeForce RTX 3090", None, None)]
    with pytest.raises(IntegrationError):
        salad_api.parse({"error": "x"})


@pytest.mark.parametrize(("utilization", "shown"), [
    (D(184), D(100)), (D(97), D(97)), (D(-3), D(0)), (None, None)])
def test_demand_pct_is_kept_within_0_and_100(utilization, shown):
    assert salad.demand_pct(utilization) == shown


# ---------------------------------------------------------------- matching


@pytest.mark.parametrize(("ours", "theirs"), [
    ("RTX 3090", "NVIDIA GeForce RTX 3090"),
    ("RTX 3090 Ti", "NVIDIA GeForce RTX 3090 Ti"),
    ("RTX 4090", "NVIDIA GeForce RTX 4090"),
    ("RTX 5090", "NVIDIA GeForce RTX 5090"),
    ("RTX 3060", "NVIDIA GeForce RTX 3060"),
    ("RTX 3060 Ti", "NVIDIA GeForce RTX 3060 Ti"),
    ("RTX 3080", "NVIDIA GeForce RTX 3080"),
    ("RTX 3060 12GB", "NVIDIA GeForce RTX 3060"),
    ("NVIDIA GeForce RTX 4070 SUPER", "NVIDIA GeForce RTX 4070"),  # listed as its variant
    ("RTX 4070 Ti SUPER", "NVIDIA GeForce RTX 4070 Ti SUPER"),
    ("RTX 4070 Ti", "NVIDIA GeForce RTX 4070 Ti"),
    ("RTX 4080 SUPER", "NVIDIA GeForce RTX 4080 SUPER"),
    ("RTX 2080 SUPER", "NVIDIA GeForce RTX 2080"),
    ("RTX A5000", "NVIDIA GeForce RTX A5000"),
    ("RX 7900 XTX", "AMD Radeon RX 7900 XTX"),
    ("rtx3090", "NVIDIA GeForce RTX 3090"),
    ("NVIDIA GeForce RTX 5090 Laptop GPU", "NVIDIA GeForce RTX 5090 Laptop GPU"),
])
def test_our_card_models_find_their_salad_class(ours, theirs):
    found = salad_api.match(ours, rows())
    assert found is not None and found.name == theirs


@pytest.mark.parametrize("ours", ["RTX 3090 Super", "GTX 1080", "Antminer X1", "", None,
                                  "RTX 5000"])
def test_no_class_for_a_model_salad_does_not_list(ours):
    assert salad_api.match(ours, rows()) is None


# ---------------------------------------------------------------- the sampler


class Fake:
    """Salad's demand list, or what a test wants instead; records each request."""

    def __init__(self, response=None):
        self.response = response
        self.calls: list[httpx.Request] = []

    def __call__(self, request):
        self.calls.append(request)
        if request.url.host != HOST:
            return httpx.Response(404, json={"detail": "not found"})
        if self.response is not None:
            return self.response(request) if callable(self.response) else self.response
        return httpx.Response(200, json=REPLY)

    def salad_calls(self):
        return [c for c in self.calls if c.url.host == HOST]


def collect(db, fake, at=NOW, force=False):
    return salad.collect_demand(db, at, httpx.MockTransport(fake), lambda _s: None, force)


def stored(db):
    return db.scalar(select(func.count()).select_from(SaladDemandSample))


@pytest.mark.integration
class TestSampler:
    def test_keeps_every_row_once_an_hour(self, db):
        fake = Fake()
        assert collect(db, fake) == {"gpus": 44, "pruned": 0}
        assert stored(db) == 44
        assert collect(db, fake, NOW + timedelta(minutes=30)) == {
            "skipped": "read less than an hour ago"}
        assert collect(db, fake, NOW + timedelta(minutes=54))["skipped"]
        assert collect(db, fake, NOW + timedelta(minutes=60))["gpus"] == 44
        assert stored(db) == 88
        assert len(fake.salad_calls()) == 2
        row = db.scalars(select(SaladDemandSample).where(
            SaladDemandSample.name == "NVIDIA GeForce RTX 5070 Ti Laptop GPU",
            SaladDemandSample.taken_at == NOW)).one()
        assert (row.utilization_pct, row.tier) == (D(184), "high")  # stored as sent

    def test_asks_only_the_public_list_without_cookies_or_credentials(self, db):
        fake = Fake()
        collect(db, fake)
        (call,) = fake.salad_calls()
        assert (call.method, str(call.url)) == ("GET", salad_api.DEMAND_URL)
        assert "cookie" not in call.headers and "authorization" not in call.headers
        assert call.headers["user-agent"] == "gpu-platform/0.1"

    def test_prunes_readings_older_than_400_days(self, db):
        old = NOW - timedelta(days=401)
        db.add(SaladDemandSample(taken_at=old, name="NVIDIA GeForce RTX 3090", variant_names=[]))
        db.add(SaladDemandSample(taken_at=NOW - timedelta(days=399), name="NVIDIA GeForce RTX 3090",
                                 variant_names=[]))
        db.flush()
        assert collect(db, Fake())["pruned"] == 1
        assert stored(db) == 45

    @pytest.mark.parametrize("response", [
        httpx.Response(503, text="down"), httpx.Response(403, text="<html>blocked</html>"),
        httpx.Response(200, json={"not": "a list"}), httpx.Response(429, json={"slow": "down"}),
    ])
    def test_a_failure_is_logged_and_left_behind(self, db, response):
        got = salad.collect_guarded(db, NOW, httpx.MockTransport(Fake(response)), lambda _s: None)
        assert set(got) == {"error"}
        assert stored(db) == 0
        later = NOW + timedelta(hours=13)
        assert salad.collect_guarded(db, later, httpx.MockTransport(Fake()), lambda _s: None) == {
            "gpus": 44, "pruned": 0}  # the session is still fine

    @pytest.mark.parametrize(("response", "wait"), [
        (httpx.Response(500, text="oops"), 1), (httpx.Response(200, json=[]), 1),
        (httpx.Response(403, text="blocked"), 12), (httpx.Response(429, text="slow"), 12),
    ])
    def test_a_failed_try_counts_as_the_hours_read(self, db, response, wait):
        """One request an hour however it ends, and none for half a day after a refusal."""
        fake = Fake(response)

        def go(minutes):
            return salad.collect_guarded(db, NOW + timedelta(minutes=minutes),
                                         httpx.MockTransport(fake), lambda _s: None)

        assert set(go(0)) == {"error"}
        for minutes in (1, 15, 30, 45, wait * 60 - 10):
            assert set(go(minutes)) == {"skipped"}, minutes
        assert len(fake.salad_calls()) == 1
        assert set(go(wait * 60)) == {"error"}
        assert len(fake.salad_calls()) == 2

    def test_the_try_is_kept_before_asking(self, db):
        """A pass killed in the middle of the request still counts."""
        seen = []

        def look(_request):
            seen.append(salad.account(db).config["demand_tried_at"])
            return httpx.Response(200, json=REPLY)

        salad.collect_guarded(db, NOW, httpx.MockTransport(Fake(look)), lambda _s: None)
        assert seen == [NOW.isoformat()]

    def test_a_transport_error_is_left_behind_too(self, db):
        def boom(_request):
            raise httpx.ConnectError("no route")

        got = salad.collect_guarded(db, NOW, httpx.MockTransport(Fake(boom)), lambda _s: None)
        assert got == {"error": "unavailable"}


@pytest.mark.integration
class TestSyncPass:
    def settings(self, **kw):
        return Settings(_env_file=None, app_env="test", **kw)

    def test_the_pass_reads_salad_hourly_when_market_reading_is_on(self, db):
        fake = Fake()
        summary = sync.run_pass(db, self.settings(market_enabled=True),
                                transport=httpx.MockTransport(fake), now=NOW,
                                sleep=lambda _s: None)
        assert summary["salad_demand"] == {"gpus": 44, "pruned": 0}
        again = sync.run_pass(db, self.settings(market_enabled=True),
                              transport=httpx.MockTransport(fake),
                              now=NOW + timedelta(minutes=15), sleep=lambda _s: None)
        assert "skipped" in again["salad_demand"]
        assert len(fake.salad_calls()) == 1

    def test_a_salad_failure_never_stops_the_pass(self, db):
        fake = Fake(httpx.Response(500, text="oops"))
        summary = sync.run_pass(db, self.settings(market_enabled=True),
                                transport=httpx.MockTransport(fake), now=NOW,
                                sleep=lambda _s: None)
        assert set(summary["salad_demand"]) == {"error"}
        assert "recompute" in summary and "alerts" in summary

    def test_no_salad_call_when_market_reading_is_off(self, db):
        fake = Fake()
        summary = sync.run_pass(db, self.settings(market_enabled=False),
                                transport=httpx.MockTransport(fake), now=NOW,
                                sleep=lambda _s: None)
        assert "salad_demand" not in summary and fake.salad_calls() == []


# ---------------------------------------------------------------- the demand views


def keep(db, taken_at, **avg):
    for name, rate in avg.items():
        db.add(SaladDemandSample(taken_at=taken_at, name=name, display_name=name.upper(),
                                 tier="high", utilization_pct=D(120), avg_rate=D(rate),
                                 top25_rate=D(rate) * 2, variant_names=[]))
    db.flush()


@pytest.mark.integration
class TestViews:
    def test_models_ours_first_with_the_card_model_ids(self, db):
        collect(db, Fake())
        rig = Device(name="Salad view rig", device_type=DeviceType.GPU_RIG)
        db.add(rig)
        db.flush()
        m3090 = db.scalar(select(GpuModel.id).where(GpuModel.model_name == "RTX 3090"))
        db.add(DeviceGpu(device_id=rig.id, gpu_model_id=m3090, slot=0))
        db.flush()
        got = salad.demand_models(db, NOW)
        assert len(got) == 44
        assert (got[0]["name"], got[0]["our_model_ids"]) == ("NVIDIA GeForce RTX 3090", [m3090])
        assert got[0]["demand_pct"] == D(97) and got[0]["avg"] == D("0.10445574537194141")
        assert all(not g["our_model_ids"] for g in got[1:])
        assert got[1]["name"] == "NVIDIA GeForce RTX A5000"  # then Salad's own order
        laptop = next(g for g in got if g["name"] == "NVIDIA GeForce RTX 5070 Ti Laptop GPU")
        assert laptop["demand_pct"] == D(100)

    def test_history_points_and_potential(self, db):
        gpu = "NVIDIA GeForce RTX 3090"
        for hours in range(0, 72):
            keep(db, NOW - timedelta(hours=hours), **{gpu: "0.1" if hours % 2 else "0.2"})
        day = salad.demand_history(db, gpu, "24h", NOW)
        assert len(day["points"]) == 24
        assert day["now"]["avg"] == D("0.2") and day["now"]["demand_pct"] == D(100)
        assert day["potential"] == {"per_day_avg": D("4.8"), "per_30d_avg": D("144")}
        year = salad.demand_history(db, gpu, "365d", NOW)
        assert len(year["points"]) in (3, 4)  # one a day (Bahrain days)
        assert all(D("0.1") <= p["avg"] <= D("0.2") for p in year["points"])
        assert salad.demand_history(db, "NVIDIA GeForce RTX 9999", "7d", NOW) is None

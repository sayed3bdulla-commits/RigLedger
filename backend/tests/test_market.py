"""The GPU market: reading the public listings, summing them up, and what a card would earn."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import func, select

from app.integrations import market as api
from app.integrations.base import make_client
from app.models import ElectricityTariff, MarketSample
from app.services import market
from tests.test_accounting import device
from tests.test_integrations import logged_in

NOW = datetime(2026, 11, 5, 10, 0, tzinfo=UTC)
pytestmark = pytest.mark.integration


def server(cards, per_day_usd, rented=False, cc="US", key="on_demand_usd", **spec):
    return {
        "gpu_array": cards,
        "rented": rented,
        "reliability": spec.pop("reliability", None),
        "price": {
            "usd": {
                "on_demand_btc": None,
                "on_demand_clore": None,
                "on_demand_usd": None,
                key: per_day_usd,
            }
        },
        "specs": {"net": {"cc": cc, "down": spec.pop("down", None)}, **spec},
    }


def full_3090(per_day, rented=False, **change):
    """One 3090 at full power in a server with nothing short."""
    spec = {
        "pl": [350],
        "cpus": "8/16",
        "ram": 32,
        "pcie_rev": 4,
        "pcie_width": 16,
        "disk": "Samsung 990 1000.5GB",
        "down": 500,
        "reliability": 0.99,
    }
    return server(["RTX 3090"], per_day, rented, **{**spec, **change})


class Fake:
    def __init__(self):
        self.calls = []
        self.servers = [
            server(["RTX 3090"], 2.4, rented=True, cc="DE"),
            server(["RTX 3090"], 4.8, cc="US"),
            server(["RTX 3090"] * 2, 9.6, rented=True, cc="DE", key="on_demand_clore"),
            server(["RTX 3090", "RTX 3080"], 5),  # mixed: says nothing about either
            server(["CMP 90HX"], 1),  # not followed
        ]
        self.vast_down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.host)
        if request.url.host == "api.clore.ai":
            return httpx.Response(200, json={"servers": self.servers, "code": 0})
        if request.url.host == "console.vast.ai":
            if self.vast_down:
                return httpx.Response(403, json={"error": "no"})
            name = request.url.params["q"]
            offers = [
                {"num_gpus": 1, "dph_total": 0.2, "dph_base": 0.18, "geolocation": "Texas, US"}
            ]
            return httpx.Response(200, json={"offers": offers if 'RTX 3090"' in name else []})
        if request.url.host == "console-api.akash.network":
            models = [
                {
                    "model": "rtx3090",
                    "availability": {"total": 10, "available": 0},
                    "price": {"min": 0.09, "max": 0.16, "avg": 0.13, "med": 0.15},
                },
                {"model": "rtx4090", "availability": {"total": 0, "available": 0}, "price": None},
            ]
            return httpx.Response(200, json={"availability": {}, "models": models})
        if request.url.host == "dashboard.k8s.prd.nos.ci":
            markets = [
                {"slug": "nvidia-3090", "usd_reward_per_hour": 0.1745},
                {"slug": "nvidia-3090-community", "usd_reward_per_hour": 0.1309},
                {"slug": "nvidia-pro6000-6x", "usd_reward_per_hour": 12},  # six cards at once
            ]
            return httpx.Response(200, json=markets)
        if request.url.host == "api.simplepod.ai":
            listings = [
                # One rig of four 3090s, offered one card at a time (2 rented) and as all four
                # at once for $1.00 (none rented): four cards, not eight, and $0.25 a card.
                {
                    "gpuModel": "RTX 3090",
                    "pricePerGpu": 0.25,
                    "gpuCount": 1,
                    "numOfInstances": 4,
                    "rentedDemandCount": 2,
                    "rig": {"id": 7, "gpuCount": 4, "country": "US"},
                },
                {
                    "gpuModel": "RTX 3090",
                    "pricePerGpu": 1.0,
                    "gpuCount": 4,
                    "numOfInstances": 1,
                    "rentedDemandCount": 0,
                    "rig": {"id": 7, "gpuCount": 4, "country": "US"},
                },
                {
                    "gpuModel": "RTX PRO 6000 MIG 2g.48gb",
                    "pricePerGpu": 0.5,
                    "gpuCount": 1,
                    "numOfInstances": 2,
                    "rig": {"id": 8, "gpuCount": 1},
                },
            ]
            return httpx.Response(200, json=listings)
        return httpx.Response(404, json={})


def collect(db, fake, at=NOW, force=False):
    with make_client(httpx.MockTransport(fake)) as http:
        return market.collect(db, http, at, lambda _s: None, force)


def sample(db, platform, card="rtx3090"):
    return db.scalars(
        select(MarketSample)
        .where(MarketSample.platform == platform, MarketSample.card == card)
        .order_by(MarketSample.captured_at.desc())
    ).first()


class TestReading:
    def test_clore_counts_each_card_and_leaves_mixed_servers_out(self, db):
        collect(db, Fake())
        s = sample(db, "clore")
        # Per card an hour: 0.10, 0.20, and the two-card server's 0.20 twice.
        assert (s.offers, s.gpus, s.rented_gpus) == (3, 4, 3)
        assert (s.price_min, s.price_median, s.price_max) == (D("0.1"), D("0.2"), D("0.2"))
        assert s.rented_median == D("0.2")
        assert s.extra["countries"] == {"DE": 2, "US": 1}
        assert (
            db.scalar(
                select(func.count())
                .select_from(MarketSample)
                .where(MarketSample.platform == "clore")
            )
            == 1
        )  # nothing for the mixed or unknown cards

    def test_vast_says_nothing_about_what_is_rented_and_runpod_isnt_read(self, db):
        fake = Fake()
        collect(db, fake)
        vast = sample(db, "vast")
        assert vast.rented_gpus is None and vast.price_median == D("0.2")
        # Its cards are all taken, so its lowest price says nothing about the market.
        assert "api.runpod.io" not in fake.calls and sample(db, "runpod") is None

    def test_one_platform_failing_keeps_the_others_and_an_hour_passes_between_readings(self, db):
        fake = Fake()
        fake.vast_down = True
        result = collect(db, fake)
        assert result["vast"].startswith("bad_response") and result["clore"] == 3
        assert sample(db, "vast") is None and sample(db, "clore") is not None
        calls = len(fake.calls)
        assert collect(db, fake, NOW + timedelta(minutes=30))["skipped"]
        assert len(fake.calls) == calls
        collect(db, fake, NOW + timedelta(hours=1))
        assert len(fake.calls) > calls

    def test_quantiles_are_linear_between_neighbours(self):
        offers = [api.Offer("x", 1, D(p), None, None) for p in ("1", "2", "3", "4")]
        stats = market.summarize(offers)
        assert (stats["price_p25"], stats["price_median"], stats["price_p75"]) == (
            D("1.75"),
            D("2.5"),
            D("3.25"),
        )
        assert stats["rented_gpus"] is None


class TestEarning:
    def test_a_rented_hour_less_the_cut_and_the_power_averaged_over_the_clock(self):
        e = market.economics(D("0.20"), 350, D("50"), D("20"), D("0.04"), D("1499"))
        # Half the hours rented: 0.10 asked, 0.02 to the platform, 0.35 kW * $0.04 * 0.5 = 0.007.
        assert e["hour"] == {
            "gross": D("0.1"),
            "fee": D("0.02"),
            "electricity": D("0.007"),
            "net": D("0.073"),
        }
        assert e["day"] == D("1.752") and e["month"] == D("52.56")
        assert e["roi_months"] == D("28.5")
        assert e["kwh_per_day"] == D("4.20")

    def test_no_figure_without_a_price_a_demand_or_an_electricity_price(self):
        assert market.economics(None, 350, D(50), D(10), D("0.04"), None) is None
        assert market.economics(D("0.2"), 350, None, D(10), D("0.04"), None) is None
        assert market.economics(D("0.2"), 350, D(50), D(10), None, None) is None

    def test_a_card_losing_money_has_no_payback(self):
        e = market.economics(D("0.01"), 450, D(10), D(10), D("0.1"), D("1599"))
        assert e["month"] < 0 and e["roi_months"] is None


class TestPage:
    def test_cards_carry_the_market_the_demand_and_the_owners_cards(self, db):
        fake = Fake()
        fake.servers.append(server(["RTX 3090"] * 8, 19.2))  # ten or more cards: Clore's figures
        collect(db, fake)
        db.add(
            ElectricityTariff(kind="gpu", effective_from=date(2026, 1, 1), usd_per_kwh=D("0.04"))
        )
        device(db, name="Rig 3060")
        device(db, name="1x NVIDIA GeForce RTX 3090")
        db.flush()
        view = market.market(db, NOW + timedelta(minutes=5))
        cards = {c["key"]: c for c in view["cards"]}
        c = cards["rtx3090"]
        # Clore rents the card, so the headline is Clore's: the middle of its rented cards'
        # prices (0.10, 0.20, 0.20) and its share rented over the week, 3 of 12.
        assert c["basis"] == "clore" and c["price"] == D("0.2")
        assert c["demand_percent"] == D("25.0") and c["demand_cards"] == 12
        assert c["demand_platforms"] == ["clore"]
        # Across platforms, one vote each, each at its fair price: Akash halfway between its
        # 0.09 and 0.16, 0.20 Clore's rented and Vast's, 0.25 SimplePod. Nosana's figure is what
        # it pays hosts, not a price.
        assert c["market_price"] == D("0.2") and c["platform_count"] == 4
        assert (c["price_low"], c["price_high"]) == (D("0.125"), D("0.25"))
        assert c["left_out"] == []
        # Rented over the week: Clore 3 of 12, Akash 10 of 10, SimplePod 2 of 4.
        assert c["market_demand_percent"] == D("57.7")
        assert c["buy_basis"] == "sold_median" and c["buy_usd"] == D(1503)
        assert c["used"]["sales"] == 370 and c["economics"]["roi_months"] is not None
        p = c["platforms"]
        assert p["vast"]["you_earn"] == D("0.18") and p["vast"]["fee_basis"] == "host_price"
        assert p["nosana"]["you_earn"] == D("0.1527") and p["nosana"]["renters_pay"] is None
        assert p["clore"]["you_earn"] == D("0.18") and p["clore"]["fee_basis"] == "documented"
        assert p["akash"]["fee_basis"] == "assumed" and p["akash"]["demand_week_percent"] == D(100)
        # Every platform's day counts 90% of the time rented: SimplePod's $0.25 less the cut wins.
        assert all(v["occupancy_used"] == D(90) for v in p.values() if v)
        assert c["best_platform"] == "simplepod"
        # The money counts 90% of the time too, whatever share is measured (25% here):
        # 0.20 x 0.9 = 0.18 an hour, less 10% and 0.35 kW at $0.04 for 90% of the hours.
        assert c["run_percent"] == D(90)
        assert c["economics"]["hour"]["net"] == D("0.1494")
        assert c["economics"]["month"] == D("107.568")
        assert cards["rtx3060"]["owned"] and c["owned"]
        assert not cards["rtx3060ti"]["owned"] and not cards["rtx3090ti"]["owned"]
        assert cards["h100"]["price"] is None and cards["h100"]["economics"] is None
        assert view["fee_basis"] == "documented" and view["fee_percent"] == D(10)

    def test_a_card_clore_rents_few_of_takes_the_other_platforms(self, db):
        collect(db, Fake())  # four 3090s on Clore, three rented: too few to go by
        c = {c["key"]: c for c in market.market(db, NOW + timedelta(minutes=5))["cards"]}["rtx3090"]
        # 0.15 Akash, 0.20 Clore's rented and Vast's, 0.25 SimplePod.
        assert c["basis"] == "market" and c["price"] == D("0.2")
        # Clore 3 of 4, Akash 10 of 10, SimplePod 2 of 4.
        assert c["demand_percent"] == D("83.3") and c["demand_cards"] == 18

    def test_the_owners_price_replaces_the_launch_price(self, api, db):
        admin = logged_in(api, "admin")
        put = admin.http.put(
            "/api/gpu-market/rtx3090/price",
            json={"usd": "900"},
            headers={"X-CSRF-Token": admin.csrf},
        )
        assert put.status_code == 200, put.text
        got = admin.get("/api/gpu-market/rtx3090").json()
        assert got["buy_usd"] == "900.00" and got["buy_basis"] == "owner"
        assert (
            admin.http.delete(
                "/api/gpu-market/rtx3090/price", headers={"X-CSRF-Token": admin.csrf}
            ).status_code
            == 200
        )
        assert admin.get("/api/gpu-market/rtx3090").json()["buy_basis"] == "sold_median"
        assert admin.get("/api/gpu-market/h200").json()["buy_basis"] is None  # sold by quote
        assert admin.get("/api/gpu-market/nope").status_code == 404

    def test_a_viewer_sees_the_market_but_cant_set_a_price(self, api):
        viewer = logged_in(api, "viewer")
        assert viewer.get("/api/gpu-market").status_code == 200
        assert (
            viewer.http.put(
                "/api/gpu-market/rtx3090/price",
                json={"usd": "1"},
                headers={"X-CSRF-Token": viewer.csrf},
            ).status_code
            == 403
        )

    def test_history_is_by_day_and_platform(self, db):
        collect(db, Fake())
        collect(db, Fake(), NOW + timedelta(hours=1))
        rows = [
            r
            for r in market.history(db, "rtx3090", NOW + timedelta(hours=2))
            if r["platform"] == "clore"
        ]
        assert (
            len(rows) == 1 and rows[0]["readings"] == 2 and rows[0]["demand_percent"] == D("75.0")
        )


class TestNewPlatforms:
    def test_akash_nosana_and_simplepod_are_read(self, db):
        result = collect(db, Fake())
        assert (result["akash"], result["nosana"], result["simplepod"]) == (1, 2, 2)
        akash = sample(db, "akash")
        assert (akash.gpus, akash.rented_gpus, akash.price_median) == (10, 10, D("0.15"))
        nosana = sample(db, "nosana")
        assert nosana.host_median == D("0.1527") and nosana.price_median is None
        assert sample(db, "nosana", "rtxpro6000") is None  # a six-card market isn't one card
        pod = sample(db, "simplepod")
        assert (pod.gpus, pod.rented_gpus, pod.price_median) == (4, 2, D("0.25"))
        assert sample(db, "simplepod", "rtxpro6000") is None  # MIG slices aren't cards
        assert sample(db, "vast").host_median == D("0.18")


class TestCompleteServers:
    def test_only_a_card_at_full_power_with_enough_around_it_counts(self):
        card = market.BY_KEY["rtx3090"]
        machine = api._machine(full_3090(8))
        assert market.complete(machine, 1, card)
        for change in (
            {"pl": [300]},  # under 90% of 350 W
            {"cpus": "2/2"},
            {"ram": 16},  # under 90% of the card's 24 GB
            {"pcie_rev": 3, "pcie_width": 4},  # a riser
            {"disk": "x 60.2GB"},
            {"down": 50},
            {"reliability": 0.8},
        ):
            assert not market.complete(api._machine(full_3090(8, **change)), 1, card), change
        # Two cards need twice the threads and RAM.
        assert not market.complete(machine, 2, card)

    def test_the_price_is_a_little_under_the_cheapest_complete_server_free(self, db):
        fake = Fake()
        fake.servers = [
            full_3090(8.0),  # $0.333333 an hour: the cheapest complete one free
            full_3090(9.6),
            full_3090(7.2, rented=True),
            full_3090(2.4, pl=[150]),  # cheap because the card is held back
            full_3090(3.0, ram=16),  # cheap and short of RAM
        ]
        collect(db, fake)
        c = {c["key"]: c for c in market.market(db, NOW + timedelta(minutes=5))["cards"]}["rtx3090"]
        assert c["basis"] == "clore_full"
        assert c["full"]["servers"] == 3 and c["full"]["rented"] == 1
        assert c["full"]["free_min"] == D("0.333333")
        assert c["price"] == D("0.316666")  # 5% under
        assert c["demand_platforms"] == ["clore"]

    def test_with_none_free_the_complete_ones_rented_set_the_price(self, db):
        fake = Fake()
        fake.servers = [
            full_3090(7.2, rented=True),
            full_3090(9.6, rented=True),
            full_3090(2.4, pl=[150]),
        ]
        collect(db, fake)
        c = {c["key"]: c for c in market.market(db, NOW + timedelta(minutes=5))["cards"]}["rtx3090"]
        assert c["basis"] == "clore_full_rented" and c["price"] == D("0.35")


class TestFairPrice:
    """The owner's rule of 2026-11-29: each platform on its own, outlying listings dropped, halfway
    between the reasonable low and high; then the platforms compared the same way."""

    def test_outlying_listings_are_dropped_and_the_price_is_halfway(self):
        prices = [D("0.20"), D("0.21"), D("0.22"), D("0.24"), D("0.25"), D("2.08"), D("0.01")]
        band = market.fair_band(prices)
        assert band["dropped"] == 2 and band["kept"] == 5  # $50 a day and a cent an hour
        assert (band["low"], band["high"]) == (D("0.2"), D("0.25"))
        assert band["price"] == D("0.225") and not band["wide"]

    def test_a_range_still_too_wide_is_flagged(self):
        band = market.fair_band([D("0.10"), D("0.12"), D("0.20"), D("0.30"), D("0.32")])
        assert band["wide"] and band["dropped"] == 0

    def test_a_platform_far_from_the_others_is_left_out(self):
        kept, out = market.compare_platforms(
            {"clore": D("0.22"), "vast": D("0.19"), "akash": D("0.25"), "nosana": D("0.01")})
        assert out == {"nosana"} and set(kept) == {"clore", "vast", "akash"}
        assert market.compare_platforms({"clore": D("0.2"), "vast": D("2")}) == (
            {"clore": D("0.2"), "vast": D("2")}, set())  # two say nothing about each other

    def test_an_unrented_server_at_fifty_dollars_a_day_does_not_set_the_price(self, db):
        fake = Fake()
        # Rented complete 3090s at $0.20 to $0.25 an hour, and one complete server free at $50 a
        # day ($2.08 an hour): the cheapest free one, but nobody pays that.
        fake.servers = [full_3090(per, rented=True) for per in (4.8, 5.0, 5.3, 5.5, 6.0)]
        fake.servers += [full_3090(50)]
        collect(db, fake)
        db.add(
            ElectricityTariff(kind="gpu", effective_from=date(2026, 1, 1), usd_per_kwh=D("0.04"))
        )
        db.flush()
        c = {c["key"]: c for c in market.market(db, NOW + timedelta(minutes=5))["cards"]}["rtx3090"]
        assert c["full"]["free_min"] is None  # outside Clore's fair range: not used
        assert c["price"] < D("0.3") and c["economics"]["month"] < D(200)
        clore = c["platforms"]["clore"]
        assert clore["fair"]["dropped"] == 1 and clore["fair"]["high"] < D("0.3")
        rows = {r["key"]: r for r in market.rental(db, NOW + timedelta(minutes=5))["cards"]}
        assert D(rows["rtx3090"]["typical"]) < D("0.3")

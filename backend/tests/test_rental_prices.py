"""What renting a card costs: each platform's middle price, the typical one and the lowest."""

from datetime import timedelta
from decimal import Decimal as D

import httpx
import pytest

from app.models import FxRate
from app.services import market
from tests.test_integrations import logged_in
from tests.test_market import NOW, Fake, collect, sample

pytestmark = pytest.mark.integration

VERDA = [
    {"currency": "usd", "price_per_hour": 0.942, "gpu": {"description": "1x RTX A6000 48GB"}},
    {"currency": "usd", "price_per_hour": 1.884, "gpu": {"description": "2x RTX A6000 48GB"}},
    {"currency": "usd", "price_per_hour": 2.482, "gpu": {"description": "1x A100 SXM4 80GB"}},
    {"currency": "usd", "price_per_hour": 1.733, "gpu": {"description": "1x A100 SXM4 40GB"}},
    {"currency": "usd", "price_per_hour": 3.102,
     "gpu": {"description": "1x RTX PRO 6000 CC 96GB"}},  # confidential computing: another product
    {"currency": "usd", "price_per_hour": 0.048, "gpu": {"description": ""}},  # CPU only
    {"currency": "usd", "price_per_hour": 9.844, "gpu": {"description": "1x B200 SXM6 180GB"}},
]


class Rental(Fake):
    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "dashboard.k8s.prd.nos.ci":
            self.calls.append(request.url.host)
            return httpx.Response(200, json=[
                # A job pays 0.000180 NOS a second, the host gets 0.000164: 10% on top.
                {"slug": "nvidia-3090", "usd_reward_per_hour": 0.1745,
                 "nos_job_price_per_second": 0.0001804, "nos_reward_per_second": 0.000164},
                {"slug": "nvidia-3090-community", "usd_reward_per_hour": 0.1309,
                 "nos_job_price_per_second": 0.0001353, "nos_reward_per_second": 0.000123},
            ])
        if request.url.host == "api.verda.com":
            self.calls.append(request.url.host)
            return httpx.Response(200, json=VERDA)
        return super().__call__(request)


def test_nosana_renters_pay_its_fee_on_top_of_the_hosts_pay(db):
    collect(db, Rental())
    nosana = sample(db, "nosana")
    assert nosana.host_median == D("0.1527")  # what a host gets, as before
    assert nosana.price_min == D("0.14399") and nosana.price_max == D("0.19195")
    assert nosana.price_median == D("0.16797")


def test_verda_lists_one_card_an_hour_and_leaves_other_products_out(db):
    result = collect(db, Rental())
    assert result["verda"] == 4
    a6000 = sample(db, "verda", "rtxa6000")
    assert (a6000.price_min, a6000.price_max, a6000.offers) == (D("0.942"), D("0.942"), 2)
    a100 = sample(db, "verda", "a100")  # two memory sizes, as the catalogue counts one A100
    assert (a100.price_min, a100.price_max) == (D("1.733"), D("2.482"))
    assert sample(db, "verda", "rtxpro6000") is None


def test_typical_is_the_middle_platform_and_lowest_names_where(db):
    collect(db, Rental())
    db.add(FxRate(base="LOCAL", quote="USD", rate=D("2.659574"), source="test",
                  as_of=NOW - timedelta(days=1)))
    db.flush()
    data = market.rental(db, NOW + timedelta(minutes=1))
    assert data["usd_per_local"] == D("2.659574")
    cards = {c["key"]: c for c in data["cards"]}
    r3090 = cards["rtx3090"]
    got = {p["platform"]: p["median"] for p in r3090["platforms"]}
    # Fair prices: Clore 0.1-0.2, Vast 0.2, Akash halfway between 0.09 and 0.16, SimplePod 0.25,
    # Nosana 0.168.
    assert set(got) == {"clore", "vast", "akash", "simplepod", "nosana"}
    assert [p["median"] for p in r3090["platforms"]] == sorted(got.values())
    assert r3090["lowest_platform"] == "akash" and r3090["lowest"] == D("0.125")
    assert not any(p["left_out"] for p in r3090["platforms"])
    assert r3090["typical"] == sorted(got.values())[2]
    assert cards["rtxa6000"]["platforms"][0]["kind"] == "list"
    assert cards["rtxa6000"]["group"] == "datacenter" and r3090["group"] == "consumer"
    assert "rtx4090" not in cards  # nobody prices it in this reading: not listed


def test_a_providers_list_price_never_counts_as_what_this_rig_could_earn(db):
    collect(db, Rental())
    view = market.market(db, NOW + timedelta(minutes=1))
    a6000 = next(c for c in view["cards"] if c["key"] == "rtxa6000")
    assert a6000["platforms"]["verda"]["you_earn"] is None
    assert a6000["price"] is None and a6000["platform_count"] == 0
    r3090 = next(c for c in view["cards"] if c["key"] == "rtx3090")
    assert r3090["platforms"]["nosana"]["renters_pay"] is None  # the host's side, as before


def test_the_route_answers_a_viewer(api):
    viewer = logged_in(api, "viewer")
    got = viewer.get("/api/gpu-market/rental")
    assert got.status_code == 200 and got.json()["cards"] == []

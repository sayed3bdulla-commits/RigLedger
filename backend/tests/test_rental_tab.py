"""The devices page's «Rental and wallet» tab: received money per rental, per-card splits that add
up, uptime from the panel's readings, and the wallet's balance as on the wallets page."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.models import (
    Device,
    DeviceGpu,
    FxRate,
    IntegrationAccount,
    PlatformSnapshot,
    Rental,
    RevenueRecord,
)
from app.models.common import (
    DeviceType,
    PricePeriodDb,
    RentalEvidence,
    RentalStatus,
    RevenueNature,
    RevenueSource,
    RevenueStream,
    Role,
)
from app.services import imports, uptime
from tests.test_auth_api import logged_in
from tests.test_uptime import readings

pytestmark = pytest.mark.integration


def _credit(s, dev, n, coins, at, fx):
    clore = imports.platform_id_for(s, "clore")
    s.add(RevenueRecord(
        platform_id=clore, source_record_id=f"clore-wallet:1:CLORE:{n}", device_id=dev.id,
        stream=RevenueStream.RENTAL, nature=RevenueNature.ACTUAL,
        source=RevenueSource.PLATFORM_REPORTED, period_start=at - timedelta(minutes=15),
        period_end=at, currency="CLORE", gross_amount=D(coins), fee_amount=D(0),
        net_amount=D(coins), fx_rate_id=fx.id, usd_net_amount=D(coins) * D("0.01")))


def _rental(s, dev, start, end, n):
    s.add(Rental(
        platform_id=imports.platform_id_for(s, "clore"), source_record_id=f"clore:test:{n}",
        device_id=dev.id, external_server_id="srv", started_at=start, ended_at=end,
        status=RentalStatus.COMPLETED, evidence=RentalEvidence.OBSERVED, currency="CLORE",
        price=D(240), price_period=PricePeriodDb.DAY))


@pytest.fixture
def world(api):
    """A rig with two cards. A contract of 240 CLORE a day ($2.40 at $0.01) ran 10 hours and ended
    2 hours ago. 30 + 40 CLORE arrived during it and 10 more at the reading just after it; 5
    arrived before it began. A contract that never ran is on record too."""
    logged_in(api, "viewer", Role.VIEWER)
    now = datetime.now(UTC)
    start, end = now - timedelta(hours=12), now - timedelta(hours=2)
    with api.session() as s:
        fx = FxRate(base="CLORE", quote="USD", rate=D("0.01"), source="test",
                    as_of=now - timedelta(days=3))
        s.add(fx)
        dev = Device(name="Rig", device_type=DeviceType.GPU_RIG)
        s.add(dev)
        s.flush()
        for i, uuid in enumerate(("GPU-A", "GPU-B")):
            s.add(DeviceGpu(device_id=dev.id, slot=i, uuid=uuid, purchase_price_usd=D(0)))
        _rental(s, dev, start, end, 1)
        _rental(s, dev, now - timedelta(hours=1), now - timedelta(hours=1), 2)  # never ran
        _credit(s, dev, 1, "5", start - timedelta(hours=20), fx)
        _credit(s, dev, 2, "30", start + timedelta(hours=3), fx)
        _credit(s, dev, 3, "40", start + timedelta(hours=8), fx)
        _credit(s, dev, 4, "10", end + timedelta(minutes=10), fx)
        # The wallet holds 50 CLORE now, after a withdrawal.
        clore = imports.platform_id_for(s, "clore")
        account = IntegrationAccount(platform_id=clore, label="Clore", config={})
        s.add(account)
        s.flush()
        s.add(PlatformSnapshot(integration_account_id=account.id, endpoint="wallets",
                               captured_at=now - timedelta(minutes=5),
                               payload={"wallets": [{"name": "CLORE-Blockchain", "balance": 50}]}))
        # The rig reported for 30 minutes, went quiet for 30, and has reported for 30 since.
        readings(s, dev, now - timedelta(minutes=90), 30)
        readings(s, dev, now - timedelta(minutes=30), 30)
        s.commit()
        dev_id = dev.id
    return dev_id


def test_received_is_the_wallet_credits_in_the_rental_window(api, world):
    tab = api.client.get("/api/devices/rental-tab?days=30").json()
    rows = tab["rentals"]
    assert len(rows) == 1, "a rental that never ran is hidden"
    row = rows[0]
    # 30 + 40 during it and 10 at the reading after its end; not the 5 from before it.
    assert D(row["received_usd"]) == D("0.80")
    assert D(row["usd_per_day"]) == D("2.40")
    # It was due 100 CLORE for 10 hours and 80 arrived: Clore kept 20%, $0.20 of the $1.00.
    assert D(row["fee_usd"]).quantize(D("0.0001")) == D("0.2000")
    # The rentals list says the same.
    listed = api.client.get("/api/rentals").json()["rentals"]
    ran = next(r for r in listed if r["id"] == row["id"])
    assert D(ran["received_usd"]) == D(row["received_usd"])
    # Each card has half of it, and the halves add up.
    parts = row["by_card"]
    assert len(parts) == 2
    assert sum(D(p["received_usd"]) for p in parts.values()) == D(row["received_usd"])
    assert sum(D(p["fee_usd"]) for p in parts.values()).quantize(D("0.0001")) == D("0.2000")


def test_each_card_adds_up_to_the_whole(api, world):
    tab = api.client.get("/api/devices/rental-tab?days=30").json()
    cards = [c["key"] for c in tab["cards"]]
    assert len(cards) == 2
    views = tab["views"]
    every = views["all"]
    assert D(every["balance"]["coins"]["CLORE"]) == D(85)  # every coin that arrived
    assert D(every["balance"]["usd_today"]) == D("0.85")
    for field in ("received_period_usd", "received_day_usd"):
        assert sum(D(views[k][field]) for k in cards) == D(every[field])
    assert sum(D(views[k]["balance"]["coins"]["CLORE"]) for k in cards) == D(85)
    assert D(views[cards[0]]["balance"]["coins"]["CLORE"]) == D("42.5")
    # The last day: all but the 5 CLORE of a day and a half ago.
    assert D(every["received_day_usd"]) == D("0.80")


def test_wallet_balance_is_the_wallets_page_figure(api, world):
    tab = api.client.get("/api/devices/rental-tab").json()
    wallets = api.client.get("/api/wallets").json()
    assert D(tab["wallet"]["total_usd"]) == D(wallets["total_usd"]) == D("0.50")


def test_uptime_is_from_the_panels_readings(api, world):
    tab = api.client.get("/api/devices/rental-tab").json()
    machine = next(m for m in tab["machines"] if m["id"] == world)
    now = datetime.now(UTC)
    with api.session() as s:
        expected = uptime.device_uptime(s, s.get(Device, world), now - timedelta(days=30), now,
                                        now)["percent"]
    assert machine["uptime"]["source"] == "agent"
    assert abs(machine["uptime"]["percent"] - expected) <= 0.2
    assert 60 < machine["uptime"]["percent"] < 70  # an hour of the last ninety minutes
    assert tab["views"]["all"]["uptime_percent"] == machine["uptime"]["percent"]
    card = tab["cards"][0]["key"]
    assert tab["views"][card]["uptime_percent"] == machine["uptime"]["percent"]


# ---------------------------------------------------------------- sharing credits between rentals


@pytest.fixture
def rig(db):
    """A two-card rig, CLORE at $0.01, and helpers to add rentals and credits to it."""
    from app.core.timeutil import utcnow

    now = utcnow()
    fx = FxRate(base="CLORE", quote="USD", rate=D("0.01"), source="test",
                as_of=now - timedelta(days=5))
    db.add(fx)
    dev = Device(name="Shared rig", device_type=DeviceType.GPU_RIG)
    db.add(dev)
    db.flush()
    for i, uuid in enumerate(("GPU-S0", "GPU-S1")):
        db.add(DeviceGpu(device_id=dev.id, slot=i, uuid=f"{uuid}-{dev.id}",
                         purchase_price_usd=D(0)))
    db.flush()
    counter = iter(range(1000))

    def rental(start, end, price="240", status=RentalStatus.COMPLETED):
        n = next(counter)
        r = Rental(platform_id=imports.platform_id_for(db, "clore"),
                   source_record_id=f"clore:share:{dev.id}:{n}", device_id=dev.id,
                   external_server_id="srv", started_at=start, ended_at=end, status=status,
                   evidence=RentalEvidence.OBSERVED, currency="CLORE",
                   price=None if price is None else D(price),
                   price_period=None if price is None else PricePeriodDb.DAY)
        db.add(r)
        db.flush()
        return r

    def credit(coins, at):
        _credit(db, dev, f"{dev.id}-{next(counter)}", coins, at, fx)
        db.flush()

    return now, dev, rental, credit


def _received(db, rentals, now):
    from app.services import rental_tab

    return rental_tab.received_by_rental(db, rentals, now)


class TestSharedCredits:
    def test_two_tenants_at_once_split_by_price_and_add_up(self, db, rig):
        now, _dev, rental, credit = rig
        a = rental(now - timedelta(hours=10), now - timedelta(hours=1), price="240")
        b = rental(now - timedelta(hours=8), now - timedelta(hours=1), price="120")
        credit("30", now - timedelta(hours=9))  # only A ran then
        credit("45", now - timedelta(hours=4))  # both: 2 to 1
        got = _received(db, [a, b], now)
        assert got[a.id] == D("0.30") + D("0.30")
        assert got[b.id] == D("0.15")
        assert got[a.id] + got[b.id] == D("0.75")  # every credit, once

    def test_a_contract_without_a_dollar_price_splits_equally(self, db, rig):
        now, _dev, rental, credit = rig
        a = rental(now - timedelta(hours=10), now - timedelta(hours=1), price="240")
        b = rental(now - timedelta(hours=10), now - timedelta(hours=1), price=None)
        credit("40", now - timedelta(hours=4))
        got = _received(db, [a, b], now)
        assert got[a.id] == got[b.id] == D("0.20")

    def test_a_credit_in_the_grace_after_a_goes_to_b_once_b_started(self, db, rig):
        now, _dev, rental, credit = rig
        end_a = now - timedelta(hours=3)
        a = rental(now - timedelta(hours=8), end_a)
        b = rental(end_a + timedelta(minutes=5), now - timedelta(hours=1))
        credit("50", end_a - timedelta(minutes=30))  # A's
        credit("20", end_a + timedelta(minutes=10))  # in A's grace, but inside B
        credit("10", now - timedelta(hours=2))  # B's
        got = _received(db, [a, b], now)
        assert got[a.id] == D("0.50")
        assert got[b.id] == D("0.30")
        assert got[a.id] + got[b.id] <= D("0.80")

    def test_a_rental_that_never_ran_takes_no_credit(self, db, rig):
        now, _dev, rental, credit = rig
        end_a = now - timedelta(hours=3)
        a = rental(now - timedelta(hours=8), end_a)
        blip = rental(end_a + timedelta(minutes=2), end_a + timedelta(minutes=2))  # 0 minutes
        credit("20", end_a + timedelta(minutes=10))  # in both graces
        got = _received(db, [a, blip], now)
        assert got[a.id] == D("0.20") and got[blip.id] == 0

    def test_a_linked_rental_keeps_its_figure_and_its_share_stays_unassigned(self, db, rig):
        now, dev, rental, credit = rig
        a = rental(now - timedelta(hours=10), now - timedelta(hours=1), price="240")
        b = rental(now - timedelta(hours=10), now - timedelta(hours=1), price="240")
        db.add(RevenueRecord(
            platform_id=imports.platform_id_for(db, "clore"), source_record_id="csv:linked:1",
            device_id=dev.id, rental_id=a.id, stream=RevenueStream.RENTAL,
            nature=RevenueNature.ACTUAL, source=RevenueSource.CSV_IMPORT,
            period_start=a.started_at, period_end=a.ended_at, currency="USD",
            gross_amount=D(5), fee_amount=D(0), net_amount=D(5), usd_net_amount=D(5)))
        db.flush()
        credit("40", now - timedelta(hours=4))
        got = _received(db, [a, b], now)
        assert got[a.id] == D(5)  # the figure entered for it
        assert got[b.id] == D("0.20")  # its half only: A's half isn't handed to B


class TestRentalRowsByCard:
    def test_a_card_installed_during_the_rental_has_only_its_days(self, db, rig):
        from app.core.timeutil import accounting_day_bounds
        from app.services import accounting, rental_tab
        from app.services import settings as cfg_service

        now, dev, rental, credit = rig
        config = cfg_service.accounting_config(db, now)
        today = accounting.business_today(db)
        d2 = today - timedelta(days=2)
        bound = accounting_day_bounds(d2, config.timezone, config.day_start_hour)[0]
        late = db.scalars(select(DeviceGpu).where(DeviceGpu.device_id == dev.id)
                          .order_by(DeviceGpu.slot)).all()[1]
        late.installed_on = d2
        r = rental(bound - timedelta(hours=12), bound + timedelta(hours=12))  # half on each day
        credit("200", bound + timedelta(hours=11))
        db.flush()
        view = rental_tab.view(db, 30, now)
        row = next(x for x in view["rentals"] if x["id"] == r.id)
        parts = row["by_card"]
        assert len(parts) == 2
        early_key = next(k for k in parts if k != home_ident(late))
        # Day 1: all to the first card; day 2: half each. 3/4 and 1/4 of the price.
        assert parts[home_ident(late)]["usd_per_day"] == D("0.60")
        assert parts[early_key]["usd_per_day"] == D("1.80")
        assert sum(p["usd_per_day"] for p in parts.values()) == row["usd_per_day"]
        assert parts[home_ident(late)]["fee_usd"] is not None
        assert sum(p["received_usd"] for p in parts.values()) == row["received_usd"]

    def test_a_machine_with_no_card_is_named_after_the_machine(self, db, rig):
        from app.services import rental_tab

        now, _dev, _rental, _credit_ = rig
        fx = db.scalars(select(FxRate).where(FxRate.base == "CLORE")).first()
        miner = Device(name="Box without cards", device_type=DeviceType.ASIC)
        db.add(miner)
        db.flush()
        _credit(db, miner, f"m-{miner.id}", "10", now - timedelta(hours=2), fx)
        db.flush()
        view = rental_tab.view(db, 30, now)
        named = {c["key"]: c["name"] for c in view["cards"]}
        assert named[f"machine:{miner.id}"] == "Box without cards"


def home_ident(card):
    from app.services import home

    return home._card_ident(card)  # noqa: SLF001

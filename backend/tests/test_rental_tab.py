"""What each Clore rental received (services/rental_tab.py), as the rentals list shows it."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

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
from app.services import imports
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
    listed = api.client.get("/api/rentals").json()["rentals"]
    ran = next(r for r in listed if r["device_id"] == world and r["ended_at"] != r["started_at"])
    # 30 + 40 during it and 10 at the reading after its end; not the 5 from before it.
    assert D(ran["received_usd"]) == D("0.80")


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

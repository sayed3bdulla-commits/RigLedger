"""No mining is estimated from a hashrate any more (round 5, the owner: "it never works").

A day booked with such an estimate before keeps it as it was: it can only shrink when hours turn
out rented, or be replaced by the pool's real reward. The partner pages still label that part.
Business day = Asia/Bahrain (UTC+3) from 00:00.
"""

from datetime import timedelta
from decimal import Decimal as D

import pytest

from app.models import DailyDevicePnl, IntegrationAccount, TelemetryReading
from app.models.common import RentalStatus, TelemetrySource
from app.services import accounting, busy, earnings, project
from tests.test_accounting import (
    DAY,
    NOW,
    device,
    local,
    platform_id,
    rate,
    rental,
    revenue,
)

pytestmark = pytest.mark.integration

KEY = accounting.HASHRATE_ESTIMATE_KEY


def link(db, dev, role, *, code, coin=None):
    from app.models import DevicePlatformLink
    from app.models.common import PlatformRole

    acct = IntegrationAccount(platform_id=platform_id(db, code), label=f"{code}-{dev.id}",
                              config={"coin": coin} if coin else {})
    db.add(acct)
    db.flush()
    db.add(DevicePlatformLink(device_id=dev.id, integration_account_id=acct.id,
                              role=PlatformRole(role), external_id=f"{code}{dev.id}",
                              active_from=DAY - timedelta(days=400)))
    db.flush()
    return acct


def clore_host(db, **kw):
    """A Clore server with a pool worker and a hashrate typed in: once estimated, now not."""
    dev = device(db, name="Rig-1")
    rate(db, dev, mining_coin="COIN", mining_algorithm="algo-x", target_hashrate=D("10"),
         target_hashrate_unit="TH/s", **kw)
    link(db, dev, "rental", code="clore")
    link(db, dev, "mining", code="kryptex", coin="COIN")
    return dev


def working(db, dev, start, hours, *, util=100, watts=350, every=5):
    at = start
    while at < start + timedelta(hours=hours):
        db.add(TelemetryReading(device_id=dev.id, gpu_index=0, measured_at=at,
                                source=TelemetrySource.AGENT, power_w=watts,
                                utilization_percent=util))
        at += timedelta(minutes=every)
    db.flush()


def compute(db, dev):
    ctx = accounting.make_day_context(db, DAY, NOW)
    row = accounting.compute_device_day(db, dev, ctx)
    db.flush()
    return row


def booked_before(db, dev, usd="0.5", hours="6"):
    """The day as an earlier version booked it: with an estimate from a hashrate."""
    row = compute(db, dev)
    row.inputs = {**row.inputs, KEY: {"hours": hours, "running_hours": "0", "usd": usd,
                                      "replaced_by_pool": False, "coin": "COIN"}}
    db.flush()
    return row


class TestNoNewEstimate:
    def test_a_working_clore_host_with_a_typed_hashrate_gets_none(self, db):
        dev = clore_host(db)
        working(db, dev, local(0), 6)
        row = compute(db, dev)
        assert KEY not in row.inputs
        assert row.mining_revenue_estimate == 0 and row.mining_revenue_unconfirmed == 0

    def test_its_mining_page_has_no_figure_from_the_hashrate(self, db):
        dev = clore_host(db)
        working(db, dev, NOW - timedelta(minutes=30), 1)
        figure = earnings.device_earnings(db, dev, NOW)
        assert figure["per_day"] is None and figure["basis"] is None
        assert figure["estimate"] is None

    def test_the_devices_page_has_no_figure_from_the_hashrate(self, db):
        dev = clore_host(db)
        working(db, dev, NOW - timedelta(minutes=2), 1, every=1)
        now = project._rig_now(db, dev)  # noqa: SLF001
        assert now["mining_usd_per_day"] is None and now["mining_basis"] is None


class TestAnOldDayKeepsIts:
    def test_a_recompute_keeps_its_dollars(self, db):
        dev = clore_host(db)
        working(db, dev, local(0), 6)
        booked_before(db, dev)
        again = compute(db, dev)
        assert again.mining_revenue_unconfirmed == D("0.5")
        assert again.mining_estimate_hashrate == D("0.5")
        assert again.inputs[KEY]["usd"] == "0.5"

    def test_more_working_hours_do_not_raise_it(self, db):
        dev = clore_host(db)
        working(db, dev, local(0), 6)
        booked_before(db, dev)
        working(db, dev, local(8), 4)
        assert compute(db, dev).mining_revenue_unconfirmed == D("0.5")

    def test_a_rental_entered_later_lowers_it_and_no_hour_counts_twice(self, db):
        dev = clore_host(db)
        working(db, dev, local(0), 6)
        booked_before(db, dev)
        rental(db, dev, local(0), local(3), status=RentalStatus.COMPLETED)
        again = compute(db, dev)
        est = again.inputs[KEY]
        assert again.rental_hours == 3 and D(est["hours"]) == 3
        assert again.mining_revenue_unconfirmed == D("0.25")  # its own dollars an hour

    def test_the_pools_real_reward_replaces_it(self, db):
        dev = clore_host(db)
        working(db, dev, local(0), 6)
        booked_before(db, dev)
        revenue(db, dev, gross="0.30")
        again = compute(db, dev)
        assert again.mining_revenue_actual == D("0.30")
        assert again.mining_revenue_unconfirmed == 0
        assert again.inputs[KEY]["replaced_by_pool"] is True

    def test_reports_still_label_the_estimated_part(self, db):
        from app.services import reports

        dev = clore_host(db)
        working(db, dev, local(0), 6)
        booked_before(db, dev)
        compute(db, dev)
        report = reports.daily_rows(db, DAY, DAY)
        assert report["totals"]["mining_estimate_hashrate"] == D("0.5")
        assert reports.day_detail(db, DAY)["devices"][0]["mining_estimate_hashrate"] == D("0.5")


def test_partners_page_and_card_carry_the_estimated_part(db, monkeypatch):
    """Where an old estimate lands in partner money, its part is still given so the page and the
    card can say «منها تقديري»: each partner's share in proportion to their revenue."""
    from sqlalchemy import delete

    from app.services import distribution, partner_card
    from tests.test_home import pnl
    from tests.test_partner_price import DAY1, today_is, world

    p, rig, ids = world(db)
    today_is(monkeypatch, DAY1)
    db.execute(delete(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id))
    row = pnl(db, rig, DAY1, unconfirmed="4")
    row.inputs = {KEY: {"usd": "4.00000000", "hours": "24"}}
    db.flush()
    distribution.distribute_day(db, DAY1, "allocate")
    statement = project.partners_statement(db, "gpu", DAY1, DAY1)
    by_id = {r["id"]: r for r in statement["partners"]}
    assert by_id[ids["A"]]["estimated"] == D("3.00")  # A owns 3/4 of the rig's revenue
    assert by_id[ids["B"]]["estimated"] == D("1.00")
    assert statement["totals"]["estimated"] == D("4.00")
    assert partner_card.card(db, ids["A"], "gpu")["totals"]["estimated"] == D("3.00")


class TestBusyRule:
    def test_load_decides_when_there_is_one(self):
        loaded = TelemetryReading(utilization_percent=busy.BUSY_UTILIZATION, power_w=1)
        idle = TelemetryReading(utilization_percent=10, power_w=400)
        assert busy.is_busy(loaded, D(100)) and not busy.is_busy(idle, D(100))

    def test_watts_above_the_threshold_without_a_load(self):
        assert busy.is_busy(TelemetryReading(power_w=150), D(100))
        assert not busy.is_busy(TelemetryReading(power_w=90), D(100))


def test_the_mining_calculator_is_gone(api):
    assert api.client.get("/api/mining-calculator?kind=gpu").status_code == 404


def test_no_learned_hashrates_are_kept(db):
    from sqlalchemy import text

    assert db.execute(text("SELECT to_regclass('learned_hashrates')")).scalar() is None

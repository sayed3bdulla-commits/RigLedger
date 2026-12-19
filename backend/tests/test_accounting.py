"""Accounting engine: ownership, daily device P&L, distribution, balances.

Scenarios follow GPU.md §18: #3 partners' contributions, #4 one device's profit,
#5 distribution by ownership, #6 electricity, #7 rental hours without double counting,
#11/#12 thirty days with every day present, #13 mining earnings vs payouts not summed,
#14 rounding of small amounts. Business day = Asia/Bahrain (UTC+3) from 00:00.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import func, select

from app.models import (
    DailyDevicePnl,
    Device,
    DeviceGpu,
    DeviceRate,
    DeviceStatusSnapshot,
    ElectricityTariff,
    Expense,
    FxRate,
    IntegrationAccount,
    PartnerAllocation,
    Platform,
    Rental,
    RevenueRecord,
    TelemetryReading,
)
from app.models.common import (
    AssetKind,
    DeviceType,
    DistributionNature,
    ExpenseAllocation,
    ExpenseCategory,
    MiningRecognition,
    OperatingState,
    OwnershipMethod,
    PricePeriodDb,
    RentalEvidence,
    RentalStatus,
    RevenueNature,
    RevenueSource,
    RevenueStream,
    WithdrawalKind,
)
from app.services import accounting, distribution, ownership
from app.services.audit import AuditContext
from app.services.ownership import OwnershipError

pytestmark = pytest.mark.integration

CTX = AuditContext(request_id="test")
DAY = date(2026, 10, 1)
NOW = datetime(2026, 10, 20, tzinfo=UTC)


def local(hour: float, day: int = 1) -> datetime:
    """Bahrain wall-clock time on October `day` as an aware UTC datetime."""
    return datetime(2026, 10, day, tzinfo=UTC) + timedelta(hours=hour - 3)


# ---------------------------------------------------------------- factories


def platform_id(db, code="manual"):
    return db.scalar(select(Platform.id).where(Platform.code == code))


def device(db, name="Rig-1", cards=0, card_price="0", **kw):
    d = Device(name=name, device_type=DeviceType.GPU_RIG, **kw)
    db.add(d)
    db.flush()
    for i in range(cards):
        db.add(DeviceGpu(device_id=d.id, slot=i, purchase_price_usd=D(card_price)))
    db.flush()
    return d


def rate(db, dev, **kw):
    since = kw.pop("effective_from", date(2026, 1, 1))
    r = DeviceRate(device_id=dev.id, effective_from=since, **kw)
    db.add(r)
    db.flush()
    return r


def tariff(db, usd="0.10", since=date(2026, 1, 1)):
    db.add(ElectricityTariff(effective_from=since, usd_per_kwh=D(usd)))
    db.flush()


_seq = iter(range(1, 10**6))


def revenue(db, dev, *, stream=RevenueStream.MINING, nature=RevenueNature.ACTUAL,
            source=RevenueSource.PLATFORM_REPORTED, start=None, end=None, gross="10",
            fee="0", currency="USD", **kw):
    g, f = D(gross), D(fee)
    r = RevenueRecord(platform_id=platform_id(db), source_record_id=f"r{next(_seq)}",
                      device_id=dev.id, stream=stream, nature=nature, source=source,
                      period_start=start or local(0), period_end=end or local(24),
                      currency=currency, gross_amount=g, fee_amount=f, net_amount=g - f, **kw)
    db.add(r)
    db.flush()
    return r


def rental(db, dev, start, end, status=RentalStatus.COMPLETED):
    r = Rental(platform_id=platform_id(db, "clore"), source_record_id=f"rent{next(_seq)}",
               device_id=dev.id, started_at=start, ended_at=end, status=status,
               evidence=RentalEvidence.OBSERVED)
    db.add(r)
    db.flush()
    return r


def snapshots(db, dev, state, start, hours, online=True):
    acct = db.scalar(select(IntegrationAccount))
    if acct is None:
        acct = IntegrationAccount(platform_id=platform_id(db, "kryptex"), label="test")
        db.add(acct)
        db.flush()
    for h in range(hours):
        db.add(DeviceStatusSnapshot(integration_account_id=acct.id, external_id=dev.name,
                                    device_id=dev.id, captured_at=start + timedelta(hours=h),
                                    state=state, online=online))
    db.flush()


def partners(db, n=3):
    return [ownership.create_partner(db, CTX, code=f"P{i}", name=f"Partner {i}")
            for i in range(1, n + 1)]


def device_asset(db, dev, owners: dict, method=OwnershipMethod.FIXED_PERCENT):
    a = ownership.create_asset(db, CTX, kind=AssetKind.DEVICE, name=dev.name,
                               ownership_method=method, device_id=dev.id)
    ownership.set_ownership(db, CTX, asset_id=a.id, effective_from=date(2026, 1, 1),
                            method=OwnershipMethod.FIXED_PERCENT,
                            shares={p.id: D(v) for p, v in owners.items()})
    return a


def day_row(db, dev, day=DAY) -> DailyDevicePnl:
    accounting.compute_day(db, day, NOW)
    return db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.device_id == dev.id,
                                                   DailyDevicePnl.day == day)).one()


def allocations(db, nature=DistributionNature.REALIZED, day=DAY):
    """Net per partner for one day, summed over all assets."""
    out = {}
    for a in db.scalars(select(PartnerAllocation).where(
            PartnerAllocation.day == day, PartnerAllocation.nature == nature)):
        out[a.partner_id] = out.get(a.partner_id, 0) + a.net_usd
    return out


# ---------------------------------------------------------------- ownership


class TestOwnership:
    def test_gpu_md_contributions_600_900_1000(self, db):
        p1, p2, p3 = partners(db)
        dev = device(db)
        a = ownership.create_asset(db, CTX, kind=AssetKind.DEVICE, name="Rig-1",
                                   ownership_method=OwnershipMethod.CONTRIBUTION, device_id=dev.id)
        for p, amount in ((p1, 600), (p2, 900), (p3, 1000)):
            ownership.add_contribution(db, CTX, partner_id=p.id, asset_id=a.id,
                                       amount_usd=D(amount), contributed_on=date(2026, 1, 5))
        rows = ownership.set_ownership(db, CTX, asset_id=a.id, effective_from=date(2026, 1, 5),
                                       method=OwnershipMethod.CONTRIBUTION)
        assert {r.partner_id: r.percent for r in rows} == {p1.id: 24, p2.id: 36, p3.id: 40}

    def test_equal_thirds_are_stored_summing_to_exactly_100(self, db):
        ps = partners(db)
        dev = device(db)
        a = ownership.create_asset(db, CTX, kind=AssetKind.DEVICE, name="Rig-1",
                                   ownership_method=OwnershipMethod.CONTRIBUTION, device_id=dev.id)
        for p in ps:
            ownership.add_contribution(db, CTX, partner_id=p.id, asset_id=a.id,
                                       amount_usd=D(500), contributed_on=date(2026, 1, 5))
        rows = ownership.set_ownership(db, CTX, asset_id=a.id, effective_from=date(2026, 1, 5),
                                       method=OwnershipMethod.CONTRIBUTION)
        assert sum(r.percent for r in rows) == 100
        assert sorted(r.percent for r in rows) == [D("33.333333"), D("33.333333"),
                                                   D("33.333334")]

    @pytest.mark.parametrize("shares", [
        {0: "50", 1: "49"},  # sums to 99
        {0: "50", 1: "50.0000001"},  # too many decimals
        {0: "120", 1: "-20"},  # out of range
    ])
    def test_fixed_shares_validated(self, db, shares):
        ps = partners(db, 2)
        pool = ownership.create_asset(db, CTX, kind=AssetKind.SHARED_POOL, name="Pool",
                                      ownership_method=OwnershipMethod.FIXED_PERCENT)
        with pytest.raises(OwnershipError):
            ownership.set_ownership(db, CTX, asset_id=pool.id, effective_from=DAY,
                                    method=OwnershipMethod.FIXED_PERCENT,
                                    shares={ps[i].id: D(v) for i, v in shares.items()})

    def test_versions_are_effective_dated(self, db):
        p1, p2 = partners(db, 2)
        pool = ownership.create_asset(db, CTX, kind=AssetKind.SHARED_POOL, name="Pool",
                                      ownership_method=OwnershipMethod.FIXED_PERCENT)
        for when, (a, b) in ((date(2026, 1, 1), ("50", "50")), (date(2026, 6, 1), ("30", "70"))):
            ownership.set_ownership(db, CTX, asset_id=pool.id, effective_from=when,
                                    method=OwnershipMethod.FIXED_PERCENT,
                                    shares={p1.id: D(a), p2.id: D(b)})
        def on(day):
            return {s.partner_id: s.percent for s in ownership.ownership_on(db, pool.id, day)}

        assert on(date(2026, 5, 31)) == {p1.id: 50, p2.id: 50}
        assert on(date(2026, 6, 1)) == {p1.id: 30, p2.id: 70}
        from app import models

        assert len(set(db.scalars(select(models.OwnershipShare.effective_from).where(
            models.OwnershipShare.asset_id == pool.id)))) == 2

    def test_corrections_reduce_but_never_overdraw(self, db):
        (p1,) = partners(db, 1)
        pool = ownership.create_asset(db, CTX, kind=AssetKind.SHARED_POOL, name="Pool",
                                      ownership_method=OwnershipMethod.CONTRIBUTION)
        c = ownership.add_contribution(db, CTX, partner_id=p1.id, asset_id=pool.id,
                                       amount_usd=D(100), contributed_on=DAY)
        with pytest.raises(OwnershipError):
            ownership.add_contribution(db, CTX, partner_id=p1.id, asset_id=pool.id,
                                       amount_usd=D(-10), contributed_on=DAY)  # not a correction
        ownership.add_contribution(db, CTX, partner_id=p1.id, asset_id=pool.id,
                                   amount_usd=D(-40), contributed_on=DAY, corrects_id=c.id)
        with pytest.raises(OwnershipError):
            ownership.add_contribution(db, CTX, partner_id=p1.id, asset_id=pool.id,
                                       amount_usd=D(-61), contributed_on=DAY, corrects_id=c.id)
        assert ownership.contribution_totals(db, pool.id, DAY) == {p1.id: 60}

    def test_one_asset_per_device(self, db):
        dev = device(db)
        ownership.create_asset(db, CTX, kind=AssetKind.DEVICE, name="a",
                               ownership_method=OwnershipMethod.FIXED_PERCENT, device_id=dev.id)
        with pytest.raises(OwnershipError):
            ownership.create_asset(db, CTX, kind=AssetKind.DEVICE, name="b",
                                   ownership_method=OwnershipMethod.FIXED_PERCENT, device_id=dev.id)


# ---------------------------------------------------------------- daily device P&L


class TestDevicePnl:
    def test_gpu_md_revenue_10_costs_3_net_7(self, db):
        dev = device(db)
        rate(db, dev, power_w_mining=1000)
        tariff(db, "0.10")
        revenue(db, dev, gross="10", fee="1")
        snapshots(db, dev, OperatingState.RUNNING, local(0), 20)  # 20 h x 1 kW = 20 kWh = $2
        row = day_row(db, dev)
        assert (row.mining_revenue_actual, row.fees, row.electricity_cost) == (10, 1, 2)
        assert row.net_profit_actual == 7

    def test_six_hour_rental_is_six_hours(self, db):
        dev = device(db)
        rental(db, dev, local(6), local(12))
        assert day_row(db, dev).rental_hours == 6

    def test_overlapping_rental_reports_counted_once(self, db):
        dev = device(db)
        rental(db, dev, local(0), local(10))
        rental(db, dev, local(5), local(12))
        rental(db, dev, local(11), local(13), status=RentalStatus.CANCELLED)  # ignored
        assert day_row(db, dev).rental_hours == 12

    def test_100_hour_rental_split_across_days(self, db):
        dev = device(db)
        rental(db, dev, local(22.5), local(22.5) + timedelta(hours=100))
        accounting.compute_day(db, DAY, NOW)
        hours = []
        for d in range(1, 7):
            hours.append(day_row(db, dev, date(2026, 10, d)).rental_hours)
        assert hours == [D("1.5"), 24, 24, 24, 24, D("2.5")] and sum(hours) == 100

    def test_open_rental_counts_only_elapsed_time(self, db):
        dev = device(db)
        rental(db, dev, local(6), None, status=RentalStatus.ACTIVE)
        accounting.compute_day(db, DAY, now=local(9))
        row = db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.device_id == dev.id)).one()
        assert row.rental_hours == 3 and row.is_final is False

    def test_revenue_record_spanning_two_days_is_prorated(self, db):
        dev = device(db)
        revenue(db, dev, stream=RevenueStream.RENTAL, source=RevenueSource.CSV_IMPORT,
                start=local(18), end=local(18, day=2), gross="24")
        assert day_row(db, dev).rental_revenue_actual == 6
        assert day_row(db, dev, date(2026, 10, 2)).rental_revenue_actual == 18

    def test_mining_earnings_and_payouts_are_not_summed(self, db):
        dev = device(db)
        r = rate(db, dev, mining_recognition=MiningRecognition.PLATFORM_REPORTED)
        revenue(db, dev, source=RevenueSource.PLATFORM_REPORTED, gross="5")
        revenue(db, dev, source=RevenueSource.WALLET_PAYOUT, gross="5")  # same money, paid
        row = day_row(db, dev)
        assert row.mining_revenue_actual == 5 and row.mining_payouts_received == 5
        assert [x["source"] for x in row.inputs["not_recognized"]] == ["wallet_payout"]
        r.mining_recognition = MiningRecognition.WALLET_PAYOUT
        db.flush()
        row = day_row(db, dev)
        assert row.mining_revenue_actual == 5
        assert [x["source"] for x in row.inputs["not_recognized"]] == ["platform_reported"]

    def test_unconfirmed_mining_counts_in_profit_and_is_kept_apart(self, db):
        dev = device(db)
        revenue(db, dev, nature=RevenueNature.ESTIMATE, source=RevenueSource.HASHRATE_ESTIMATE,
                gross="3.25")
        row = day_row(db, dev)
        assert row.mining_revenue_actual == 0 and row.mining_revenue_unconfirmed == D("3.25")
        assert row.net_profit_actual == D("3.25")
        assert row.mining_revenue_estimate == D("3.25") and row.net_profit_estimate == D("3.25")
        assert "E-" not in str(row.inputs)  # traces use fixed-point strings ("0.00000000")

    def test_the_confirmed_reward_takes_the_place_of_unconfirmed_mining(self, db):
        dev = device(db)
        revenue(db, dev, nature=RevenueNature.ESTIMATE, source=RevenueSource.HASHRATE_ESTIMATE,
                gross="3")
        reward = revenue(db, dev, source=RevenueSource.PLATFORM_REPORTED, gross="2")
        row = day_row(db, dev)
        assert (row.mining_revenue_actual, row.mining_revenue_unconfirmed) == (2, 1)
        assert row.net_profit_actual == 3  # not 5: the same money at two stages
        reward.gross_amount = reward.net_amount = D("4")
        db.flush()
        row = day_row(db, dev)
        assert (row.mining_revenue_actual, row.mining_revenue_unconfirmed) == (4, 0)
        assert row.net_profit_actual == 4

    def test_a_machine_counted_by_payouts_adds_nothing_unconfirmed(self, db):
        dev = device(db)
        rate(db, dev, mining_recognition=MiningRecognition.WALLET_PAYOUT)
        revenue(db, dev, nature=RevenueNature.ESTIMATE, source=RevenueSource.HASHRATE_ESTIMATE,
                gross="3")
        row = day_row(db, dev)
        assert row.mining_revenue_unconfirmed == 0 and row.net_profit_actual == 0

    def test_superseded_estimate_is_ignored(self, db):
        dev = device(db)
        actual = revenue(db, dev, gross="4")
        revenue(db, dev, nature=RevenueNature.ESTIMATE, source=RevenueSource.HASHRATE_ESTIMATE,
                gross="9", superseded_by_id=actual.id)
        assert day_row(db, dev).mining_revenue_estimate == 0

    def test_foreign_currency_uses_fx_in_force_or_is_flagged(self, db):
        dev = device(db)
        revenue(db, dev, currency="ETC", gross="2", fee="0")
        row = day_row(db, dev)
        assert row.mining_revenue_actual == 0 and "missing_fx_rate" in row.inputs["flags"]
        db.add(FxRate(base="ETC", quote="USD", rate=D("20"), as_of=local(1), source="manual"))
        db.add(FxRate(base="ETC", quote="USD", rate=D("99"), as_of=local(30), source="manual"))
        db.flush()
        assert day_row(db, dev).mining_revenue_actual == 40  # rate at period end, not later

    def test_no_observations_means_no_hours_not_a_guess(self, db):
        dev = device(db)
        row = day_row(db, dev)
        assert (row.mining_hours, row.downtime_hours) == (0, 0)
        assert "no_status_observations" in row.inputs["flags"]


class TestElectricity:
    def test_gpu_md_1_2_kw_for_10_hours(self, db):
        dev = device(db)
        rate(db, dev, power_w_mining=1200)
        tariff(db, "0.10")
        snapshots(db, dev, OperatingState.RUNNING, local(0), 10)
        row = day_row(db, dev)
        assert row.mining_hours == 10
        assert row.energy_kwh_estimated == 12 and row.energy_kwh_measured == 0
        assert row.electricity_cost == D("1.20")

    def test_measured_telemetry_replaces_estimate_where_it_exists(self, db):
        dev = device(db)
        rate(db, dev, power_w_mining=1200)
        tariff(db, "0.10")
        snapshots(db, dev, OperatingState.RUNNING, local(0), 10)
        for m in range(0, 120, 5):  # 2 h of 5-minute samples at 1000 W
            db.add(TelemetryReading(device_id=dev.id, gpu_index=-1, source="agent",
                                    measured_at=local(0) + timedelta(minutes=m), power_w=D(1000)))
        db.flush()
        row = day_row(db, dev)
        assert row.energy_kwh_measured == 2
        assert row.energy_kwh_estimated == D("9.6")  # remaining 8 h x 1.2 kW
        assert row.electricity_cost == D("1.16")

    def test_not_deducted_twice_when_source_is_net(self, db):
        dev = device(db)
        rate(db, dev, power_w_mining=1200, revenue_net_of_electricity=True)
        tariff(db)
        snapshots(db, dev, OperatingState.RUNNING, local(0), 10)
        row = day_row(db, dev)
        assert row.energy_kwh_estimated == 12 and row.electricity_cost == 0
        assert row.electricity_already_netted

    def test_missing_tariff_is_flagged(self, db):
        dev = device(db)
        rate(db, dev, power_w_mining=1200)
        snapshots(db, dev, OperatingState.RUNNING, local(0), 2)
        assert "missing_tariff" in day_row(db, dev).inputs["flags"]

    def test_rental_uses_rental_power_and_rental_wins_over_mining(self, db):
        dev = device(db)
        rate(db, dev, power_w_mining=1000, power_w_rental=500)
        tariff(db, "0.20")
        snapshots(db, dev, OperatingState.RUNNING, local(0), 10)
        rental(db, dev, local(4), local(8))
        row = day_row(db, dev)
        assert (row.rental_hours, row.mining_hours) == (4, 6)
        assert row.energy_kwh_estimated == 8  # 4 h x 0.5 + 6 h x 1.0


class TestExpenses:
    def _expense(self, db, amount, allocation, **kw):
        db.add(Expense(incurred_on=DAY, category=ExpenseCategory.COOLING, description="x",
                       amount_usd=D(amount), allocation=allocation, **kw))
        db.flush()

    def test_allocation_rules(self, db):
        a = device(db, "A", cards=1, card_price="300")
        b = device(db, "B", cards=1, card_price="100")
        self._expense(db, "5", ExpenseAllocation.DEVICE_ONLY, device_id=a.id)
        self._expense(db, "10", ExpenseAllocation.EQUAL_PER_DEVICE)
        self._expense(db, "8", ExpenseAllocation.BY_DEVICE_COST)
        accounting.compute_day(db, DAY, NOW)
        assert day_row(db, a).other_expenses == 5 + 5 + 6
        assert day_row(db, b).other_expenses == 5 + 2

    def test_archived_device_not_charged(self, db):
        a = device(db, "A")
        device(db, "Old", status="archived", archived_at=local(-48))
        self._expense(db, "10", ExpenseAllocation.EQUAL_PER_DEVICE)
        assert day_row(db, a).other_expenses == 10


# ---------------------------------------------------------------- distribution


class TestDistribution:
    def test_net_split_by_ownership(self, db):
        p1, p2, p3 = partners(db)
        dev = device(db)
        device_asset(db, dev, {p1: "24", p2: "36", p3: "40"})
        revenue(db, dev, gross="10")
        distribution.recompute_range(db, CTX, DAY, DAY, NOW)
        assert allocations(db) == {p1.id: D("2.4"), p2.id: D("3.6"), p3.id: D("4.0")}

    def test_one_cent_never_over_distributed(self, db):
        ps = partners(db)
        dev = device(db)
        device_asset(db, dev, {p: "33.333333" for p in ps[:2]} | {ps[2]: "33.333334"})
        revenue(db, dev, gross="0.01")
        distribution.recompute_range(db, CTX, DAY, DAY, NOW)
        alloc = allocations(db)
        assert sum(alloc.values()) == D("0.01") and all(v >= 0 for v in alloc.values())

    def test_card_only_contributor_gets_only_that_card(self, db):
        p1, p2, p3 = partners(db)
        rig = device(db, "Rig", cards=2)
        other = device(db, "Other")
        device_asset(db, rig, {p1: "50", p2: "50"})
        device_asset(db, other, {p1: "50", p2: "50"})
        card_id = db.scalars(select(DeviceGpu.id).where(DeviceGpu.device_id == rig.id)).first()
        card = ownership.create_asset(db, CTX, kind=AssetKind.GPU_CARD, name="Card",
                                      ownership_method=OwnershipMethod.FIXED_PERCENT,
                                      device_gpu_id=card_id)
        ownership.set_ownership(db, CTX, asset_id=card.id, effective_from=date(2026, 1, 1),
                                method=OwnershipMethod.FIXED_PERCENT, shares={p3.id: D(100)})
        revenue(db, rig, gross="10")
        revenue(db, other, gross="100")
        distribution.recompute_range(db, CTX, DAY, DAY, NOW)
        alloc = allocations(db)
        assert alloc[p3.id] == 5  # half of the rig (1 of 2 cards), nothing from "Other"
        assert alloc[p1.id] == alloc[p2.id] == D("52.5")

    def test_device_without_asset_is_reported_unallocated(self, db):
        dev = device(db)
        revenue(db, dev, gross="10")
        summary = distribution.recompute_range(db, CTX, DAY, DAY, NOW)
        assert summary["unallocated"][0]["reason"] == "device_has_no_asset"
        assert allocations(db) == {}

    def test_estimates_are_separate_rows(self, db):
        p1, p2 = partners(db, 2)
        dev = device(db)
        device_asset(db, dev, {p1: "50", p2: "50"})
        revenue(db, dev, gross="4")
        revenue(db, dev, nature=RevenueNature.ESTIMATE, source=RevenueSource.HASHRATE_ESTIMATE,
                gross="10")
        distribution.recompute_range(db, CTX, DAY, DAY, NOW)
        # Shared on the larger of the two, since the reward and the estimate are the same money.
        assert allocations(db) == {p1.id: 5, p2.id: 5}
        assert allocations(db, DistributionNature.ESTIMATED) == {p1.id: 5, p2.id: 5}

    def test_loss_policies(self, db):
        from app.models import AppSetting

        p1, p2 = partners(db, 2)
        dev = device(db)
        device_asset(db, dev, {p1: "50", p2: "50"})
        db.add(Expense(incurred_on=DAY, category=ExpenseCategory.MAINTENANCE, description="fan",
                       amount_usd=D(6), allocation=ExpenseAllocation.DEVICE_ONLY, device_id=dev.id))
        revenue(db, dev, gross="10", start=local(0, 2), end=local(24, 2))
        distribution.recompute_range(db, CTX, DAY, date(2026, 10, 2), NOW)
        assert allocations(db) == {p1.id: -3, p2.id: -3}  # default policy: allocate
        assert allocations(db, day=date(2026, 10, 2)) == {p1.id: 5, p2.id: 5}

        db.add(AppSetting(key="loss_policy", value="carry_forward",
                          effective_from=datetime(2026, 1, 1, tzinfo=UTC)))
        db.flush()
        distribution.recompute_range(db, CTX, DAY, date(2026, 10, 2), NOW)
        assert allocations(db) == {p1.id: 0, p2.id: 0}
        assert allocations(db, day=date(2026, 10, 2)) == {p1.id: 2, p2.id: 2}  # 10 - 6 carried

    def test_shared_pool_expense_comes_off_the_owners_equally(self, db):
        p1, p2 = partners(db, 2)
        pool = ownership.create_asset(db, CTX, kind=AssetKind.SHARED_POOL, name="Pool",
                                      ownership_method=OwnershipMethod.FIXED_PERCENT)
        ownership.set_ownership(db, CTX, asset_id=pool.id, effective_from=date(2026, 1, 1),
                                method=OwnershipMethod.FIXED_PERCENT,
                                shares={p1.id: D(25), p2.id: D(75)})
        db.add(Expense(incurred_on=DAY, category=ExpenseCategory.INTERNET, description="isp",
                       amount_usd=D(40), allocation=ExpenseAllocation.SHARED_POOL,
                       asset_id=pool.id))
        db.flush()
        distribution.recompute_range(db, CTX, DAY, DAY, NOW)
        assert allocations(db) == {p1.id: -20, p2.id: -20}

    def test_recompute_is_idempotent(self, db):
        (p1,) = partners(db, 1)
        dev = device(db)
        device_asset(db, dev, {p1: "100"})
        revenue(db, dev, gross="10")
        for _ in range(3):
            distribution.recompute_range(db, CTX, DAY, DAY, NOW)
        assert db.scalar(select(func.count()).select_from(DailyDevicePnl)) == 1
        assert db.scalar(select(func.count()).select_from(PartnerAllocation)) == 2
        assert allocations(db) == {p1.id: 10}

    def test_thirty_days_all_present(self, db):
        (p1,) = partners(db, 1)
        dev = device(db)
        device_asset(db, dev, {p1: "100"})
        for d in range(1, 31):
            revenue(db, dev, gross="1", start=local(0, d), end=local(24, d))
        summary = distribution.recompute_range(db, CTX, DAY, date(2026, 10, 30), NOW)
        assert summary["days"] == 30
        days = db.scalars(select(DailyDevicePnl.day).order_by(DailyDevicePnl.day)).all()
        assert days == [date(2026, 10, d) for d in range(1, 31)]
        balance = distribution.partner_balances(db, date(2026, 10, 30))[0]
        assert balance["net_realized_usd"] == 30


class TestBalances:
    def test_balance_is_realized_minus_paid_and_voids_are_excluded(self, db):
        p1, p2 = partners(db, 2)
        dev = device(db)
        a = device_asset(db, dev, {p1: "50", p2: "50"})
        ownership.add_contribution(db, CTX, partner_id=p1.id, asset_id=a.id,
                                   amount_usd=D(1000), contributed_on=DAY)
        revenue(db, dev, gross="100", nature=RevenueNature.ACTUAL)
        revenue(db, dev, gross="40", nature=RevenueNature.ESTIMATE,
                source=RevenueSource.HASHRATE_ESTIMATE)
        distribution.recompute_range(db, CTX, DAY, DAY, NOW)
        distribution.record_transaction(db, CTX, partner_id=p1.id, kind=WithdrawalKind.WITHDRAWAL,
                                        amount_usd=D(20), occurred_on=DAY)
        wrong = distribution.record_transaction(db, CTX, partner_id=p1.id,
                                                kind=WithdrawalKind.WITHDRAWAL,
                                                amount_usd=D(999), occurred_on=DAY)
        distribution.void_transaction(db, CTX, wrong, "entered twice")
        b1, b2 = distribution.partner_balances(db, DAY)
        assert (b1["contributed_usd"], b1["net_realized_usd"], b1["paid_out_usd"],
                b1["balance_usd"], b1["net_estimated_usd"]) == (1000, 50, 20, 30, 20)
        assert b2["balance_usd"] == 50

    def test_negative_withdrawal_rejected(self, db):
        (p1,) = partners(db, 1)
        with pytest.raises(ValueError):
            distribution.record_transaction(db, CTX, partner_id=p1.id,
                                            kind=WithdrawalKind.WITHDRAWAL,
                                            amount_usd=D(-5), occurred_on=DAY)


def test_price_period_is_carried_on_rentals(db):
    # Sanity: the engine never interprets a bare rental price (prices need a period).
    dev = device(db)
    r = rental(db, dev, local(1), local(2))
    r.price, r.price_period = D("87.6"), PricePeriodDb.DAY
    db.flush()
    assert day_row(db, dev).rental_hours == 1

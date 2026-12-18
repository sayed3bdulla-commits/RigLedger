"""Dashboard home: the today strip, the daily net per card chart and power now (panel redesign).

Business day = Asia/Bahrain (UTC+3) from 00:00, as in test_accounting.
"""

import statistics
import time
from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import event, select, text

from app.models import DailyDevicePnl, Device, DeviceGpu, Expense, Project, TelemetryReading
from app.models.common import (
    AssetKind,
    DeviceType,
    ExpenseAllocation,
    ExpenseCategory,
    MiningRecognition,
    OwnershipMethod,
    Role,
    TelemetrySource,
)
from app.services import accounting, coin_value, distribution, home, memo, ownership, reports
from app.services.accounting import TELEMETRY_MAX_GAP
from tests.test_accounting import CTX, device, local
from tests.test_auth_api import logged_in

pytestmark = pytest.mark.integration

TODAY = date(2026, 10, 5)
YESTERDAY = date(2026, 10, 4)
NOW = local(12, 5)  # Oct 5, 12:00 Bahrain


# ---------------------------------------------------------------- factories


def pnl(db, dev, day, *, rental="0", mining="0", unconfirmed="0", fees="0", elec="0", other="0",
        kwh_m="0", kwh_e="0"):
    v = {k: D(x) for k, x in dict(rental=rental, mining=mining, unconfirmed=unconfirmed,
                                    fees=fees, elec=elec, other=other).items()}
    net = v["rental"] + v["mining"] + v["unconfirmed"] - v["fees"] - v["elec"] - v["other"]
    row = DailyDevicePnl(
        device_id=dev.id, day=day, mining_recognition=MiningRecognition.PLATFORM_REPORTED,
        rental_revenue_actual=v["rental"], mining_revenue_actual=v["mining"],
        mining_revenue_unconfirmed=v["unconfirmed"], fees=v["fees"],
        electricity_cost=v["elec"], other_expenses=v["other"],
        energy_kwh_measured=D(kwh_m), energy_kwh_estimated=D(kwh_e),
        net_profit_actual=net, net_profit_estimate=net)
    db.add(row)
    db.flush()
    return row


def cards_of(db, dev):
    return db.scalars(select(DeviceGpu).where(DeviceGpu.device_id == dev.id)
                      .order_by(DeviceGpu.slot)).all()


def card_asset(db, card, name):
    return ownership.create_asset(db, CTX, kind=AssetKind.GPU_CARD, name=name,
                                  ownership_method=OwnershipMethod.FIXED_PERCENT,
                                  device_gpu_id=card.id)


def readings(db, dev, slot, start, minutes, watts, step=timedelta(minutes=1)):
    db.add_all(TelemetryReading(device_id=dev.id, gpu_index=slot, measured_at=start + i * step,
                                source=TelemetrySource.AGENT,
                                power_w=None if watts is None else D(watts))
               for i in range(minutes))
    db.flush()


def pool_expense(db, kind, day, amount, voided=False):
    """A shared-pool expense on a pool asset of a project on one side of the panel."""
    project = Project(name=f"{kind} project {amount}", kind=kind)
    db.add(project)
    db.flush()
    pool = ownership.create_asset(db, CTX, kind=AssetKind.SHARED_POOL, name=f"Pool {project.id}",
                                  ownership_method=OwnershipMethod.FIXED_PERCENT)
    pool.project_id = project.id
    db.add(Expense(incurred_on=day, category=ExpenseCategory.INTERNET, description="isp",
                   amount_usd=D(amount), allocation=ExpenseAllocation.SHARED_POOL,
                   asset_id=pool.id, voided_at=NOW if voided else None,
                   void_reason="entered twice" if voided else None))
    db.flush()
    return pool


def reports_net(db, kind, day):
    return reports.daily_rows(db, day, day, kind=kind)["totals"]["net_profit_actual"]


def asic(db, name):
    d = Device(name=name, device_type=DeviceType.ASIC)
    db.add(d)
    db.flush()
    return d


def rig_with_two_card_assets(db):
    dev = device(db, "Rig-A", cards=2)
    c0, c1 = cards_of(db, dev)
    a0, a1 = card_asset(db, c0, "RTX 3090"), card_asset(db, c1, "RTX 3080")
    return dev, (c0, c1), (a0, a1)


def ck(db, asset):
    """The chart key of the physical card an asset holds."""
    card = db.get(DeviceGpu, asset.device_gpu_id)
    return home._card_ident(card)


def values_on(view, day):
    return next(d["values"] for d in view["daily"] if d["day"] == day)


def power_card(view, key):
    return next(c for c in view["power"]["cards"] if c["key"] == key)


# ---------------------------------------------------------------- the daily chart


class TestDailyPerCard:
    def test_cards_of_a_machine_sum_to_its_day(self, db):
        dev, _cards, (a0, a1) = rig_with_two_card_assets(db)
        row = pnl(db, dev, TODAY, rental="6", mining="3", unconfirmed="1", fees="0.5", elec="2",
                  other="0.5", kwh_m="20")
        readings(db, dev, 0, local(10, 5), 120, "300")  # 3:1 measured
        readings(db, dev, 1, local(10, 5), 120, "100")
        v = home.view(db, "gpu", 7, NOW)
        values = values_on(v, TODAY)
        # before electricity 9.00 split equally (4.50 each), then each pays its own power
        assert values == {ck(db, a0): D("3.0"), ck(db, a1): D("4.0")}
        assert sum(values.values()) == row.net_profit_actual
        c0, c1 = power_card(v, ck(db, a0)), power_card(v, ck(db, a1))
        assert (c0["kwh_today"], c1["kwh_today"]) == (D("15"), D("5"))
        assert (c0["cost_today"], c1["cost_today"]) == (D("1.5"), D("0.5"))
        assert v["note"] == "revenue_split_equally"

    def test_rounding_keeps_the_machine_exact(self, db):
        dev = device(db, "Rig-3", cards=3)
        for slot, w in ((0, "100"), (1, "200"), (2, "333")):
            readings(db, dev, slot, local(1, 5), 37, w)
        row = pnl(db, dev, TODAY, mining="0.00000010", elec="0.10000001", kwh_m="1.0001")
        v = home.view(db, "gpu", 7, NOW)
        assert sum(values_on(v, TODAY).values()) == row.net_profit_actual
        cards = v["power"]["cards"]
        assert sum(c["cost_today"] for c in cards) == row.electricity_cost
        assert sum(c["kwh_today"] for c in cards) == D("1.0001")

    def test_card_with_no_power_reading_gets_no_electricity(self, db):
        dev, _cards, (a0, a1) = rig_with_two_card_assets(db)
        pnl(db, dev, TODAY, mining="9", elec="2", kwh_m="20")
        readings(db, dev, 0, local(10, 5), 60, "250")  # slot 1 never reports
        v = home.view(db, "gpu", 7, NOW)
        assert values_on(v, TODAY) == {ck(db, a0): D("2.5"), ck(db, a1): D("4.5")}
        silent = power_card(v, ck(db, a1))
        assert silent["cost_today"] == 0 and silent["kwh_today"] == 0

    def test_equal_split_when_no_card_readings(self, db):
        dev, _cards, (a0, a1) = rig_with_two_card_assets(db)
        pnl(db, dev, TODAY, mining="9", elec="2", kwh_m="20")
        readings(db, dev, -1, local(10, 5), 60, "500")  # wall power only, no card sensors
        v = home.view(db, "gpu", 7, NOW)
        assert values_on(v, TODAY) == {ck(db, a0): D("3.5"), ck(db, a1): D("3.5")}
        assert [c["kwh_today"] for c in v["power"]["cards"]] == [D("10"), D("10")]

    def test_series_order_and_machine_part_without_card_asset(self, db):
        dev = device(db, "Rig-B", cards=2)
        c0, c1 = cards_of(db, dev)
        later = device(db, "Rig-C", cards=1)
        (c2,) = cards_of(db, later)
        a1 = card_asset(db, c1, "Second")  # lower asset id than c2's: comes first
        a2 = card_asset(db, c2, "Third")
        pnl(db, dev, YESTERDAY, mining="4")
        pnl(db, later, YESTERDAY, mining="1")
        v = home.view(db, "gpu", 7, NOW)
        k0, k1, k2 = (home._card_ident(c) for c in (c0, c1, c2))
        assert v["series"] == [
            # one series per physical card, owned or not, in the order the cards were found;
            # cards nothing names go by their machine's name, numbered where it has two
            {"key": k0, "name": "Rig-B", "index": 0},
            {"key": k1, "name": "Rig-B #2", "index": 1},
            {"key": k2, "name": "Rig-C", "index": 2},
        ]
        assert (ck(db, a1), ck(db, a2)) == (k1, k2)
        assert values_on(v, YESTERDAY) == {k0: D("2"), k1: D("2"), k2: D("1")}
        assert values_on(v, TODAY) == dict.fromkeys(values_on(v, TODAY), D(0))
        assert v["period_totals"] == {k0: D("2"), k1: D("2"), k2: D("1")}
        assert [d["day"] for d in v["daily"]] == [TODAY - timedelta(days=i)
                                                  for i in range(6, -1, -1)]

    def test_equal_split_follows_partner_weights(self, db):
        """The revenue split is distribution._device_weights, card for card (removed cards too)."""
        dev = device(db, "Rig-W", cards=3)
        c0, c1, c2 = cards_of(db, dev)
        c2.removed_on = YESTERDAY  # out before yesterday ended: only on earlier days
        db.flush()
        ownership.create_asset(db, CTX, kind=AssetKind.DEVICE, name="Rig-W",
                               ownership_method=OwnershipMethod.FIXED_PERCENT, device_id=dev.id)
        a0 = card_asset(db, c0, "Zero")
        for day in (YESTERDAY - timedelta(days=1), YESTERDAY):
            pnl(db, dev, day, mining="6")
        v = home.view(db, "gpu", 7, NOW)
        device_assets, card_assets = distribution._asset_maps(db)
        for day, on_day in ((YESTERDAY - timedelta(days=1), (c0, c1, c2)), (YESTERDAY, (c0, c1))):
            # each card installed that day takes the same part, owned or not
            w = distribution._device_weights(db, dev.id, day, device_assets, card_assets)
            assert sum(w.values()) == len(on_day)
            got = {k: x for k, x in values_on(v, day).items() if x}
            assert got == {home._card_ident(c): D(6) / len(on_day) for c in on_day}
        assert ck(db, a0) == home._card_ident(c0)


class TestMeasuredEnergy:
    def test_card_kwh_matches_telemetry_energy(self, db):
        """The batched per-card energy equals accounting._telemetry_energy run on one card's
        readings over each business day: gaps, an isolated sample, midnight, missing power."""
        dev = device(db, "Rig-E", cards=1)
        readings(db, dev, 0, local(22, 3), 150, "200")  # 22:00 Oct 3 across midnight
        readings(db, dev, 0, local(3, 4), 1, "180")  # isolated: holds one sampling interval
        readings(db, dev, 0, local(5, 4), 30, "210", step=timedelta(minutes=2))
        readings(db, dev, 0, local(6.5, 4), 3, None)  # no power figure
        readings(db, dev, 0, local(23.95, 4), 10, "190")  # straddles the next midnight
        readings(db, dev, 0, local(11.9, 5), 20, "300")  # runs past "now"
        days = [date(2026, 10, 3), YESTERDAY, TODAY]
        got = home.card_kwh(db, [dev.id], days, NOW)
        rows = db.scalars(select(TelemetryReading).where(
            TelemetryReading.device_id == dev.id)).all()
        for day in days:
            ctx = accounting.make_day_context(db, day, NOW)
            mine = [r for r in rows
                    if ctx.start - TELEMETRY_MAX_GAP <= r.measured_at < ctx.end]
            want, _, _ = accounting._telemetry_energy(mine, ctx.start, min(ctx.end, NOW))
            assert abs(got.get((dev.id, 0, day), D(0)) - want) < D("0.000001"), day
            assert want > 0

    def test_cached_closed_days_equal_the_uncached_figures(self, db):
        """The all-time view caches the closed days and reads only today live: the same figures,
        on the first call, from the cache, and across midnights and gaps at today's start."""
        dev = device(db, "Rig-C", cards=2)
        readings(db, dev, 0, local(22, 2), 200, "200")  # crosses into Oct 3
        readings(db, dev, 1, local(3, 3), 1, "180")  # isolated sample
        readings(db, dev, 0, local(23.9, 4), 15, "190")  # straddles today's start
        readings(db, dev, 1, local(23.95, 4), 3, "250", step=timedelta(minutes=7))  # wide steps
        readings(db, dev, 0, local(9, 5), 60, "300")
        days = [date(2026, 10, 2), date(2026, 10, 3), YESTERDAY, TODAY]
        config = home.cfg_service.accounting_config(db, NOW)
        home.clear_kwh_cache()
        want = home.card_kwh(db, [dev.id], days, NOW, config)
        first = home.cached_card_kwh(db, [dev.id], days, NOW, config, fingerprint=1)
        assert home._CLOSED_KWH  # noqa: SLF001
        again = home.cached_card_kwh(db, [dev.id], days, NOW, config, fingerprint=1)
        assert first == again
        assert set(first) == set(want)
        for k, v in want.items():
            assert abs(first[k] - v) < D("0.0000000001"), k
        assert want[(dev.id, 0, TODAY)] > 0 and want[(dev.id, 1, TODAY)] > 0
        home.clear_kwh_cache()


# ---------------------------------------------------------------- today, yesterday, month


class TestDayFigures:
    def test_today_matches_reports_for_same_day(self, db, monkeypatch):
        dev, _cards, _assets = rig_with_two_card_assets(db)
        other = device(db, "Rig-2")
        pnl(db, dev, TODAY, rental="6", mining="3", unconfirmed="1", fees="0.5", elec="2",
            other="0.5", kwh_m="18", kwh_e="2")
        pnl(db, other, TODAY, mining="2.25", elec="0.75", kwh_m="7.5")
        pnl(db, other, date(2026, 10, 1), mining="1", elec="0.1", kwh_e="1")
        pnl(db, asic(db, "Miner 1"), TODAY, mining="50", elec="9", kwh_m="90")  # the other side
        pool_expense(db, "gpu", TODAY, "0.40")
        pool_expense(db, "gpu", date(2026, 10, 1), "0.05")
        pool_expense(db, "asic", TODAY, "3")  # the other side's pool
        pool_expense(db, "gpu", TODAY, "7", voided=True)
        v = home.view(db, "gpu", 30, NOW)
        for day, got in ((TODAY, v["today"]), (date(2026, 10, 1), None)):
            rep = reports.daily_rows(db, day, TODAY, kind="gpu")["totals"]
            if got is None:
                got = v["month"]
            assert got == {
                "rental": rep["rental_revenue_actual"],
                "mining": rep["mining_revenue_actual"] + rep["mining_revenue_unconfirmed"],
                "revenue": rep["rental_revenue_actual"] + rep["mining_revenue_actual"]
                + rep["mining_revenue_unconfirmed"],
                "electricity": rep["electricity_cost"],
                "kwh": rep["energy_kwh_measured"] + rep["energy_kwh_estimated"],
                "net": rep["net_profit_actual"],
                "estimated": rep["mining_estimate_hashrate"],
            }
        assert v["today"]["net"] == D("7") + D("1.5") - D("0.40")
        assert v["today"]["kwh"] == D("27.5")
        assert v["month"]["net"] == D("8.5") + D("0.9") - D("0.45")
        assert v["yesterday"] is None
        assert v["as_of"] == NOW

    def test_day_matches_reports_with_shared_expense(self, db):
        """Each day's series add up exactly to the reports page's net for that side and day: the
        machines' parts plus a last "pool" series carrying the shared-pool expenses."""
        dev, _cards, (a0, a1) = rig_with_two_card_assets(db)
        readings(db, dev, 0, local(1, 4), 90, "310")
        readings(db, dev, 1, local(1, 4), 90, "97")
        pnl(db, dev, YESTERDAY, rental="3.33333333", mining="1.1", elec="0.77777777",
            fees="0.01", kwh_m="7.7")
        pnl(db, dev, TODAY, mining="2")
        pool_expense(db, "gpu", YESTERDAY, "1.23")
        pool_expense(db, "gpu", YESTERDAY, "0.02")
        pool_expense(db, "gpu", date(2026, 9, 30), "5")  # a day with an expense and no machine row
        pool_expense(db, "asic", YESTERDAY, "9")
        v = home.view(db, "gpu", 7, NOW)
        assert [s["key"] for s in v["series"]] == [ck(db, a0), ck(db, a1), "pool"]
        assert v["series"][-1] == {"key": "pool", "name": "pool", "index": 2}
        for day in [d["day"] for d in v["daily"]]:
            assert sum(values_on(v, day).values()) == reports_net(db, "gpu", day), day
        assert values_on(v, YESTERDAY)["pool"] == D("-1.25")
        assert values_on(v, date(2026, 9, 30)) == {ck(db, a0): 0, ck(db, a1): 0,
                                                   "pool": D("-5")}
        assert v["period_totals"]["pool"] == D("-6.25")
        assert v["yesterday"]["net"] == reports_net(db, "gpu", YESTERDAY)
        asic_view = home.view(db, "asic", 7, NOW)
        assert values_on(asic_view, YESTERDAY) == {"pool": D("-9")}
        assert asic_view["yesterday"] is None  # no machine row that day

    def test_no_pool_series_without_shared_expenses(self, db):
        dev = device(db, "Rig-N", cards=1)
        pnl(db, dev, TODAY, mining="1")
        assert "pool" not in [s["key"] for s in home.view(db, "gpu", 7, NOW)["series"]]

    def test_home_before_first_sync_today(self, db):
        dev = device(db, "Rig-Y", cards=1)
        pnl(db, dev, YESTERDAY, mining="3", elec="1", kwh_m="10")
        v = home.view(db, "gpu", 7, NOW)
        assert v["today"] is None
        assert v["yesterday"]["net"] == D("2") and v["month"]["net"] == D("2")
        assert v["power"]["kwh_today"] == 0 and v["power"]["cost_today"] == 0

    def test_month_is_zeros_without_rows(self, db):
        v = home.view(db, "asic", 30, NOW)
        assert v["today"] is None and v["yesterday"] is None
        assert set(v["month"].values()) == {D(0)}
        assert v["series"] == [] and len(v["daily"]) == 30

    def test_days_must_be_7_30_or_90(self, db):
        with pytest.raises(ValueError):
            home.view(db, "gpu", 14, NOW)


# ---------------------------------------------------------------- power now


class TestPower:
    def test_power_now_and_stopped(self, db):
        dev, (c0, c1), (a0, a1) = rig_with_two_card_assets(db)
        silent = device(db, "Rig-S", cards=1)
        readings(db, dev, 0, NOW - timedelta(minutes=30), 30, "250")  # last one 1 min ago
        last_seen = NOW - timedelta(hours=2)
        readings(db, dev, 1, last_seen - timedelta(minutes=9), 10, "180")
        readings(db, dev, 0, NOW + timedelta(minutes=1), 1, "999")  # after "now": ignored
        v = home.view(db, "gpu", 7, NOW)
        on, off = power_card(v, ck(db, a0)), power_card(v, ck(db, a1))
        assert (on["watts"], on["share"], on["stopped_since"]) == (D("250"), D(1), None)
        assert on["name"] == "Rig-A" and on["device"] == "Rig-A"
        assert (off["watts"], off["share"], off["stopped_since"]) == (None, None, last_seen)
        never = power_card(v, home._card_ident(cards_of(db, silent)[0]))
        assert (never["watts"], never["stopped_since"]) == (None, None)
        assert v["power"]["watts_now"] == D("250")

    def test_two_running_cards_share(self, db):
        dev, _cards, (a0, a1) = rig_with_two_card_assets(db)
        readings(db, dev, 0, NOW - timedelta(minutes=2), 2, "300")
        readings(db, dev, 1, NOW - timedelta(minutes=2), 2, "100")
        v = home.view(db, "gpu", 7, NOW)
        assert power_card(v, ck(db, a0))["share"] == D("0.75")
        assert power_card(v, ck(db, a1))["share"] == D("0.25")
        assert v["power"]["watts_now"] == D("400")


class TestNames:
    """A card's series is named "<model> · <machine>", numbered (1-based, by slot) only when its
    machine has two cards of that model. Slot numbers mean nothing to the owner."""

    def models(self, db, dev, *names):
        from app.models import GpuModel

        for card, name in zip(cards_of(db, dev), names, strict=True):
            card.gpu_model_id = db.scalars(select(GpuModel.id).where(
                GpuModel.model_name == name).order_by(GpuModel.id)).first()
        db.flush()

    def test_model_and_machine(self, db):
        dev = device(db, "Rig 3090", cards=2)
        self.models(db, dev, "RTX 3090", "RTX 3080")
        c0, c1 = cards_of(db, dev)
        a0, a1 = card_asset(db, c0, "RTX 3090 #0"), card_asset(db, c1, "RTX 3080 #1")
        readings(db, dev, 0, NOW - timedelta(minutes=2), 2, "300")
        v = home.view(db, "gpu", 7, NOW)
        assert v["series"] == [
            {"key": ck(db, a0), "name": "RTX 3090 1x", "index": 0},
            {"key": ck(db, a1), "name": "RTX 3080 1x", "index": 1},
        ]
        assert [(c["key"], c["name"]) for c in v["power"]["cards"]] == [
            (ck(db, a0), "RTX 3090 1x"), (ck(db, a1), "RTX 3080 1x")]

    def test_two_of_a_model_in_one_machine_are_numbered(self, db):
        dev = device(db, "Rig", cards=3)
        self.models(db, dev, "RTX 3090", "RTX 3060", "RTX 3090")
        assets = [card_asset(db, c, f"x{c.slot}") for c in cards_of(db, dev)]
        other = device(db, "PC", cards=1)
        self.models(db, other, "RTX 3090")
        (alone,) = cards_of(db, other)
        a3 = card_asset(db, alone, "y")
        v = home.view(db, "gpu", 7, NOW)
        names = {s["key"]: s["name"] for s in v["series"]}
        assert names == {ck(db, assets[0]): "RTX 3090 1x",
                         ck(db, assets[1]): "RTX 3060 1x",
                         ck(db, assets[2]): "RTX 3090 1x #2",
                         ck(db, a3): "RTX 3090 1x #3"}
        assert {c["key"]: c["name"] for c in v["power"]["cards"]} == names

    def test_cards_sharing_their_machines_part_are_named_by_model(self, db):
        """Cards with no asset of their own are still one series each, named by model."""
        dev = device(db, "Rig-M", cards=2)
        self.models(db, dev, "RTX 3090", "RTX 3080")
        v = home.view(db, "gpu", 7, NOW)
        assert [s["name"] for s in v["series"]] == ["RTX 3090 1x", "RTX 3080 1x"]
        assert [c["name"] for c in v["power"]["cards"]] == [
            "RTX 3090 1x", "RTX 3080 1x"]


# ---------------------------------------------------------------- ASIC


class TestAsic:
    def test_asic_series_are_machines(self, db):
        a, b = asic(db, "Miner-A"), asic(db, "Miner-B")
        device(db, "Rig-G", cards=1)  # the GPU side stays out
        pnl(db, a, TODAY, mining="10", elec="4", kwh_m="40")
        pnl(db, b, YESTERDAY, mining="5", elec="1", kwh_m="10")
        for board in (0, 1, 2):
            readings(db, a, board, NOW - timedelta(minutes=1), 1, "1100")
        v = home.view(db, "asic", 7, NOW)
        assert v["series"] == [{"key": f"device:{a.id}", "name": "Miner-A", "index": 0},
                               {"key": f"device:{b.id}", "name": "Miner-B", "index": 1}]
        assert values_on(v, TODAY) == {f"device:{a.id}": D("6"), f"device:{b.id}": D(0)}
        assert values_on(v, YESTERDAY) == {f"device:{a.id}": D(0), f"device:{b.id}": D("4")}
        pa = power_card(v, f"device:{a.id}")
        assert (pa["watts"], pa["kwh_today"], pa["cost_today"]) == (D("3300"), D("40"), D("4"))
        assert pa["name"] == "Miner-A" and pa["device"] == "Miner-A"
        assert power_card(v, f"device:{b.id}")["watts"] is None
        assert v["power"]["watts_now"] == D("3300") and v["today"]["net"] == D("6")


# ---------------------------------------------------------------- API


class TestApi:
    def test_route_viewer_and_validation(self, api):
        logged_in(api, "viewer1", Role.VIEWER)
        r = api.client.get("/api/dashboard/home?kind=gpu&days=30")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["today"] is None and len(body["daily"]) == 30
        assert body["month"]["net"] == "0" and body["power"]["watts_now"] == "0"
        assert "E-" not in r.text
        assert api.client.get("/api/dashboard/home?kind=gpu&days=14").status_code == 422
        assert api.client.get("/api/dashboard/home?kind=cpu&days=7").status_code == 422

    def test_route_needs_login(self, api):
        assert api.client.get("/api/dashboard/home").status_code == 401

    def test_decimals_are_plain_strings(self, api):
        logged_in(api, "viewer2", Role.VIEWER)
        with api.session() as s:
            dev = device(s, "Rig-API", cards=1)
            day = accounting.business_today(s)
            pnl(s, dev, day, mining="0.00000001")
            dev_id = dev.id
            s.commit()
        body = api.client.get("/api/dashboard/home?kind=gpu&days=7").json()
        assert body["today"]["net"] == "0.00000001"
        assert list(body["daily"][-1]["values"].values()) == ["0.00000001"]
        assert all(k.startswith("card:") for k in body["daily"][-1]["values"]) and dev_id


# ---------------------------------------------------------------- performance


def seed_90_days(db):
    """Three rigs (2 + 1 + 1 cards) reporting every minute for 91 days, one P&L row per rig-day."""
    rigs = [device(db, f"Perf-{i}", cards=n) for i, n in enumerate((2, 1, 1))]
    for rig in rigs:
        for card in cards_of(db, rig):
            card_asset(db, card, f"Perf card {card.id}")
    start = local(0, 5) - timedelta(days=91)
    db.execute(text("""
        INSERT INTO telemetry_readings (device_id, gpu_index, measured_at, source, power_w)
        SELECT g.device_id, g.slot, CAST(:start AS timestamptz) + m * interval '1 minute', 'agent',
               150 + (m * 7 + g.slot * 13) % 120
        FROM device_gpus g, generate_series(0, :minutes) AS m
        WHERE g.device_id = ANY(:rigs)
    """), {"start": start, "minutes": 91 * 1440 + 12 * 60, "rigs": [r.id for r in rigs]})
    for rig in rigs:
        for i in range(92):
            pnl(db, rig, TODAY - timedelta(days=i), rental="3.1", mining="2.2",
                unconfirmed="0.3", fees="0.31", elec="1.23456789", other="0.1", kwh_m="12.3456")
    db.execute(text("ANALYZE telemetry_readings"))
    return rigs


class TestPerformance:
    def test_90_days_without_per_day_queries(self, db):
        """The statement count is the guard. The time bound only catches a gross slowdown: about
        250 ms on a developer machine, 2 s allowed so a slow or busy machine doesn't flake."""
        seed_90_days(db)
        total = db.scalar(text("SELECT count(*) FROM telemetry_readings"))
        assert total > 500_000

        statements: list[str] = []

        def count(*_args):
            statements.append(_args[2])

        conn = db.connection()
        event.listen(conn, "before_cursor_execute", count)
        try:
            home.view(db, "gpu", 7, NOW)
            short = len(statements)
            statements.clear()
            timings = []
            for _ in range(3):
                statements.clear()
                # the coins' worth and the lookups are read once per transaction
                # (services/coin_value.py, services/memo.py): each view reads them afresh here, as
                # a page does
                db.info.pop(coin_value.CACHE, None)
                db.info.pop(memo.KEY, None)
                t0 = time.perf_counter()
                v = home.view(db, "gpu", 90, NOW)
                timings.append(time.perf_counter() - t0)
        finally:
            event.remove(conn, "before_cursor_execute", count)
        assert len(v["daily"]) == 90 and len(v["series"]) == 4
        # the same handful of statements whatever the range: nothing runs per day or per card
        # (what a whole day brings costs a few statements per machine, never per day; the cards'
        # names, read once for the chart, are a few more; so is the coins' worth, read once:
        # services/coin_value.py)
        assert len(statements) == short <= 56, statements
        print(f"\nhome.view 90 days over {total} readings: {[round(t * 1000) for t in timings]} ms,"
              f" {len(statements)} statements")
        assert statistics.median(timings) < 2.0


# ---------------------------------------------------------------- owner's dashboard 2026-11-26


class TestOneCardOneSeries:
    def test_a_card_moved_to_other_partners_stays_one_series(self, db):
        """A machine moved from a date keeps its card on two rows (old owners, new owners): the
        chart shows the one physical card, named once, over the whole range."""
        dev = device(db, "1x NVIDIA GeForce RTX 3080", cards=1)
        (old,) = cards_of(db, dev)
        old.uuid, old.removed_on = "GPU-3080", YESTERDAY
        new = DeviceGpu(device_id=dev.id, slot=0, uuid="GPU-3080", installed_on=YESTERDAY,
                        purchase_price_usd=D(0))
        db.add(new)
        db.flush()
        card_asset(db, new, "after the move")
        pnl(db, dev, YESTERDAY - timedelta(days=1), mining="3")
        pnl(db, dev, YESTERDAY, mining="2")
        v = home.view(db, "gpu", 7, NOW)
        assert [s["key"] for s in v["series"]] == ["card:GPU-3080"]
        assert values_on(v, YESTERDAY - timedelta(days=1)) == {"card:GPU-3080": D("3")}
        assert values_on(v, YESTERDAY) == {"card:GPU-3080": D("2")}

    def test_a_machine_whose_card_was_taken_out_still_shows_as_stopped(self, db):
        """Off for more than a day, its card leaves the books; power now still lists it, as its
        card (not the machine), stopped since the machine's last reading."""
        pc = device(db, "Rig 3060", cards=1)
        (card,) = cards_of(db, pc)
        card.removed_on = YESTERDAY - timedelta(days=3)
        last = NOW - timedelta(days=5)
        readings(db, pc, 0, last, 1, "120")
        db.flush()
        v = home.view(db, "gpu", 7, NOW)
        row = power_card(v, home._card_ident(card))
        assert (row["name"], row["watts"], row["stopped_since"]) == ("Rig 3060", None, last)
        assert all(c["key"] != f"device:{pc.id}" for c in v["power"]["cards"])

    def test_days_after_the_card_left_the_books_stay_on_the_card(self, db):
        """The Rig 3060: a day with results after its card was taken out is its card's day."""
        pc = device(db, "Rig 3060", cards=1)
        (card,) = cards_of(db, pc)
        card.removed_on = YESTERDAY - timedelta(days=1)
        pnl(db, pc, YESTERDAY - timedelta(days=2), mining="2")
        pnl(db, pc, YESTERDAY, mining="1.5")
        db.flush()
        v = home.view(db, "gpu", 7, NOW)
        key = home._card_ident(card)
        assert [s["key"] for s in v["series"]] == [key]
        assert values_on(v, YESTERDAY) == {key: D("1.5")}
        assert v["period_totals"] == {key: D("3.5")}

    def test_a_moved_card_without_a_uuid_on_its_old_row_is_one_series(self, db):
        """The Clore rig's RTX 3080 on 17/11: the old row (no UUID, ends on the move's day) and the
        moved copy (UUID known, starts that day) are one card: one series, one name, one power
        line, and the totals don't change."""
        dev = device(db, "1x NVIDIA GeForce RTX 3080", cards=1)
        (old,) = cards_of(db, dev)
        old.removed_on = YESTERDAY - timedelta(days=1)
        new = DeviceGpu(device_id=dev.id, slot=0, uuid="GPU-3080", installed_on=old.removed_on,
                        purchase_price_usd=D(0))
        db.add(new)
        db.flush()
        card_asset(db, new, "after the move")
        for i, mining in enumerate(("1", "2", "3", "4")):
            pnl(db, dev, YESTERDAY - timedelta(days=3 - i), mining=mining)
        v = home.view(db, "gpu", 7, NOW)
        assert [s["key"] for s in v["series"]] == ["card:GPU-3080"]
        assert v["series"][0]["name"].startswith("RTX 3080 1x")
        assert "#" not in v["series"][0]["name"]
        assert v["period_totals"] == {"card:GPU-3080": D("10")}
        assert [c["key"] for c in v["power"]["cards"]] == ["card:GPU-3080"]
        everything = home.all_time(db, "gpu", NOW)
        assert [i["key"] for i in everything["items"]] == ["card:GPU-3080"]
        assert everything["items"][0]["net"] == everything["totals"]["net"] == D("10")

    def test_days_before_the_first_card_row_go_to_that_card(self, db):
        """The panel records a card from the first reading it sees: the machine's earlier days are
        that card's, not a line named after the machine."""
        dev = device(db, "Rig-early")
        card = DeviceGpu(device_id=dev.id, slot=0, installed_on=YESTERDAY,
                         purchase_price_usd=D(0))
        db.add(card)
        db.flush()
        pnl(db, dev, YESTERDAY - timedelta(days=2), mining="5")
        pnl(db, dev, YESTERDAY, mining="1")
        v = home.view(db, "gpu", 7, NOW)
        key = home._card_ident(card)
        assert [s["key"] for s in v["series"]] == [key]
        assert values_on(v, YESTERDAY - timedelta(days=2)) == {key: D("5")}
        assert v["period_totals"] == {key: D("6")}
        everything = home.all_time(db, "gpu", NOW)
        assert [(i["key"], i["days"], i["net"]) for i in everything["items"]] == [(key, 2, D("6"))]
        # partner money is untouched: such a day still goes to the machine
        early = list(db.scalars(select(DailyDevicePnl).where(
            DailyDevicePnl.device_id == dev.id, DailyDevicePnl.day < YESTERDAY)))
        assert list(distribution.weights_by_row(db, early).values()) == [{"device": D(1)}]

    def test_two_different_cards_in_one_slot_stay_apart(self, db):
        """A card replaced by another of the same model on the same day is two cards when their
        UUIDs differ."""
        dev = device(db, "Rig-swap", cards=1)
        (old,) = cards_of(db, dev)
        old.uuid, old.removed_on = "GPU-A", YESTERDAY
        db.add(DeviceGpu(device_id=dev.id, slot=0, uuid="GPU-B", installed_on=YESTERDAY,
                         purchase_price_usd=D(0)))
        db.flush()
        idents = home.card_idents({dev.id: list(cards_of(db, dev))})
        assert sorted(idents.values()) == ["card:GPU-A", "card:GPU-B"]


class TestExpectedDay:
    def test_whole_day_at_the_current_pace(self, db, monkeypatch):
        """Rented: what reached the wallet over the last day (else the contract); mining: its
        measured earnings a day; nothing running: None."""
        from app.services import project

        rented, contract, mining, idle = (device(db, n) for n in ("R", "C", "M", "I"))
        figures = {
            rented.id: {"rental": {"received_per_day_usd": D("2.21"), "usd_per_day": D("2.80")}},
            contract.id: {"rental": {"received_per_day_usd": None, "usd_per_day": D("1.50")}},
            mining.id: {"rental": None, "mining_usd_per_day": D("0.40")},
            idle.id: {"rental": None, "mining_usd_per_day": None},
        }
        monkeypatch.setattr(project, "_rig_now", lambda _db, d: figures[d.id])
        assert home.view(db, "gpu", 7, NOW)["expected_day"] == D("4.11")
        assert home._expected_day({idle.id: figures[idle.id]}) is None

    def test_each_machine_part_for_the_devices_page(self, db, monkeypatch):
        """The same figure per machine, by device id; a machine with none is left out, and the
        parts add up to expected_day."""
        from app.services import project

        rented, contract, mining, idle = (device(db, n) for n in ("R", "C", "M", "I"))
        figures = {
            rented.id: {"rental": {"received_per_day_usd": D("2.21"), "usd_per_day": D("2.80")}},
            contract.id: {"rental": {"received_per_day_usd": None, "usd_per_day": D("1.50")}},
            mining.id: {"rental": None, "mining_usd_per_day": D("0.40")},
            idle.id: {"rental": None, "mining_usd_per_day": None},
        }
        monkeypatch.setattr(project, "_rig_now", lambda _db, d: figures[d.id])
        v = home.view(db, "gpu", 7, NOW)
        assert v["machine_per_day"] == {str(rented.id): D("2.21"), str(contract.id): D("1.50"),
                                        str(mining.id): D("0.40")}
        assert sum(v["machine_per_day"].values()) == v["expected_day"]
        # Net, as the chart shows days: income less a whole day at the current draw.
        assert v["expected_net_day"] == v["expected_day"] - v["expected_electricity_day"]
        assert v["expected_electricity_day"] >= 0


class TestSources:
    def test_rental_and_mining_per_card(self, db, monkeypatch):
        """Each card's average day from rental and from mining, and its share of hours rented and
        mining; the machine's income is split equally between its cards, the hours are shared."""
        from app.services import project

        rig = device(db, "Clore rig", cards=2)
        c0, c1 = cards_of(db, rig)
        pc = device(db, "PC", cards=1)
        (c2,) = cards_of(db, pc)
        for day, rented in ((YESTERDAY - timedelta(days=1), 12), (YESTERDAY, 18)):
            row = pnl(db, rig, day, rental="4", mining="1")
            row.rental_hours, row.mining_hours = D(rented), D(24 - rented)
            row2 = pnl(db, pc, day, mining="0.6")
            row2.mining_hours = D(24)
        db.flush()
        monkeypatch.setattr(project, "_rig_now", lambda _db, d: (
            {"rental": {"received_per_day_usd": D("4")}} if d.id == rig.id
            else {"rental": None, "state": "running", "mining_usd_per_day": D("0.6")}))
        v = home.view(db, "gpu", 7, NOW)
        src = v["sources"]
        assert (src["rental_usd"], src["mining_usd"]) == (D("8"), D("3.2"))
        by = {i["key"]: i for i in src["items"]}
        a = by[home._card_ident(c0)]
        assert (a["mode"], a["days"], a["rental_per_day"], a["mining_per_day"]) == (
            "rented", 2, D("2.00"), D("0.50"))
        assert (a["rental_pct"], a["mining_pct"]) == (D("62.5"), D("37.5"))
        assert by[home._card_ident(c1)]["rental_usd"] == D("4")
        p = by[home._card_ident(c2)]
        assert (p["mode"], p["mining_pct"], p["mining_per_day"], p["net_per_day"]) == (
            "mining", D("100.0"), D("0.60"), D("0.60"))


class TestModesAndEstimates:
    def test_machine_modes(self, db, monkeypatch):
        from app.services import project

        rented, mining, off = (device(db, n) for n in ("R", "M", "O"))
        figures = {rented.id: {"rental": {"usd_per_day": D("2")}, "state": "rented"},
                   mining.id: {"rental": None, "state": "running"},
                   off.id: {"rental": None, "state": "unknown"}}
        monkeypatch.setattr(project, "_rig_now", lambda _db, d: figures[d.id])
        modes = home.view(db, "gpu", 7, NOW)["machine_modes"]
        assert modes == {str(rented.id): "rented", str(mining.id): "mining", str(off.id): "stopped"}

    def test_asic_without_power_sensor_uses_its_rated_watts(self, db, monkeypatch):
        from app.services import machines

        ae = asic(db, "Miner 2")
        db.add(TelemetryReading(device_id=ae.id, gpu_index=-1,
                                measured_at=NOW - timedelta(minutes=1),
                                source=TelemetrySource.PLATFORM, gpu_temp_c=D("63")))
        db.flush()
        monkeypatch.setattr(machines, "rated_power", lambda _db, _id: 260)
        row = power_card(home.view(db, "asic", 7, NOW), f"device:{ae.id}")
        assert (row["watts"], row["estimated"], row["stopped_since"]) == (D(260), True, None)


class TestMovedToAnotherMachine:
    def test_a_card_moved_to_another_machine_is_one_power_line(self, db):
        """Taken from machine A and put in B: live on B, so A shows as itself, not as the card
        stopped a second time."""
        a, b = device(db, "Rig-A", cards=1), device(db, "Rig-B")
        (old,) = cards_of(db, a)
        old.uuid, old.removed_on = "GPU-MOVED", YESTERDAY
        moved = DeviceGpu(device_id=b.id, slot=0, uuid="GPU-MOVED", installed_on=YESTERDAY,
                          purchase_price_usd=D(0))
        db.add(moved)
        db.flush()
        readings(db, b, 0, NOW - timedelta(minutes=1), 1, "200")
        v = home.view(db, "gpu", 7, NOW)
        keys = [c["key"] for c in v["power"]["cards"]]
        assert keys.count("card:GPU-MOVED") == 1
        assert power_card(v, "card:GPU-MOVED")["watts"] == D(200)
        assert f"device:{a.id}" in keys

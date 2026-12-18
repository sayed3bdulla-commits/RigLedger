"""The overview and earnings pages on a world with coins: the same figures whichever way they are
reached, and a number of queries that doesn't grow with the days.

Two partners (Amal 600, Badr 400) own a rig rented on Clore (4.50 USD a day) and a miner paid
10 PRL a day by the pool, booked at 1.00 USD; PRL is worth 0.60 now. November is paid to Amal, and
a real electricity bill covers November. "Now" is 10 December 2026, 12:00 Bahrain."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from decimal import Decimal as D

import pytest
from sqlalchemy import event, select

from app.api.dashboard import _json
from app.core.money import ZERO
from app.models import Asset, ElectricityTariff, FxRate, Partner, PartnerAllocation, RevenueRecord
from app.models.common import (
    AssetKind,
    DistributionNature,
    OwnershipMethod,
    PlatformRole,
    RevenueNature,
    RevenueSource,
    RevenueStream,
)
from app.services import (
    accounting,
    coin_value,
    distribution,
    dues,
    earnings_page,
    electricity,
    electricity_bill,
    imports,
    memo,
    overview,
    ownership,
    project,
    wallet_shares,
)
from tests.test_accounting import CTX, revenue
from tests.test_overview_page import NOW, TODAY, at, days_from, link, rig, working
from tests.test_overview_page import frozen as frozen  # noqa: PLC0414 - a fixture

pytestmark = pytest.mark.integration


def coin_world(db, first: date):
    db.add(ElectricityTariff(effective_from=date(2026, 1, 1), usd_per_kwh=D("0.10")))
    booked = FxRate(base="PRL", quote="USD", rate=D("1.00"), source="test",
                    as_of=at(first) - timedelta(days=1))
    db.add(booked)
    db.flush()
    clore, miner = rig(db, "Clore rig", "RTX 3090"), rig(db, "Miner", "RTX 3060")
    link(db, clore, "clore", PlatformRole.RENTAL, first)
    link(db, miner, "kryptex", PlatformRole.MINING, first, coin="prl")
    pool = imports.platform_id_for(db, "kryptex")
    for day in days_from(first):
        working(db, clore, at(day, 1), 2, 300, every=30)
        working(db, miner, at(day, 1), 2, 200, every=30)
        if day == TODAY:
            continue
        end = at(day, 11)
        revenue(db, clore, stream=RevenueStream.RENTAL, gross="4.50", start=end, end=end,
                usd_net_amount=D("4.50"))
        db.add(RevenueRecord(
            platform_id=pool, source_record_id=f"kryptex:1:reward:{day.isoformat()}",
            device_id=miner.id, stream=RevenueStream.MINING, nature=RevenueNature.ACTUAL,
            source=RevenueSource.PLATFORM_REPORTED, period_start=at(day),
            period_end=at(day + timedelta(days=1)), currency="PRL", gross_amount=D(10),
            fee_amount=D(0), net_amount=D(10), fx_rate_id=booked.id, usd_net_amount=D(10)))
    db.flush()
    main = project.save_project(
        db, CTX, None, "Main",
        [{"name": "Amal", "amount_usd": "600"}, {"name": "Badr", "amount_usd": "400"}],
        [clore.id, miner.id], [])
    distribution.recompute_range(db, CTX, first, TODAY, NOW)
    amal, badr = (db.scalars(select(Partner).where(Partner.name == n)).one()
                  for n in ("Amal", "Badr"))
    electricity_bill.enter(db, CTX, main, date(2026, 11, 1), date(2026, 11, 30), D("40"), "USD",
                           [amal.id, badr.id])
    dues.pay_month(db, CTX, "gpu", amal.id, "2026-11")
    db.add(FxRate(base="PRL", quote="USD", rate=D("0.60"), source="test",
                  as_of=NOW - timedelta(hours=1)))
    db.flush()
    return amal


def counted(db, call):
    """(result, statements run)."""
    count = [0]

    def bump(*_args):
        count[0] += 1

    conn = db.connection()
    event.listen(conn, "before_cursor_execute", bump)
    try:
        got = call()
    finally:
        event.remove(conn, "before_cursor_execute", bump)
    return got, count[0]


def pages(db, amal):
    from app.models import User

    me = User(username="amal", partner_id=amal.id)
    return _json({"overview": overview.overview(db, "gpu", me, NOW),
                  "earnings": earnings_page.earnings(db, "gpu", "all", NOW)})


def one_query_per_day(db, mined=False, by_day=False):  # noqa: C901
    """`wallet_shares.arrivals` as it was before its reads were batched (cut 1)."""
    device_assets, card_assets = distribution._asset_maps(db)  # noqa: SLF001
    projects = dict(db.execute(select(Asset.id, Asset.project_id)).all())
    day_of = accounting.day_reader(db)
    weights: dict[tuple[int, date], dict[str, Decimal]] = {}
    owners: dict[tuple[date, int], dict[int, Decimal]] = {}
    units: dict = defaultdict(Decimal)
    book: dict = defaultdict(Decimal)
    shares: dict[tuple[int, date], list[tuple[int, Decimal]]] = {}
    records = (wallet_shares.coin_records(db) if mined
               else [(r, False) for r in wallet_shares._clore_records(db)])  # noqa: SLF001
    for rec, reward in records:
        # A day's reward runs from its midnight to the next: it belongs to the day it starts.
        day = wallet_shares.arrival_day(rec, reward, day_of)
        tail = (day,) if by_day else ()
        nobody = (None, None, rec.currency, *tail)
        usd = rec.usd_net_amount or ZERO
        if rec.device_id is None:
            units[nobody] += rec.net_amount
            book[nobody] += usd
            continue
        # A rental of a whole computer whose cards were split into machines of their own is
        # shared between them by weight, as the books share it (services/card_machines.py).
        machines = [(rec.device_id, Decimal(1))]
        if not reward:
            machines = wallet_shares._shared(db, rec.device_id, day, shares)  # noqa: SLF001
        given = ZERO
        for device_id, share in machines:
            key = (device_id, day)
            if key not in weights:
                weights[key] = distribution._device_weights(  # noqa: SLF001
                    db, device_id, day, device_assets, card_assets)
            split = weights[key]
            total = sum(split.values(), ZERO)
            for target, weight in split.items():
                if target == "device" or not total:
                    continue
                asset_id = int(target.split(":")[1])
                if (day, asset_id) not in owners:
                    owners[(day, asset_id)] = {
                        a.partner_id: a.percent for a in db.scalars(select(PartnerAllocation).where(
                            PartnerAllocation.day == day, PartnerAllocation.asset_id == asset_id,
                            PartnerAllocation.nature == DistributionNature.REALIZED))
                    }
                for partner_id, percent in owners[(day, asset_id)].items():
                    part = share * weight / total * percent / 100
                    theirs = (partner_id, projects.get(asset_id), rec.currency, *tail)
                    units[theirs] += rec.net_amount * part
                    book[theirs] += usd * part
                    given += part
        if given < Decimal("0.999999"):  # a day not divided yet, or a part nobody owns
            units[nobody] += rec.net_amount * (1 - given)
            book[nobody] += usd * (1 - given)
    return units, book


def test_the_world_has_coins_a_paid_month_and_a_bill(db, frozen):
    coin_world(db, date(2026, 10, 25))
    assert coin_value.price_changes(db)  # PRL fell after it was booked
    lines = dues.partner_months(db, "gpu")
    assert any(m["status"] == "paid" for months in lines.values() for m in months.values())
    assert electricity_bill.listing(db, [p.id for p in project.active_projects(db, "gpu")])


def test_cut_1_arrivals_read_once_give_the_same_split(db, frozen):
    coin_world(db, date(2026, 10, 25))
    for mined in (False, True):
        for by_day in (False, True):
            assert wallet_shares.arrivals(db, mined, by_day) == one_query_per_day(
                db, mined, by_day), (mined, by_day)
    # Both answers of price_changes come from one pass, whichever is asked first.
    first = (coin_value.price_changes(db, by_month=True), coin_value.price_changes(db))
    db.info.pop(coin_value.CACHE)
    second = (coin_value.price_changes(db), coin_value.price_changes(db, by_month=True))
    assert first == (second[1], second[0])
    totals: dict = {}
    for (pid, project_id, _month), value in first[0].items():
        totals[(pid, project_id)] = totals.get((pid, project_id), D(0)) + value
    assert totals == first[1]


def test_cut_2_the_from_the_start_part_is_shared_between_periods(db, frozen, monkeypatch):
    """The same statements as each period reckoning everything itself."""
    coin_world(db, date(2026, 10, 25))
    periods = [(date(2026, 12, 1), TODAY), (date(2026, 11, 1), date(2026, 11, 30)),
               (date(2026, 10, 25), TODAY), (date(2026, 10, 1), TODAY)]
    shared = [_json(project.partners_statement(db, "gpu", *p)) for p in periods]
    monkeypatch.setattr(memo, "ENABLED", False)
    real = memo.remember

    def nothing_counted_before(db, key, make):
        # "books_from" far back: no period is the whole history, each reckons its own figures.
        return date.min if key == "books_from" else real(db, key, make)

    monkeypatch.setattr(memo, "remember", nothing_counted_before)
    alone = [_json(project.partners_statement(db, "gpu", *p)) for p in periods]
    assert shared == alone
    assert shared[0]["totals"]["revenue"] != shared[2]["totals"]["revenue"]  # a month isn't all


def test_cut_3_the_earnings_page_shows_the_electricity_pages_figures(db, frozen):
    coin_world(db, date(2026, 10, 25))
    got = earnings_page.earnings(db, "gpu", 30, NOW)["electricity"]
    page = electricity.overview(db, "gpu", 1, {})
    assert (got["month_kwh"], got["month_cost"], got["bill_due"]) == (
        page["month"]["kwh"], page["month"]["cost_usd"], page["bill_due_usd"])
    assert got["bill_due"] != 0  # the bill's gap and the panel's figure, less nothing paid


def test_cut_4_lookups_read_once_change_nothing(db, frozen, monkeypatch):
    amal = coin_world(db, date(2026, 10, 25))
    remembered = pages(db, amal)
    monkeypatch.setattr(memo, "ENABLED", False)
    assert pages(db, amal) == remembered


def test_cut_4_a_change_is_seen_at_once(db, frozen):
    """What is remembered goes when anything is written, and isn't used with changes pending."""
    coin_world(db, date(2026, 10, 25))
    main = project.active_projects(db, "gpu")[0]
    spare = rig(db, "Spare", "RTX 3070")
    asset = ownership.create_asset(db, CTX, kind=AssetKind.DEVICE, name="spare",
                                   ownership_method=OwnershipMethod.FIXED_PERCENT,
                                   device_id=spare.id)
    before = distribution.project_asset_ids(db, main.id)
    assert asset.id not in before
    asset.project_id = main.id  # not flushed yet
    assert distribution.project_asset_ids(db, main.id) == before | {asset.id}
    db.flush()
    assert distribution.project_asset_ids(db, main.id) == before | {asset.id}


@pytest.mark.parametrize("first", [date(2026, 10, 25), date(2026, 9, 10)])
def test_queries_do_not_grow_with_the_days(db, frozen, first):
    amal = coin_world(db, first)
    from app.models import User

    me = User(username="amal", partner_id=amal.id)
    _, over = counted(db, lambda: overview.overview(db, "gpu", me, NOW))
    _, earn = counted(db, lambda: earnings_page.earnings(db, "gpu", "all", NOW))
    # Measured on 2026-12-18: 98 and 41 for 47 days as for 92 (1,095 and 604 before, on a
    # world of 75 days); 113 and 42 with the side's own figures for the reconciliation, the
    # offline setting and the archived projects (R4).
    assert over <= 120 and earn <= 50, (over, earn)
    SPENT.setdefault("overview", set()).add(over)
    SPENT.setdefault("earnings", set()).add(earn)
    assert all(len(v) == 1 for v in SPENT.values()), SPENT


SPENT: dict[str, set[int]] = {}

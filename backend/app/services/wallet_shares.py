"""Whose money arrived in the Clore wallet.

Every increase in the wallet (and what it held at the first reading) is already in the books at its
dollar value then. Here the same amounts are split between partners by what each owned of the
earning machine on that day, in the coin that arrived and in those dollars. A withdrawal from Clore
takes nothing off anyone. The split is worked out from the ownership on record for that day each
time it's asked for, so giving a machine to another project from an earlier day moves it; only a
sale (wallet_sales.py) is stored. What's paid to a partner is recorded with the "paid" button on the
partners page, not here."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.models import Asset, DeviceGpu, Partner, PartnerAllocation, Platform, RevenueRecord
from app.models.common import DistributionNature, RevenueNature, RevenueSource, RevenueStream
from app.services import accounting, distribution
from app.services.sync import WALLET_OPENING

# (partner or None, project or None, currency)
Key = tuple[int | None, int | None, str]
COIN_PLACES = Decimal("0.00000001")
USD_PLACES = Decimal("0.0001")


def _clore_records(db: Session) -> list[RevenueRecord]:
    clore = select(Platform.id).where(Platform.code == "clore")
    return list(db.scalars(
        select(RevenueRecord).where(
            RevenueRecord.platform_id.in_(clore),
            RevenueRecord.stream == RevenueStream.RENTAL,
            RevenueRecord.nature == RevenueNature.ACTUAL,
            RevenueRecord.superseded_by_id.is_(None),  # excluded deposits aren't anyone's income
            or_(RevenueRecord.source_record_id.like("clore-wallet:%"),
                RevenueRecord.source_record_id.like(WALLET_OPENING + "%")),
        ).order_by(RevenueRecord.period_end)
    ))


def arrival_day(rec: RevenueRecord, reward: bool, day_of: Any) -> date:
    """The business day an amount counts on: a pool's daily reward on the day it starts, a wallet
    credit on the day it arrived."""
    return day_of(rec.period_start) if reward else day_of(rec.period_end)


def coin_records(db: Session) -> list[tuple[RevenueRecord, bool]]:
    """[(record, is a pool reward)]: every coin the business earned, as `arrivals` reads them."""
    return [(r, False) for r in _clore_records(db)] + [(r, True) for r in _mined_records(db)]


def _mined_records(db: Session) -> list[RevenueRecord]:
    """The coins the pool credited each day (Kryptex's daily reward: Pearl and the like), as the
    books count them; payouts only move them to the owner's wallet, so they are left out."""
    kryptex = select(Platform.id).where(Platform.code == "kryptex")
    return list(db.scalars(
        select(RevenueRecord).where(
            RevenueRecord.platform_id.in_(kryptex),
            RevenueRecord.stream == RevenueStream.MINING,
            RevenueRecord.nature == RevenueNature.ACTUAL,
            RevenueRecord.source == RevenueSource.PLATFORM_REPORTED,
            RevenueRecord.superseded_by_id.is_(None),
            RevenueRecord.currency != "USD",
        ).order_by(RevenueRecord.period_start)
    ))


def arrivals(db: Session, mined: bool = False, by_day: bool = False
             ) -> tuple[dict[Any, Decimal], dict[Any, Decimal]]:
    """Every amount that arrived, by (partner, project, coin): how many coins, and the dollars it
    was booked at. Partner None is a day not divided yet, or a part nobody owns. With `mined`,
    the coins mined on the pool too (the owner, 2026-12-02: Pearl counts with the Clore coins),
    each day's split by who owned the machine that day. With `by_day`, keyed by
    (partner, project, coin, day): the day the coins count on (services/coin_value.py)."""
    device_assets, card_assets = distribution._asset_maps(db)  # noqa: SLF001
    projects = dict(db.execute(select(Asset.id, Asset.project_id)).all())
    day_of = accounting.day_reader(db)
    weights: dict[tuple[int, date], dict[str, Decimal]] = {}
    units: dict[Key, Decimal] = defaultdict(Decimal)
    book: dict[Key, Decimal] = defaultdict(Decimal)
    shares: dict[tuple[int, date], list[tuple[int, Decimal]]] = {}
    records = coin_records(db) if mined else [(r, False) for r in _clore_records(db)]
    # A day's reward runs from its midnight to the next: it belongs to the day it starts.
    days = [arrival_day(rec, reward, day_of) for rec, reward in records]
    # Each machine's cards and each asset's owners on those days, read once for all of them (as
    # `distribution.weights_by_row` reads the cards), not once per machine-day.
    cards: dict[int, list[DeviceGpu]] = defaultdict(list)
    owners: dict[tuple[date, int], dict[int, Decimal]] = defaultdict(dict)
    if days:
        for card in db.scalars(select(DeviceGpu).order_by(DeviceGpu.id)):
            cards[card.device_id].append(card)
        for day, asset_id, partner_id, percent in db.execute(
                select(PartnerAllocation.day, PartnerAllocation.asset_id,
                       PartnerAllocation.partner_id, PartnerAllocation.percent).where(
                    PartnerAllocation.day >= min(days), PartnerAllocation.day <= max(days),
                    PartnerAllocation.nature == DistributionNature.REALIZED)
                .order_by(PartnerAllocation.id)):
            owners[(day, asset_id)][partner_id] = percent
    for (rec, reward), day in zip(records, days, strict=True):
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
            machines = _shared(db, rec.device_id, day, shares)
        given = ZERO
        for device_id, share in machines:
            key = (device_id, day)
            if key not in weights:
                weights[key] = distribution._weights_of(  # noqa: SLF001
                    device_id, [c.id for c in cards[device_id]
                                if (c.installed_on is None or c.installed_on <= day)
                                and (c.removed_on is None or c.removed_on > day)],
                    device_assets, card_assets)
            split = weights[key]
            total = sum(split.values(), ZERO)
            for target, weight in split.items():
                if target == "device" or not total:
                    continue
                asset_id = int(target.split(":")[1])
                for partner_id, percent in owners.get((day, asset_id), {}).items():
                    part = share * weight / total * percent / 100
                    theirs = (partner_id, projects.get(asset_id), rec.currency, *tail)
                    units[theirs] += rec.net_amount * part
                    book[theirs] += usd * part
                    given += part
        if given < Decimal("0.999999"):  # a day not divided yet, or a part nobody owns
            units[nobody] += rec.net_amount * (1 - given)
            book[nobody] += usd * (1 - given)
    return units, book


def _shared(db: Session, device_id: int, day: date,
            cache: dict[tuple[int, date], list[tuple[int, Decimal]]]
            ) -> list[tuple[int, Decimal]]:
    """[(machine, its part)] of a rental booked on `device_id`: the computer's machines by their
    rental weight, or the machine alone."""
    from app.models import Device
    from app.services import card_machines  # imports accounting, which this module imports

    if (device_id, day) not in cache:
        device = db.get(Device, device_id)
        group = card_machines.members(db, card_machines.host_of(db, device)) if device else []
        cache[(device_id, day)] = (
            [(m.id, card_machines.rental_share(db, m, day)) for m in group] if len(group) > 1
            else [(device_id, Decimal(1))])
    return cache[(device_id, day)]


def wallet_shares(db: Session, balances: dict[str, Decimal]) -> dict[str, Any]:
    """{partners: [{id, name, coins: {currency: amount}, usd}], received, held, withdrawn,
    unassigned}. `balances` is what the wallet holds now, to show what has left it."""
    units, book = arrivals(db)
    coins: dict[int, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    usd: dict[int, Decimal] = defaultdict(Decimal)
    received: dict[str, Decimal] = defaultdict(Decimal)
    unassigned: dict[str, Decimal] = defaultdict(Decimal)
    for (partner_id, project_id, currency), amount in units.items():
        received[currency] += amount
        if partner_id is None:
            unassigned[currency] += amount
        else:
            coins[partner_id][currency] += amount
            usd[partner_id] += book[(partner_id, project_id, currency)]
    names = dict(db.execute(select(Partner.id, Partner.name)).all())
    return {
        "partners": [
            {"id": pid, "name": names.get(pid, str(pid)),
             "coins": {c: v.quantize(COIN_PLACES) for c, v in sorted(coins[pid].items())},
             "usd": usd[pid].quantize(USD_PLACES)}
            for pid in sorted(coins)
        ],
        "received": {c: v.quantize(COIN_PLACES) for c, v in sorted(received.items())},
        "held": {c: balances.get(c, ZERO) for c in sorted(received)},
        # Received less what's still there. Money moved out the same quarter hour as a credit came
        # in hides that credit, so this can read a little low; it never moves anyone's share.
        "withdrawn": {c: max(v - balances.get(c, ZERO), ZERO).quantize(COIN_PLACES)
                      for c, v in sorted(received.items())},
        "unassigned": {c: v.quantize(COIN_PLACES) for c, v in sorted(unassigned.items())
                       if v.quantize(COIN_PLACES) != 0},
    }

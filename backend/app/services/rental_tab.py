"""What each Clore rental really received, for the rentals list (`GET /api/rentals`).

What reached the Clore wallet, net of Clore's fee, is the wallet increases the sync books per
machine (`clore-wallet:` revenue records; an excluded deposit is not counted). Clore has no
per-contract earnings, so a rental's received money is the increases booked for its machine inside
its window: from its start to its end (or now), plus GRACE for the reading that sees the last
payment. A credit two contracts of one machine could both claim (a second tenant on the same
machine) is split between them by their price, so nothing is counted twice. A rental entered with
its own revenue (by CSV) keeps that figure instead.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.models import Rental, RevenueRecord
from app.models.common import RentalStatus, RevenueNature
from app.services import project

CREDIT_PREFIX = "clore-wallet:"
GRACE = timedelta(minutes=20)  # the wallet is read every 15 minutes


# ---------------------------------------------------------------- helpers


def _wallet_credits(db: Session, device_ids: set[int] | None = None) -> list[RevenueRecord]:
    """The wallet increases booked per machine (not the opening balance), excluded ones left out."""
    query = select(RevenueRecord).where(
        RevenueRecord.source_record_id.like(CREDIT_PREFIX + "%"),
        RevenueRecord.superseded_by_id.is_(None),
    )
    if device_ids is not None:
        query = query.where(RevenueRecord.device_id.in_(device_ids or [-1]))
    return list(db.scalars(query.order_by(RevenueRecord.period_end, RevenueRecord.id)))


def _end(r: Rental, now: datetime) -> datetime:
    return r.ended_at if r.ended_at is not None else now


def _price_weight(db: Session, r: Rental) -> Decimal | None:
    """The contract's dollars a day, or None when it has no dollar price."""
    usd = project.rental_money(db, r)["usd_per_day"]
    return usd if usd is not None and usd > 0 else None


def ran(r: Rental, now: datetime) -> bool:
    """A rental that ran at least a minute: the history hides the others; they take no credit."""
    return (_end(r, now) - r.started_at) >= timedelta(minutes=1)


def assign_credits(
    db: Session, rentals: list[Rental], credits: list[RevenueRecord], now: datetime
) -> dict[int, list[tuple[RevenueRecord, Decimal]]]:
    """{rental id: [(credit, the part of it that is this rental's)]}. A credit belongs to the
    rentals of its machine whose window holds it; inside a contract beats the grace after one.
    Shared between contracts by their dollar price, or equally when one of them has none. A
    rental that never ran (under a minute) takes nothing."""
    by_device: dict[int, list[Rental]] = defaultdict(list)
    for r in rentals:
        if r.device_id is not None and r.status is not RentalStatus.CANCELLED and ran(r, now):
            by_device[r.device_id].append(r)
    weights: dict[int, Decimal | None] = {}
    out: dict[int, list[tuple[RevenueRecord, Decimal]]] = defaultdict(list)
    for c in credits:
        mine = by_device.get(c.device_id or -1, [])
        at = c.period_end
        inside = [r for r in mine if r.started_at < at <= _end(r, now)]
        if not inside:
            inside = [r for r in mine
                      if r.ended_at is not None and r.ended_at < at <= r.ended_at + GRACE]
        if not inside:
            continue
        if len(inside) == 1:
            out[inside[0].id].append((c, Decimal(1)))
            continue
        for r in inside:
            if r.id not in weights:
                weights[r.id] = _price_weight(db, r)
        priced = {r.id: weights[r.id] for r in inside}
        if any(w is None for w in priced.values()):
            priced = dict.fromkeys(priced, Decimal(1))
        total = sum((w for w in priced.values() if w is not None), ZERO)
        for r in inside:
            out[r.id].append((c, (priced[r.id] or ZERO) / total))
    return out


def _linked_actual(db: Session, rental_ids: list[int]) -> dict[int, Decimal]:
    """Revenue entered against a rental itself (by hand or from a CSV)."""
    rows = db.execute(
        select(RevenueRecord.rental_id, func.sum(RevenueRecord.usd_net_amount))
        .where(RevenueRecord.rental_id.in_(rental_ids or [-1]),
               RevenueRecord.nature == RevenueNature.ACTUAL,
               RevenueRecord.superseded_by_id.is_(None))
        .group_by(RevenueRecord.rental_id)
    ).all()
    return {rid: total for rid, total in rows if total is not None}


def received_by_rental(db: Session, rentals: list[Rental], now: datetime) -> dict[int, Decimal]:
    """What really reached the wallet for each rental, net of Clore's fee (see the module doc).
    Every rental of the same machines takes part, so a shared credit is never counted twice."""
    devices = {r.device_id for r in rentals if r.device_id is not None}
    all_rentals = list(db.scalars(select(Rental).where(Rental.device_id.in_(devices or [-1]))))
    parts = assign_credits(db, all_rentals, _wallet_credits(db, devices), now)
    linked = _linked_actual(db, [r.id for r in rentals])
    out: dict[int, Decimal] = {}
    for r in rentals:
        if r.id in linked:
            out[r.id] = linked[r.id]
        elif r.device_id is not None:
            mine = parts.get(r.id, [])
            out[r.id] = sum(((c.usd_net_amount or ZERO) * share for c, share in mine), ZERO)
    return out


# ---------------------------------------------------------------- cards


# ---------------------------------------------------------------- machines


# ---------------------------------------------------------------- the view



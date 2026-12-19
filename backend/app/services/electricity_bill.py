"""The real electricity bill per project (the owner's rules of 2026-11-27).

- The owner enters a project's bill for a period (from-to), in USD or the local currency (LOCAL),
  which is turned into USD at its stored rate at the end of the period's last day, as a partner's
  own price is (`partner_price.amount_in_usd`), and fixed when entered.
- The gap is the bill in USD less the panel's electricity cost for the project over the period:
  the project's part of each device-day's real `electricity_cost` (`project._money_flow`), the
  figure the bill table's «التكلفة» adds up. It is reckoned when the period's last day is
  distributed, so it follows the panel's figure if that day is recomputed: the period always costs
  the bill.
- It is split across the partners ticked on the bill by their share of the project when it was
  entered, renormalised among them, at storage precision with the largest remainder
  (`distribution._split`). A positive gap is charged to them, a negative one credited.
- It lands in `distribution.distribute_day` on the period's last day: on each ticked partner's
  realized (and estimated) allocation of the project's pool asset, in their electricity and net,
  and in `electricity_bill_usd` so every view can say how much of it is the bill. So the partners
  page, the partner card, the reports, the dues and the bill table all read the same rows, and a
  recompute rewrites it like any other day.
- Two bills of one project never overlap. A bill is voided with a reason, never deleted; both are
  audited.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.core.timeutil import utcnow
from app.models import (
    Asset,
    Contribution,
    ElectricityBill,
    ElectricityBillPartner,
    Partner,
    PartnerAllocation,
    Project,
)
from app.models.common import AssetKind, DistributionNature
from app.services import accounting, audit, local_currency, ownership, partner_price
from app.services.accounting import STORE_QUANTUM
from app.services.audit import AuditContext

CURRENCIES = ("USD", local_currency.LOCAL)
PERCENT_QUANTUM = Decimal("0.000001")


class BillError(ValueError):
    pass


def pool_asset(db: Session, project_id: int) -> Asset | None:
    """The project's pool: where its contributions sit, and where a bill's gap lands."""
    return db.scalars(select(Asset).where(
        Asset.kind == AssetKind.SHARED_POOL, Asset.project_id == project_id,
        Asset.archived_at.is_(None)).order_by(Asset.id).limit(1)).first()


def project_percents(db: Session, project_id: int) -> dict[int, Decimal]:
    """Each partner's share of the project, as the partners page shows it."""
    from app.services import project  # imports this module

    totals = project._totals(db, project_id)  # noqa: SLF001
    return ownership._stored_percentages(totals) if totals else {}  # noqa: SLF001


def panel_usd(db: Session, project_id: int, first: date, last: date) -> Decimal:
    """The panel's electricity cost for the project over [first, last]: «التكلفة» before a bill."""
    from app.services import distribution, project  # imports this module

    assets = distribution.project_asset_ids(db, project_id)
    return project._money_flow(db, project_id, assets, first, last)["electricity"]  # noqa: SLF001


def _renormalised(percents: dict[int, Decimal]) -> dict[int, Decimal]:
    """The ticked partners' shares of the project as shares of 100 among them."""
    weights = percents if sum(percents.values(), ZERO) > 0 else dict.fromkeys(percents, Decimal(1))
    return ownership._stored_percentages(weights)  # noqa: SLF001


def split(gap: Decimal, percents: dict[int, Decimal]) -> dict[int, Decimal]:
    from app.services import distribution  # imports this module

    return distribution._split(gap, _renormalised(percents))  # noqa: SLF001


def _in_usd(db: Session, day: date, amount: Decimal, currency: str) -> Decimal:
    if currency not in CURRENCIES:
        raise BillError("the currency is USD or the local currency")
    if currency == local_currency.LOCAL:  # a local amount is to its currency's decimals
        local = local_currency.current(db)
        if amount != amount.quantize(Decimal(1).scaleb(-local.decimals)):
            raise BillError(f"{local.code} has {local.decimals} decimal places")
    got = partner_price.amount_in_usd(db, day, amount, currency)
    if got is None:
        raise BillError("no rate is stored for the local currency, so a bill in it can't be "
                        "turned into USD")
    return got.quantize(STORE_QUANTUM)


def _check(db: Session, project: Project, first: date, last: date, amount: Decimal,
           partner_ids: list[int], bill_id: int | None = None) -> dict[int, Decimal]:
    """The ticked partners' shares of the project; BillError when the bill can't be taken."""
    if last < first:
        raise BillError("the period ends before it starts")
    if last > accounting.business_today(db):
        raise BillError("the period ends after today")
    if amount is None or amount <= 0:
        raise BillError("the bill is more than zero")
    if not partner_ids:
        raise BillError("tick at least one partner")
    percents = project_percents(db, project.id)
    if any(pid not in percents for pid in partner_ids):
        raise BillError("a ticked partner has no part in this project")
    if pool_asset(db, project.id) is None:
        raise BillError("this project has no partners yet")
    overlap = select(ElectricityBill.id).where(
        ElectricityBill.project_id == project.id, ElectricityBill.voided_at.is_(None),
        ElectricityBill.period_start <= last, ElectricityBill.period_end >= first)
    if bill_id is not None:
        overlap = overlap.where(ElectricityBill.id != bill_id)
    if db.scalar(overlap.limit(1)) is not None:
        raise BillError("another bill of this project covers part of that period")
    return {pid: percents[pid] for pid in dict.fromkeys(partner_ids)}


def preview(db: Session, project: Project, first: date, last: date, amount: Decimal,
            currency: str, partner_ids: list[int]) -> dict[str, Any]:
    """What saving it would do: the panel's figure, the bill in USD, the gap, each share."""
    currency = local_currency.normalize(currency)
    percents = _check(db, project, first, last, amount, partner_ids)
    bill_usd = _in_usd(db, last, amount, currency)
    panel = panel_usd(db, project.id, first, last)
    gap = bill_usd - panel
    shares = _renormalised(percents)
    parts = split(gap, percents)
    names = dict(db.execute(select(Partner.id, Partner.name).where(
        Partner.id.in_(list(percents)))).all())
    joined = joined_on(db, project.id)
    return {"project_id": project.id, "period_start": first, "period_end": last,
            "amount": amount, "currency": currency, "bill_usd": bill_usd, "panel_usd": panel,
            "gap_usd": gap,
            "partners": [{"partner_id": pid, "name": names.get(pid), "percent": shares[pid],
                          "gap_usd": parts[pid],
                          # put money in only after the period: likely not theirs to share
                          "joined_after": joined.get(pid) is not None and joined[pid] > last}
                         for pid in percents]}


def joined_on(db: Session, project_id: int) -> dict[int, date]:
    """{partner: the day of their first contribution to the project}."""
    return dict(db.execute(
        select(Contribution.partner_id, func.min(Contribution.contributed_on))
        .join(Asset, Asset.id == Contribution.asset_id)
        .where(Asset.project_id == project_id).group_by(Contribution.partner_id)).all())


def ends_after(db: Session, first: date, last: date) -> list[date]:
    """The last days, after `last`, of the live bills whose period overlaps [first, last]: a
    recompute of the range moves their panel figure, so their gap must be landed again."""
    return list(db.scalars(select(ElectricityBill.period_end).distinct().where(
        ElectricityBill.voided_at.is_(None), ElectricityBill.period_start <= last,
        ElectricityBill.period_end >= first, ElectricityBill.period_end > last)
        .order_by(ElectricityBill.period_end)))


def redistribute(db: Session, day: date) -> None:
    """That day's partner allocations rewritten (the gap lands, or leaves, on it)."""
    from app.services import distribution  # imports this module

    config = accounting.make_day_context(db, day).config
    distribution.distribute_day(db, day, config.loss_policy)


def enter(db: Session, ctx: AuditContext, project: Project, first: date, last: date,
          amount: Decimal, currency: str, partner_ids: list[int]) -> ElectricityBill:
    currency = local_currency.normalize(currency)
    # Two bills of one project entered at the same moment wait for each other, so the overlap
    # check sees the first.
    db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    percents = _check(db, project, first, last, amount, partner_ids)
    row = ElectricityBill(project_id=project.id, period_start=first, period_end=last,
                          amount=amount, currency=currency,
                          amount_usd=_in_usd(db, last, amount, currency), created_by=ctx.user_id)
    db.add(row)
    db.flush()
    for pid, percent in percents.items():
        db.add(ElectricityBillPartner(bill_id=row.id, partner_id=pid, percent=percent))
    db.flush()
    audit.record(db, ctx, "create", "electricity_bill", row.id, None,
                 {**audit.snapshot(row),
                  "partners": {str(pid): str(p) for pid, p in percents.items()}})
    redistribute(db, last)
    return row


def void(db: Session, ctx: AuditContext, row: ElectricityBill, reason: str) -> ElectricityBill:
    if row.voided_at is not None:
        raise BillError("already voided")
    if not (reason or "").strip():
        raise BillError("a reason is required")
    row.voided_at, row.void_reason = utcnow(), reason.strip()
    db.flush()
    audit.record(db, ctx, "void", "electricity_bill", row.id, None,
                 {"void_reason": row.void_reason})
    redistribute(db, row.period_end)
    return row


def _partners(db: Session, bill_ids: list[int]) -> dict[int, dict[int, Decimal]]:
    out: dict[int, dict[int, Decimal]] = {}
    for r in db.scalars(select(ElectricityBillPartner).where(
            ElectricityBillPartner.bill_id.in_(bill_ids or [-1]))
            .order_by(ElectricityBillPartner.id)):
        out.setdefault(r.bill_id, {})[r.partner_id] = r.percent
    return out


def parts_on(db: Session, day: date) -> list[tuple[int, int, Decimal, Decimal]]:
    """(pool asset, partner, their part of the gap, their share of the project) for every live
    bill whose period ends on `day`; `distribution.distribute_day` lands them."""
    bills = db.scalars(select(ElectricityBill).where(
        ElectricityBill.period_end == day, ElectricityBill.voided_at.is_(None))
        .order_by(ElectricityBill.id)).all()
    if not bills:
        return []
    ticked = _partners(db, [b.id for b in bills])
    out = []
    for bill in bills:
        pool = pool_asset(db, bill.project_id)
        percents = ticked.get(bill.id, {})
        if pool is None or not percents:
            continue
        gap = bill.amount_usd - panel_usd(db, bill.project_id, bill.period_start, bill.period_end)
        for pid, part in split(gap, percents).items():
            if part:
                out.append((pool.id, pid, part, percents[pid]))
    return out


def gap_usd(db: Session, assets: set[int], first: date | None = None, last: date | None = None,
            ) -> Decimal:
    """The bills' gap as it landed on these assets (a project's) over [first, last]."""
    query = select(func.coalesce(func.sum(PartnerAllocation.electricity_bill_usd), ZERO)).where(
        PartnerAllocation.asset_id.in_(assets or [-1]),
        PartnerAllocation.nature == DistributionNature.REALIZED)
    if first is not None:
        query = query.where(PartnerAllocation.day >= first)
    if last is not None:
        query = query.where(PartnerAllocation.day <= last)
    return db.scalar(query)


def by_partner(db: Session, assets: set[int], first: date | None = None,
               last: date | None = None) -> dict[int, Decimal]:
    """{partner: their part of the bills' gap} on these assets over [first, last]."""
    query = select(PartnerAllocation.partner_id,
                   func.sum(PartnerAllocation.electricity_bill_usd)).where(
        PartnerAllocation.asset_id.in_(assets or [-1]),
        PartnerAllocation.nature == DistributionNature.REALIZED,
        PartnerAllocation.electricity_bill_usd != 0).group_by(PartnerAllocation.partner_id)
    if first is not None:
        query = query.where(PartnerAllocation.day >= first)
    if last is not None:
        query = query.where(PartnerAllocation.day <= last)
    return dict(db.execute(query).all())


def listing(db: Session, project_ids: list[int]) -> list[dict[str, Any]]:
    """These projects' bills, newest period first, voided ones included. A live bill's gap is
    what landed on its partners, so it is the figure every other view shows."""
    bills = db.scalars(select(ElectricityBill).where(
        ElectricityBill.project_id.in_(project_ids or [-1]))
        .order_by(ElectricityBill.period_end.desc(), ElectricityBill.id.desc())).all()
    ticked = _partners(db, [b.id for b in bills])
    names = dict(db.execute(select(Partner.id, Partner.name)).all())
    projects = dict(db.execute(select(Project.id, Project.name)).all())
    out = []
    for bill in bills:
        pool = pool_asset(db, bill.project_id)
        # A live bill whose project lost its pool can't land: it says so rather than show 0.
        stranded = bill.voided_at is None and pool is None
        live = bill.voided_at is None and not stranded
        landed: dict[int, Decimal] = {}
        if live and pool is not None:
            landed = by_partner(db, {pool.id}, bill.period_end, bill.period_end)
        gap = sum(landed.values(), ZERO) if live else None
        shares = _renormalised(ticked.get(bill.id, {})) if ticked.get(bill.id) else {}
        out.append({
            "id": bill.id, "project_id": bill.project_id, "project": projects.get(bill.project_id),
            "period_start": bill.period_start, "period_end": bill.period_end,
            "amount": bill.amount, "currency": bill.currency, "amount_usd": bill.amount_usd,
            "gap_usd": gap, "panel_usd": None if gap is None else bill.amount_usd - gap,
            "created_at": bill.created_at, "voided_at": bill.voided_at,
            "void_reason": bill.void_reason, "not_landed": stranded,
            "partners": [{"partner_id": pid, "name": names.get(pid), "percent": shares.get(pid),
                          "gap_usd": landed.get(pid, ZERO) if live else None}
                         for pid in ticked.get(bill.id, {})],
        })
    return out

"""Each partner's own electricity price per kWh (the owner's rules of 2026-11-27).

- A price is for one project of theirs, or for all their projects (`project_id` None). Rows are
  versioned by `effective_from`. For a partner, a project and a day, the row in force is their
  latest one on or before that day among that project's rows and the "all" rows, by
  (effective_from, id): the last one the owner set wins. So "all" set today overrides earlier
  per-project prices from today, and a project set after it overrides "all" for that project only.
- A row with no amount: on an "all" row, the panel's tariff. On a project row, the panel's tariff
  when `use_tariff` is set; otherwise the project has no own price any more, so the "all" price in
  force applies (else the tariff).
- A card asset in no project uses only the "all" rows.
- It is set from the business day it is entered; past days do not move. Setting the same scope
  again on the same day replaces that row, which then comes last (a new id).
- A BHD price is turned into USD with the panel's stored BHD rate at the end of that business day
  (the rate the electricity page uses); a day before any stored rate uses the earliest one.
- `distribution.distribute_day` charges a priced partner their equal part of the kWh at this
  price.
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.core.timeutil import accounting_day_bounds, utcnow
from app.models import (
    Asset,
    Contribution,
    FxRate,
    OwnershipShare,
    PartnerAllocation,
    PartnerElectricityPrice,
    Project,
)
from app.models.common import DistributionNature
from app.services import accounting, audit
from app.services import settings as cfg_service
from app.services.audit import AuditContext

log = logging.getLogger(__name__)

CURRENCIES = ("USD", "BHD")
Source = Literal["own", "all", "tariff"]
# What a change asks for: a price, the panel's tariff, or (a project) the price for all projects.
Mode = Literal["price", "tariff", "follow_all"]


class PriceError(ValueError):
    pass


def _newest_first(query: Select) -> Select:
    """The last one set first: by day, then by when it was written."""
    return query.order_by(PartnerElectricityPrice.effective_from.desc(),
                          PartnerElectricityPrice.id.desc())


def _latest(db: Session, partner_id: int, day: date, *where: Any) -> PartnerElectricityPrice | None:
    return db.scalars(_newest_first(select(PartnerElectricityPrice).where(
        PartnerElectricityPrice.partner_id == partner_id,
        PartnerElectricityPrice.effective_from <= day, *where)).limit(1)).first()


def row_on(db: Session, partner_id: int, day: date, project_id: int | None = None
           ) -> PartnerElectricityPrice | None:
    """Their latest row on or before `day` that reaches this project (its own rows and the "all"
    ones); with no project, their latest "all" row."""
    if project_id is None:
        return _latest(db, partner_id, day, PartnerElectricityPrice.project_id.is_(None))
    return _latest(db, partner_id, day, or_(PartnerElectricityPrice.project_id == project_id,
                                            PartnerElectricityPrice.project_id.is_(None)))


def applies_on(db: Session, partner_id: int, day: date, project_id: int | None = None
               ) -> tuple[PartnerElectricityPrice | None, Source]:
    """The row whose price is in force for this project on `day`, and where it comes from: the
    project's own price, their price for all projects, or (no row) the panel's tariff."""
    row = row_on(db, partner_id, day, project_id)
    if row is not None and row.project_id is not None:
        if row.use_tariff:
            return None, "tariff"
        if row.amount is not None:
            return row, "own"
        row = row_on(db, partner_id, day)  # no own price for the project any more: "all" applies
    if row is None or row.amount is None:
        return None, "tariff"
    return row, "all"


def price_on(db: Session, partner_id: int, day: date, project_id: int | None = None
             ) -> tuple[Decimal, str] | None:
    """(amount, currency) in force on `day` for this project (None: in no project, so only the
    "all" price counts); None: they pay the panel's tariff."""
    row = applies_on(db, partner_id, day, project_id)[0]
    return None if row is None or row.amount is None else (row.amount, row.currency)


def _earliest_bhd(db: Session) -> FxRate | None:
    return db.scalars(select(FxRate).where(FxRate.base == "BHD", FxRate.quote == "USD")
                      .order_by(FxRate.as_of).limit(1)).first()


def amount_in_usd(db: Session, day: date, amount: Decimal, currency: str) -> Decimal | None:
    """An amount in USD at the stored BHD rate at the end of business day `day` (the rate the
    electricity page uses); a day before any stored rate uses the earliest. None: no BHD rate is
    stored at all. Also turns a real electricity bill into USD (`electricity_bill`)."""
    if currency == "USD":
        return amount
    config = cfg_service.accounting_config(db, utcnow())
    end = accounting_day_bounds(day, config.timezone, config.day_start_hour)[1]
    got = cfg_service.to_usd(db, amount, currency, end)
    if got is not None:
        return got[0]
    earliest = _earliest_bhd(db)
    return None if earliest is None else amount * earliest.rate


def in_usd(db: Session, partner_id: int, day: date, amount: Decimal, currency: str
           ) -> Decimal | None:
    """A price per kWh in USD on `day`; None when a BHD price finds no rate at all (logged)."""
    got = amount_in_usd(db, day, amount, currency)
    if got is None:
        log.warning("partner %s has a BHD electricity price but no BHD rate is stored; %s is "
                    "charged at the tariff", partner_id, day.isoformat())
    return got


def usd_per_kwh_on(db: Session, partner_id: int, day: date, project_id: int | None = None
                   ) -> Decimal | None:
    """Their price on `day` for this project in USD per kWh; None when they have none (or a BHD
    price finds no rate at all, which is logged: they then pay the tariff rather than a guess)."""
    price = price_on(db, partner_id, day, project_id)
    return None if price is None else in_usd(db, partner_id, day, *price)


def partner_project_ids(db: Session, partner_id: int) -> set[int]:
    """The projects this partner has a part in: money put into, or a share of, one of its assets.

    Deliberately wider than the card's list (`partner_card`: this side's active projects), which is
    a subset of it, so a chip on the card is never refused. A price set through the API on an
    archived or other-side project shows on that card only in the history."""
    paid = select(Asset.project_id).join(Contribution, Contribution.asset_id == Asset.id).where(
        Contribution.partner_id == partner_id, Asset.project_id.is_not(None))
    owns = select(Asset.project_id).join(OwnershipShare, OwnershipShare.asset_id == Asset.id).where(
        OwnershipShare.partner_id == partner_id, Asset.project_id.is_not(None))
    return set(db.scalars(paid.union(owns)))


def _audit_value(row: PartnerElectricityPrice | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"amount": None if row.amount is None else str(row.amount),
            "currency": row.currency, "from": row.effective_from.isoformat(),
            "project_id": row.project_id, "use_tariff": row.use_tariff}


def _in_force(db: Session, partner_id: int, today: date, project_id: int | None, mode: Mode,
              amount: Decimal | None = None, currency: str = "USD") -> bool:
    """Today already says this for that scope, so a row would change nothing.

    - A price: for a project, its own price is this one; for all, every project of theirs and the
      cards in no project follow an "all" price that is this one.
    - The tariff: the scope (every target of it, for all) pays the tariff.
    - Following all (a project): what applies to it is the "all" price in force, not its own."""
    targets = [project_id] if project_id is not None else [
        None, *sorted(partner_project_ids(db, partner_id))]
    for target in targets:
        row, source = applies_on(db, partner_id, today, target)
        if mode == "tariff":
            ok = source == "tariff"
        elif mode == "follow_all":
            ok = source != "own" and row is applies_on(db, partner_id, today)[0]
        else:
            ok = (row is not None and source == ("all" if project_id is None else "own")
                  and (row.amount, row.currency) == (amount, currency))
        if not ok:
            return False
    return True


def _write(db: Session, ctx: AuditContext, partner_id: int, project_id: int | None, mode: Mode,
           amount: Decimal | None, currency: str) -> None:
    """Today's row of this scope replaced by a new one (so it comes last), then today recomputed.
    No row is kept when today already says it without one (back to the tariff with no price
    before, say)."""
    from app.services import distribution  # imports this module

    today = accounting.business_today(db)
    before = _latest(db, partner_id, today, PartnerElectricityPrice.project_id.is_(None)
                     if project_id is None else PartnerElectricityPrice.project_id == project_id)
    if before is not None and before.effective_from == today:
        db.delete(before)
        db.flush()
    # The tariff for all is an "all" row with no amount; for a project, a `use_tariff` row.
    use_tariff = mode == "tariff" and project_id is not None
    if not _in_force(db, partner_id, today, project_id, mode, amount, currency):
        db.add(PartnerElectricityPrice(partner_id=partner_id, project_id=project_id,
                                       effective_from=today, amount=amount, currency=currency,
                                       use_tariff=use_tariff, created_by=ctx.user_id))
        db.flush()
    audit.record(db, ctx, "update", "partner", partner_id,
                 {"electricity_price": _audit_value(before)},
                 {"electricity_price": {"amount": None if amount is None else str(amount),
                                        "currency": currency, "from": today.isoformat(),
                                        "project_id": project_id, "use_tariff": use_tariff}})
    distribution.recompute_range(db, ctx, today, today)


def _check_project(db: Session, partner_id: int, project_id: int | None) -> None:
    if project_id is not None and project_id not in partner_project_ids(db, partner_id):
        raise PriceError("this partner has no part in that project")


def _change(db: Session, ctx: AuditContext, partner_id: int, project_id: int | None, mode: Mode,
            amount: Decimal | None = None, currency: str = "USD") -> None:
    _check_project(db, partner_id, project_id)
    if not _in_force(db, partner_id, accounting.business_today(db), project_id, mode, amount,
                     currency):
        _write(db, ctx, partner_id, project_id, mode, amount, currency)


def set_price(db: Session, ctx: AuditContext, partner_id: int, amount: Decimal, currency: str,
              project_id: int | None = None) -> PartnerElectricityPrice:
    """Their price per kWh from today's business day, for one project of theirs or (None) all of
    them, and today recomputed with it."""
    if currency not in CURRENCIES:
        raise PriceError("the currency is USD or BHD")
    if amount is None or amount < 0:
        raise PriceError("the price is zero or more")
    _check_project(db, partner_id, project_id)
    if currency == "BHD" and _earliest_bhd(db) is None:
        raise PriceError("no BHD rate is stored, so a BHD price can't be turned into USD")
    _change(db, ctx, partner_id, project_id, "price", amount, currency)
    current = applies_on(db, partner_id, accounting.business_today(db), project_id)[0]
    assert current is not None
    return current


def set_tariff(db: Session, ctx: AuditContext, partner_id: int, project_id: int | None = None
               ) -> None:
    """The panel's tariff from today: for one project of theirs (even while a price for all is
    set), or (None) for all of them. Nothing to do when that is already so."""
    _change(db, ctx, partner_id, project_id, "tariff")


def follow_all(db: Session, ctx: AuditContext, partner_id: int, project_id: int | None) -> None:
    """From today the project pays their price for all projects (else the tariff), whatever it
    had of its own. Nothing to do when that is already so."""
    if project_id is None:
        raise PriceError("following the price for all projects is for one project")
    _change(db, ctx, partner_id, project_id, "follow_all")


def clear_price(db: Session, ctx: AuditContext, partner_id: int, project_id: int | None = None
                ) -> None:
    """A price with no amount, as before the modes: a project follows their price for all
    projects; all of them go back to the panel's tariff."""
    if project_id is None:
        set_tariff(db, ctx, partner_id)
    else:
        follow_all(db, ctx, partner_id, project_id)


def history(db: Session, partner_id: int) -> list[dict[str, Any]]:
    """Their price changes, the last one set first, with the project each is for (None: all their
    projects). With no amount: the panel's tariff on an "all" row or a `use_tariff` row, else
    (a project) back to the price for all projects."""
    names = dict(db.execute(select(Project.id, Project.name)).all())
    return [{"effective_from": r.effective_from, "amount": r.amount, "currency": r.currency,
             "project_id": r.project_id, "project": names.get(r.project_id),
             "use_tariff": r.use_tariff}
            for r in db.scalars(_newest_first(select(PartnerElectricityPrice).where(
                PartnerElectricityPrice.partner_id == partner_id)))]


def saved_usd(db: Session, partner_id: int, asset_ids: set[int] | None = None) -> Decimal:
    """What they would have paid at the real tariff minus what their own price charged them,
    over their priced days (on these assets). It is in no panel total. Their part of a real
    bill's gap (inside `electricity_usd`) is no saving or cost of their price, so it is left out."""
    query = select(func.coalesce(func.sum(
        PartnerAllocation.electricity_tariff_usd - PartnerAllocation.electricity_usd
        + PartnerAllocation.electricity_bill_usd), ZERO)).where(
        PartnerAllocation.partner_id == partner_id,
        PartnerAllocation.nature == DistributionNature.REALIZED,
        PartnerAllocation.electricity_tariff_usd.is_not(None))
    if asset_ids is not None:
        query = query.where(PartnerAllocation.asset_id.in_(asset_ids or [-1]))
    return db.scalar(query)

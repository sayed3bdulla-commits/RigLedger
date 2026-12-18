"""The partner card: one partner on one side of the panel, at a glance.

Totals, recovery and the per-project rows come from `project.partners_statement` over the whole
history (the partners page's "all" period), so every figure is the one that page and the reports
show, by construction. The rest is theirs alone: their last 30 days, their electricity price (for
all their projects, and what applies in each) and its history, and their last payments.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.core.timeutil import utcnow
from app.models import (
    DailyDevicePnl,
    Partner,
    PartnerAllocation,
    PartnerElectricityPrice,
    PartnerTransaction,
    Project,
)
from app.models.common import DistributionNature
from app.services import accounting, distribution, dues, partner_price, project
from app.services import settings as cfg_service

DAILY_DAYS = 30
LAST_PAYMENTS = 5
# "estimated" (in revenue and net) and "estimated_owed" (in owed): the mining estimated from an
# entered hashrate, labelled «منها تقديري». "electricity_bill" (in electricity and net) and
# "electricity_bill_owed" (in owed): their part of a real electricity bill's gap, labelled
# «تشمل فرق فاتورة الكهرباء».
TOTAL_KEYS = ("contributed", "revenue", "fees", "electricity", "expenses", "net", "paid", "owed",
              "price_diff", "estimated", "estimated_owed", "electricity_bill",
              "electricity_bill_owed")


def _first_day(db: Session, today: date) -> date:
    """The start of the books, as `reports.resolve_period(..., "all", ...)` finds it."""
    return db.scalar(select(func.min(DailyDevicePnl.day))) or today


def _side_assets(db: Session, kind: str) -> set[int]:
    """The assets of this side's projects whose money the statement counts (archived ones too)."""
    ids: set[int] = set()
    for p in project.book_projects(db, kind):
        ids |= distribution.project_asset_ids(db, p.id)
    return ids


def _daily(db: Session, partner_id: int, assets: set[int], today: date) -> list[dict[str, Any]]:
    first = today - timedelta(days=DAILY_DAYS - 1)
    nets = dict(db.execute(
        select(PartnerAllocation.day, func.sum(PartnerAllocation.net_usd)).where(
            PartnerAllocation.partner_id == partner_id,
            PartnerAllocation.asset_id.in_(assets or [-1]),
            PartnerAllocation.nature == DistributionNature.REALIZED,
            PartnerAllocation.day >= first, PartnerAllocation.day <= today)
        .group_by(PartnerAllocation.day)).all())
    return [{"day": first + timedelta(days=i), "net": nets.get(first + timedelta(days=i), ZERO)}
            for i in range(DAILY_DAYS)]


def _price(db: Session, partner_id: int, row: PartnerElectricityPrice | None, today: date
           ) -> dict[str, Any] | None:
    if row is None or row.amount is None:
        return None
    return {"amount": row.amount, "currency": row.currency,
            "usd_per_kwh": partner_price.in_usd(db, partner_id, today, row.amount, row.currency),
            "since": row.effective_from}


def _electricity(db: Session, partner_id: int, kind: str, assets: set[int],
                 projects: list[dict[str, Any]], today: date) -> dict[str, Any]:
    """Their price for all projects, and for each project on this side what applies today and
    where it comes from: its own price, the price for all, or the panel's tariff."""
    per_project = []
    for p in projects:
        row, source = partner_price.applies_on(db, partner_id, today, p["id"])
        per_project.append({"id": p["id"], "name": p["name"],
                            "price": _price(db, partner_id, row, today), "applies": source})
    tariff = cfg_service.tariff_on(db, today, kind)
    bhd = cfg_service.fx_rate_at(db, "BHD", "USD", utcnow())
    return {"price": _price(db, partner_id, partner_price.row_on(db, partner_id, today), today),
            "projects": per_project,
            "tariff_usd_per_kwh": tariff.usd_per_kwh if tariff else None,
            "bhd_usd": bhd.rate if bhd else None,
            "history": partner_price.history(db, partner_id),
            "saved_usd": partner_price.saved_usd(db, partner_id, assets)}


def _payments(db: Session, partner_id: int, kind: str) -> list[dict[str, Any]]:
    """Their last payments on this side (or naming no project), newest first, as the operations
    list shows them."""
    side = select(Project.id).where(Project.kind == kind)
    names = dict(db.execute(select(Project.id, Project.name)).all())
    rows = db.scalars(select(PartnerTransaction).where(
        PartnerTransaction.partner_id == partner_id, PartnerTransaction.voided_at.is_(None),
        or_(PartnerTransaction.project_id.is_(None), PartnerTransaction.project_id.in_(side)),
    ).order_by(PartnerTransaction.occurred_on.desc(), PartnerTransaction.id.desc())
        .limit(LAST_PAYMENTS))
    return [{"id": t.id, "occurred_on": t.occurred_on, "amount_usd": t.amount_usd,
             "kind": t.kind.value, "project": names.get(t.project_id)} for t in rows]


def card(db: Session, partner_id: int, kind: str) -> dict[str, Any]:
    """Everything the card shows. LookupError when there is no such partner."""
    partner = db.get(Partner, partner_id)
    if partner is None:
        raise LookupError("partner_not_found")
    today = accounting.business_today(db)
    statement = project.partners_statement(db, kind, _first_day(db, today), today)
    row = next((r for r in statement["partners"] if r["id"] == partner_id), None)
    projects = []
    for share in row["projects"] if row else []:
        projects.append({
            "id": share["id"], "name": share["name"], "contributed": share["contributed"],
            "percent": share["percent"], "net": share["total_net"], "owed": share["owed"],
            "estimated_owed": share["estimated_owed"],
            "electricity_bill": share["electricity_bill_owed"]})
    assets = _side_assets(db, kind)
    return {
        "id": partner.id, "name": partner.name, "code": partner.code,
        "totals": {k: row[k] if row else ZERO for k in TOTAL_KEYS},
        "recovery": row["recovery"] if row else project._recovery(  # noqa: SLF001
            ZERO, ZERO, ZERO, 0),
        "daily": _daily(db, partner_id, assets, today),
        "projects": projects,
        "electricity": _electricity(db, partner_id, kind, assets, projects, today),
        "payments": _payments(db, partner_id, kind),
        # Under «المستحق الآن» (all time): the ended months still open, each paid on its own.
        "open_months": dues.open_months(dues.partner_months(db, kind, today).get(partner_id, {})),
    }


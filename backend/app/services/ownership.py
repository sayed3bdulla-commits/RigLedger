"""Partners, ownable assets, contributions and ownership versions (GPU.md §3).

Ownership is per asset. A version is a full set of partner percentages for one asset from
`effective_from` on; it must sum to exactly 100. Two methods:
  - fixed_percent: percentages agreed by the partners, entered as-is;
  - contribution: snapshot of contributions to that asset as of `effective_from`
    (partner % = contribution / total contributions to the asset × 100).
Contributions are append-only; a correction is a new row referencing the corrected one.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO, allocate, percentages_from_contributions, to_decimal
from app.models import Asset, Contribution, Device, DeviceGpu, OwnershipShare, Partner
from app.models.common import AssetKind, OwnershipMethod
from app.services import audit
from app.services.audit import AuditContext

PERCENT_QUANTUM = Decimal("0.000001")  # NUMERIC(9,6)
HUNDRED = Decimal(100)


class OwnershipError(ValueError):
    """A request that would make ownership data inconsistent."""


# ---------------------------------------------------------------- partners


def create_partner(db: Session, ctx: AuditContext, *, code: str, name: str,
                   notes: str | None = None) -> Partner:
    code = code.strip().upper()
    if db.scalar(select(func.count()).select_from(Partner).where(Partner.code == code)):
        raise OwnershipError("partner code already exists")
    partner = Partner(code=code, name=name.strip(), notes=notes)
    db.add(partner)
    db.flush()
    audit.record(db, ctx, "create", "partner", partner.id, None, audit.snapshot(partner))
    return partner


def update_partner(db: Session, ctx: AuditContext, partner: Partner, **fields) -> Partner:
    before = audit.snapshot(partner)
    for key in ("name", "notes", "is_active"):
        if key in fields:
            setattr(partner, key, fields[key].strip() if key == "name" else fields[key])
    db.flush()
    old, new = audit.diff(before, audit.snapshot(partner))
    if new:
        audit.record(db, ctx, "update", "partner", partner.id, old, new)
    return partner


# ---------------------------------------------------------------- assets


def create_asset(db: Session, ctx: AuditContext, *, kind: AssetKind, name: str,
                 ownership_method: OwnershipMethod, device_id: int | None = None,
                 device_gpu_id: int | None = None, notes: str | None = None) -> Asset:
    if kind is AssetKind.DEVICE:
        if device_id is None or db.get(Device, device_id) is None:
            raise OwnershipError("device asset needs an existing device")
        device_gpu_id = None
    elif kind is AssetKind.GPU_CARD:
        if device_gpu_id is None or db.get(DeviceGpu, device_gpu_id) is None:
            raise OwnershipError("gpu_card asset needs an existing card")
        device_id = None  # the card's device is known through device_gpus
    else:
        device_id = device_gpu_id = None
    target = Asset.device_id == device_id if device_id else Asset.device_gpu_id == device_gpu_id
    taken = db.scalar(select(func.count()).select_from(Asset).where(target))
    if (device_id or device_gpu_id) and taken:
        raise OwnershipError("this device/card already has an asset")
    asset = Asset(kind=kind, name=name.strip(), ownership_method=ownership_method,
                  device_id=device_id, device_gpu_id=device_gpu_id, notes=notes)
    db.add(asset)
    db.flush()
    audit.record(db, ctx, "create", "asset", asset.id, None, audit.snapshot(asset))
    return asset


# ---------------------------------------------------------------- contributions


def add_contribution(db: Session, ctx: AuditContext, *, partner_id: int, asset_id: int,
                     amount_usd: Decimal, contributed_on: date, description: str | None = None,
                     corrects_id: int | None = None) -> Contribution:
    amount = to_decimal(amount_usd)
    if db.get(Partner, partner_id) is None or db.get(Asset, asset_id) is None:
        raise OwnershipError("partner or asset not found")
    if amount == 0:
        raise OwnershipError("amount must not be zero")
    if corrects_id is not None:
        original = db.get(Contribution, corrects_id)
        if original is None or original.corrects_id is not None:
            raise OwnershipError("a correction must reference an original contribution")
        if (original.partner_id, original.asset_id) != (partner_id, asset_id):
            raise OwnershipError("a correction must use the same partner and asset")
        already = db.scalar(select(func.coalesce(func.sum(Contribution.amount_usd), 0))
                            .where(Contribution.corrects_id == corrects_id))
        if original.amount_usd + already + amount < 0:
            raise OwnershipError("correction would make the contribution negative")
    elif amount < 0:
        raise OwnershipError("negative amounts are only allowed as corrections")
    row = Contribution(partner_id=partner_id, asset_id=asset_id, amount_usd=amount,
                       contributed_on=contributed_on, description=description,
                       corrects_id=corrects_id, created_by=ctx.user_id)
    db.add(row)
    db.flush()
    audit.record(db, ctx, "create", "contribution", row.id, None, audit.snapshot(row))
    return row


def contribution_totals(db: Session, asset_id: int, as_of: date) -> dict[int, Decimal]:
    """Net contribution per partner to an asset up to and including `as_of`."""
    rows = db.execute(
        select(Contribution.partner_id, func.sum(Contribution.amount_usd))
        .where(Contribution.asset_id == asset_id, Contribution.contributed_on <= as_of)
        .group_by(Contribution.partner_id)
        .order_by(Contribution.partner_id)
    ).all()
    return {pid: total for pid, total in rows if total > 0}


def contribution_percentages(db: Session, asset_id: int, as_of: date) -> dict[int, Decimal]:
    """Exact percentages (not rounded) — for display/preview."""
    totals = contribution_totals(db, asset_id, as_of)
    return percentages_from_contributions(totals) if totals else {}


# ---------------------------------------------------------------- ownership versions


def _stored_percentages(weights: dict[int, Decimal]) -> dict[int, Decimal]:
    """Percentages at the column's 6-decimal precision that still sum to exactly 100."""
    return allocate(HUNDRED, weights, quantum=PERCENT_QUANTUM)


def set_ownership(db: Session, ctx: AuditContext, *, asset_id: int, effective_from: date,
                  method: OwnershipMethod, shares: dict[int, Decimal] | None = None,
                  reason: str | None = None) -> list[OwnershipShare]:
    asset = db.get(Asset, asset_id)
    if asset is None:
        raise OwnershipError("asset not found")
    if method is OwnershipMethod.CONTRIBUTION:
        totals = contribution_totals(db, asset_id, effective_from)
        if not totals:
            raise OwnershipError("no contributions to this asset on or before that date")
        percents = _stored_percentages(totals)
    else:
        if not shares:
            raise OwnershipError("fixed ownership needs partner percentages")
        percents = {int(k): to_decimal(v) for k, v in shares.items()}
        if any(p < 0 or p > HUNDRED for p in percents.values()):
            raise OwnershipError("each percentage must be between 0 and 100")
        if any(p != p.quantize(PERCENT_QUANTUM) for p in percents.values()):
            raise OwnershipError("percentages allow at most 6 decimal places")
        if sum(percents.values(), ZERO) != HUNDRED:
            raise OwnershipError("percentages must add up to exactly 100")
    unknown = [pid for pid in percents if db.get(Partner, pid) is None]
    if unknown:
        raise OwnershipError(f"unknown partner ids: {unknown}")
    exists = db.scalar(select(func.count()).select_from(OwnershipShare).where(
        OwnershipShare.asset_id == asset_id, OwnershipShare.effective_from == effective_from))
    if exists:
        raise OwnershipError("a version already starts on that date; choose another date")

    rows = [OwnershipShare(asset_id=asset_id, partner_id=pid, percent=pct,
                           effective_from=effective_from, method=method, reason=reason,
                           created_by=ctx.user_id)
            for pid, pct in percents.items() if pct > 0]
    db.add_all(rows)
    db.flush()
    previous = ownership_on(db, asset_id, effective_from, before=True)
    audit.record(db, ctx, "set_ownership", "asset", asset_id,
                 {"shares": {s.partner_id: s.percent for s in previous}} if previous else None,
                 {"effective_from": effective_from, "method": method,
                  "shares": {r.partner_id: r.percent for r in rows}})
    return rows


def ownership_on(db: Session, asset_id: int, day: date, *, before: bool = False
                 ) -> list[OwnershipShare]:
    """Shares of the version in force on `day` (or strictly before it with before=True)."""
    col = OwnershipShare.effective_from
    cond = (col < day) if before else (col <= day)
    start = db.scalar(select(func.max(OwnershipShare.effective_from))
                      .where(OwnershipShare.asset_id == asset_id, cond))
    if start is None:
        return []
    return list(db.scalars(select(OwnershipShare).where(
        OwnershipShare.asset_id == asset_id, OwnershipShare.effective_from == start
    ).order_by(OwnershipShare.partner_id)))


def ownership_versions(db: Session, asset_id: int) -> list[tuple[date, list[OwnershipShare]]]:
    grouped: dict[date, list[OwnershipShare]] = defaultdict(list)
    for s in db.scalars(select(OwnershipShare).where(OwnershipShare.asset_id == asset_id)
                        .order_by(OwnershipShare.effective_from.desc(), OwnershipShare.partner_id)):
        grouped[s.effective_from].append(s)
    return list(grouped.items())

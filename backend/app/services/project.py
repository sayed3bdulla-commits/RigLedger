"""The simple view of the business: projects, their money, and each partner's share in them.

A project is one partnership. Its partners enter how much each put in, their percentages follow,
and every device or card in the project gets them automatically. A partner can be in several
projects at different percentages. Ownership per asset still exists underneath
(services/ownership.py): assets someone configured by hand are never touched, only the ones marked
as managed here.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Any, Literal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.core.timeutil import utcnow
from app.models import (
    Asset,
    Contribution,
    DailyDevicePnl,
    Device,
    DeviceGpu,
    DevicePlatformLink,
    DeviceStatusSnapshot,
    ElectricityPayment,
    Expense,
    GpuModel,
    OwnershipShare,
    Partner,
    PartnerAllocation,
    PartnerTransaction,
    Project,
    Rental,
    RevenueRecord,
    TelemetryReading,
    WalletSalePart,
)
from app.models.common import (
    AssetKind,
    DeviceType,
    DistributionNature,
    ExpenseAllocation,
    ExpenseCategory,
    OperatingState,
    OwnershipMethod,
    PlatformRole,
    RentalStatus,
    RevenueNature,
    RevenueSource,
    RevenueStream,
)
from app.services import (
    accounting,
    audit,
    coin_value,
    distribution,
    earnings,
    electricity_bill,
    memo,
    ownership,
    reports,
)
from app.services import devices as device_service
from app.services import settings as cfg_service
from app.services.audit import AuditContext
from app.services.dashboard import STALE_AFTER

MANAGED = distribution.MANAGED
MANAGED_LEGACY = distribution.MANAGED_LEGACY
MANAGED_NOTES = distribution.MANAGED_NOTES
FROM_THE_START = date(2000, 1, 1)  # the first split covers everything earned before it was entered
TELEMETRY_FRESH = timedelta(minutes=5)
FLOW_KEYS = (
    "rental",
    "mining",
    "mining_unconfirmed",
    "mining_estimated",  # the part of mining_unconfirmed estimated from an entered hashrate
    "revenue",
    "fees",
    "electricity",
    "expenses",
    "net",
    "estimated_revenue",
    "kwh",
    "coin_change",  # how far the coins' price has moved the income (inside rental and mining)
)


class ProjectError(ValueError):
    pass


def _machines_now(db: Session, project_id: int
                  ) -> tuple[list[int], set[int], set[int], set[int]]:
    """(its cards, the machines they sit in, its whole machines, machines moved to it by date)
    that the project has now. One moved to another project from a date stays in this one's
    figures for the days before, but is no longer listed as one of its machines."""
    held = db.scalars(
        select(Asset).where(Asset.project_id == project_id, Asset.archived_at.is_(None))
    ).all()
    card_ids = sorted(
        a.device_gpu_id for a in held if a.device_gpu_id is not None
        and db.scalar(select(DeviceGpu.removed_on).where(DeviceGpu.id == a.device_gpu_id)) is None
    )
    now_here = set(db.scalars(
        select(DeviceGpu.device_id).where(DeviceGpu.id.in_(card_ids or [-1]))))
    whole_here = {a.device_id for a in held if a.device_id is not None
                  and _current_project(db, a.device_id) == project_id}
    moved_here = {d for d in now_here
                  if _current_project(db, d) == project_id and _moved_by_date(db, d)}
    return card_ids, now_here, whole_here, moved_here


def machines_now(db: Session, project_id: int) -> set[int]:
    """The machines a project holds today, as its page lists them."""
    _cards, now_here, whole_here, _moved = _machines_now(db, project_id)
    return now_here | whole_here


def active_projects(db: Session, kind: str | None = None) -> list[Project]:
    query = select(Project).where(Project.archived_at.is_(None)).order_by(Project.id)
    return list(db.scalars(query.where(Project.kind == kind) if kind else query))


def _device_kind(device: Device) -> str:
    return "asic" if device.device_type is DeviceType.ASIC else "gpu"


def _pool(db: Session, ctx: AuditContext, project: Project) -> Asset:
    """Holds the project's contributions and its shared expenses."""
    asset = db.scalars(
        select(Asset).where(Asset.kind == AssetKind.SHARED_POOL, Asset.project_id == project.id)
    ).first()
    if asset is None:
        asset = ownership.create_asset(
            db,
            ctx,
            kind=AssetKind.SHARED_POOL,
            name=project.name,
            ownership_method=OwnershipMethod.CONTRIBUTION,
            notes=MANAGED,
        )
        asset.project_id = project.id
    return asset


def _totals(db: Session, project_id: int) -> dict[int, Decimal]:
    return dict(memo.remember(db, ("contributions", project_id),
                              lambda: _read_totals(db, project_id)))


def _read_totals(db: Session, project_id: int) -> dict[int, Decimal]:
    rows = (
        db.execute(
            select(Contribution.partner_id, func.sum(Contribution.amount_usd))
            .join(Asset, Asset.id == Contribution.asset_id)
            .where(Asset.project_id == project_id)
            .group_by(Contribution.partner_id)
            .order_by(Contribution.partner_id)  # a fixed order: lists built from it don't shuffle
        )
        .all()
    )
    return {pid: total for pid, total in rows if total > 0}


def _apply_split(
    db: Session, ctx: AuditContext, asset: Asset, percents: dict[int, Decimal], day: date
) -> None:
    current = {s.partner_id: s.percent for s in ownership.ownership_on(db, asset.id, day)}
    if current == percents:
        return
    start = day if current else FROM_THE_START
    same_day = db.scalars(
        select(OwnershipShare.id).where(
            OwnershipShare.asset_id == asset.id, OwnershipShare.effective_from == start
        )
    ).all()
    if same_day:  # corrected on the day it was set: replace rather than stack versions
        db.execute(
            delete(PartnerAllocation).where(PartnerAllocation.ownership_share_id.in_(same_day))
        )
        db.execute(delete(OwnershipShare).where(OwnershipShare.id.in_(same_day)))
    ownership.set_ownership(
        db,
        ctx,
        asset_id=asset.id,
        effective_from=start,
        method=OwnershipMethod.FIXED_PERCENT,
        shares=percents,
        reason="Follows each partner's share of the project",
    )


def _device_asset(db: Session, ctx: AuditContext, device: Device) -> Asset | None:
    """The managed asset of a device, made when missing. None when set up by hand."""
    asset = db.scalars(select(Asset).where(Asset.device_id == device.id)).first()
    if asset is None:
        return ownership.create_asset(
            db,
            ctx,
            kind=AssetKind.DEVICE,
            name=device.name,
            ownership_method=OwnershipMethod.FIXED_PERCENT,
            device_id=device.id,
            notes=MANAGED,
        )
    return asset if asset.notes == MANAGED else None


def _card_projects(db: Session, project_ids: set[int], *where: Any) -> set[int]:
    """The projects of installed cards matching `where`."""
    return set(db.scalars(
        select(Asset.project_id)
        .join(DeviceGpu, DeviceGpu.id == Asset.device_gpu_id)
        .where(
            DeviceGpu.removed_on.is_(None),
            Asset.project_id.in_(project_ids),
            Asset.archived_at.is_(None),
            *where,
        )
    ))


def _machine_pick(db: Session, card: DeviceGpu, project_ids: set[int]) -> int | None:
    """What the card's machine says: its other cards of the same model are all in one project,
    else all its other cards are, else its latest card, else the machine as a whole, is in one."""
    others = (DeviceGpu.device_id == card.device_id, DeviceGpu.id != card.id)
    tries = [
        _card_projects(db, project_ids, *others, DeviceGpu.gpu_model_id == card.gpu_model_id),
        _card_projects(db, project_ids, *others),
    ]
    latest = db.scalar(
        select(Asset.project_id)
        .join(DeviceGpu, DeviceGpu.id == Asset.device_gpu_id)
        .where(DeviceGpu.device_id == card.device_id, DeviceGpu.id != card.id,
               Asset.project_id.in_(project_ids))
        .order_by(DeviceGpu.id.desc())
        .limit(1)
    )
    whole = latest if latest is not None else db.scalar(select(Asset.project_id).where(
        Asset.device_id == card.device_id, Asset.project_id.in_(project_ids),
        Asset.archived_at.is_(None)))
    tries.append({whole} if whole is not None else set())
    return next((found.pop() for found in tries if len(found) == 1), None)


def _named_for(db: Session, model_name: str, projects: list[Project]) -> set[int]:
    """The projects whose name has the model's name in it as whole words, ignoring case ("My RTX
    3060 rig", "rtx 3060"), unless it names a longer model starting with it ("RTX 3060 Ti rig")."""
    def has(name: str, text: str) -> bool:
        return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE) is not None

    longer = {n for n in db.scalars(select(GpuModel.model_name).distinct())
              if len(n) > len(model_name) and n.casefold().startswith(model_name.casefold())}
    return {p.id for p in projects
            if has(model_name, p.name) and not any(has(n, p.name) for n in longer)}


def _project_for_card(
    db: Session, card: DeviceGpu, projects: list[Project]
) -> int | Literal["new"] | None:
    """The project a new card goes to by its name, "new" when the owner made none for its model,
    or None for the owner to choose.

    1. The same physical card (its UUID) was in a project before: it moved or came back.
    2. Every other card of its model is in one project.
    3. One project's name has the model's name in it ("My RTX 5090 rig"), not a longer one's.
    4. Its model is in several projects: its machine breaks the tie, and nothing else does.
    5. No project has its model and no name matches: the project holding its machine whole when
       none of its other cards is in a different project, else a project made for it.
    A card whose model is unknown waits for the owner."""
    project_ids = {p.id for p in projects}
    if card.uuid:
        before = db.scalar(
            select(Asset.project_id)
            .join(DeviceGpu, DeviceGpu.id == Asset.device_gpu_id)
            .where(DeviceGpu.uuid == card.uuid, DeviceGpu.id != card.id,
                   Asset.project_id.in_(project_ids))
            .order_by(DeviceGpu.id.desc())
            .limit(1)
        )
        if before is not None:
            return before
    model = db.get(GpuModel, card.gpu_model_id) if card.gpu_model_id is not None else None
    if model is None:
        return None
    same_name = select(GpuModel.id).where(
        func.lower(GpuModel.model_name) == model.model_name.lower())
    holding = _card_projects(db, project_ids, DeviceGpu.id != card.id,
                             DeviceGpu.gpu_model_id.in_(same_name))
    if len(holding) == 1:
        return holding.pop()
    named = _named_for(db, model.model_name, projects)
    if len(named) == 1:
        return named.pop()
    if len(holding) > 1:
        pick = _machine_pick(db, card, project_ids)
        return pick if pick in holding else None
    if named:
        return None
    return _placed_whole(db, card, project_ids) or "new"


def _placed_whole(db: Session, card: DeviceGpu, project_ids: set[int]) -> int | None:
    """The project holding the card's machine whole, when no other card row of the machine, taken
    out ones included, was ever in a different project: the owner put the machine there. Its other
    cards already in that same project (the first reading's earlier cards went there too) don't
    change that. A machine moved by date keeps its whole-machine asset in the old project while
    its cards sit in the new one; even after those cards are taken out, a new card must not fall
    back to the old project's partners."""
    whole = db.scalar(select(Asset.project_id).where(
        Asset.device_id == card.device_id, Asset.project_id.in_(project_ids),
        Asset.archived_at.is_(None)))
    if whole is None:
        return None
    elsewhere = db.scalar(
        select(Asset.id)
        .join(DeviceGpu, DeviceGpu.id == Asset.device_gpu_id)
        .where(DeviceGpu.device_id == card.device_id, DeviceGpu.id != card.id,
               Asset.project_id.is_not(None), Asset.project_id != whole)
        .limit(1)
    )
    return None if elsewhere is not None else whole


def _model_project(db: Session, ctx: AuditContext, card: DeviceGpu) -> Project:
    """The project made for a card model no project has, named after it ("RTX 5090") and waiting
    for the owner to enter who paid what. Cards of that model found together share one."""
    name = db.get(GpuModel, card.gpu_model_id).model_name
    for found in db.scalars(select(Project).where(
        Project.archived_at.is_(None), Project.kind == "gpu",
        func.lower(Project.name) == name.lower(),
    ).order_by(Project.id)):
        if not _totals(db, found.id):
            return found
    made = Project(name=name, kind="gpu")
    db.add(made)
    db.flush()
    audit.record(db, ctx, "create", "project", made.id, None,
                 audit.snapshot(made) | {"why": "new card model"})
    return made


def _auto_assign_gpu_cards(db: Session, ctx: AuditContext,
                           projects: list[Project]) -> bool:
    """Give every installed card an asset, and a project when one answer is clear."""
    changed = False
    cards = db.scalars(
        select(DeviceGpu).join(Device, Device.id == DeviceGpu.device_id).where(
            DeviceGpu.removed_on.is_(None), Device.archived_at.is_(None),
            Device.device_type == DeviceType.GPU_RIG,
        ).order_by(DeviceGpu.id)
    ).all()
    for card in cards:
        asset = db.scalars(select(Asset).where(Asset.device_gpu_id == card.id)).first()
        if asset is None:
            asset = ownership.create_asset(
                db, ctx, kind=AssetKind.GPU_CARD, name=_card_name(db, card),
                ownership_method=OwnershipMethod.FIXED_PERCENT,
                device_gpu_id=card.id, notes=MANAGED,
            )
            changed = True
        # A legacy card (MANAGED_LEGACY) waits for the owner: it is never routed by itself.
        if asset.notes != MANAGED or asset.project_id is not None:
            continue
        target = _project_for_card(db, card, projects)
        if target is None:
            continue
        after: dict[str, Any] = {"assignment": "automatic_gpu_match"}
        if target == "new":
            target = _model_project(db, ctx, card).id
            after["why"] = "new card model"
        _clear_shares(db, asset)
        asset.project_id = target
        db.flush()  # the next card of its model sees where this one went
        audit.record(db, ctx, "update", "asset", asset.id,
                     {"project_id": None}, {"project_id": target, **after})
        changed = True
    return changed


def sync_ownership(db: Session, ctx: AuditContext, day: date | None = None) -> None:
    """Every project's assets follow its split, from the start the first time, then from `day`.
    No machine joins a project whole by itself: a graphics-card rig's cards go to projects by their
    model, and what no card or project holds waits unallocated until the owner places the rig.
    An ASIC machine is always the owner's choice: one machine's project says nothing about the
    next's."""
    day = day or accounting.business_today(db)
    _auto_assign_gpu_cards(db, ctx, active_projects(db, "gpu"))
    for project in active_projects(db):
        totals = _totals(db, project.id)
        if not totals:
            continue
        percents = ownership._stored_percentages(totals)  # noqa: SLF001
        for asset in db.scalars(
            select(Asset).where(
                Asset.project_id == project.id, Asset.notes.in_(MANAGED_NOTES),
                Asset.archived_at.is_(None),
            )
        ):
            _apply_split(db, ctx, asset, percents, day)
    db.flush()


def _partner_for(db: Session, ctx: AuditContext, row: dict[str, Any], name: str) -> Partner:
    """The same name is the same person across projects."""
    partner = db.get(Partner, row["partner_id"]) if row.get("partner_id") else None
    if partner is not None:
        if partner.name != name:
            ownership.update_partner(db, ctx, partner, name=name)
        return partner
    partner = db.scalars(
        select(Partner).where(func.lower(Partner.name) == name.lower()).order_by(Partner.id)
    ).first()
    if partner is not None:
        return partner
    count = db.scalar(select(func.count()).select_from(Partner))
    return ownership.create_partner(db, ctx, code=f"P{count + 1}", name=name)


def _set_contributions(
    db: Session, ctx: AuditContext, project: Project, rows: list[dict[str, Any]], on: date
) -> None:
    """Differences become new rows and reductions become corrections, so the history of who paid
    what stays intact. A partner left off the list has nothing in this project any more."""
    asset = _pool(db, ctx, project)
    wanted: dict[int, Decimal] = {}
    for row in rows:
        name, target = row["name"].strip(), Decimal(row["amount_usd"])
        if not name or target < 0:
            raise ProjectError("each partner needs a name and an amount of 0 or more")
        partner = _partner_for(db, ctx, row, name)
        wanted[partner.id] = wanted.get(partner.id, ZERO) + target
    if not any(v > 0 for v in wanted.values()):
        raise ProjectError("enter how much at least one partner paid")
    for partner_id in _totals(db, project.id):
        wanted.setdefault(partner_id, ZERO)
    for partner_id, target in wanted.items():
        have = db.scalar(
            select(func.coalesce(func.sum(Contribution.amount_usd), 0)).where(
                Contribution.partner_id == partner_id, Contribution.asset_id == asset.id
            )
        )
        change = target - have
        if change > 0:
            ownership.add_contribution(
                db,
                ctx,
                partner_id=partner_id,
                asset_id=asset.id,
                amount_usd=change,
                contributed_on=on,
            )
        elif change < 0:
            _reduce(db, ctx, partner_id, asset.id, -change, on)


def _reduce(
    db: Session, ctx: AuditContext, partner_id: int, asset_id: int, amount: Decimal, on: date
) -> None:
    originals = db.scalars(
        select(Contribution)
        .where(
            Contribution.partner_id == partner_id,
            Contribution.asset_id == asset_id,
            Contribution.corrects_id.is_(None),
        )
        .order_by(Contribution.id.desc())
    ).all()
    for original in originals:
        if amount <= 0:
            break
        corrected = db.scalar(
            select(func.coalesce(func.sum(Contribution.amount_usd), 0)).where(
                Contribution.corrects_id == original.id
            )
        )
        left = original.amount_usd + corrected
        take = min(left, amount)
        if take > 0:
            ownership.add_contribution(
                db,
                ctx,
                partner_id=partner_id,
                asset_id=asset_id,
                amount_usd=-take,
                contributed_on=on,
                corrects_id=original.id,
            )
            amount -= take


def _set_items(
    db: Session, ctx: AuditContext, project: Project, device_ids: list[int], card_ids: list[int]
) -> None:
    """What the project holds. A released device waits to be given to a project; a released card
    goes back to its device's owners."""
    for asset in db.scalars(
        select(Asset).where(Asset.project_id == project.id, Asset.notes.in_(MANAGED_NOTES))
    ):
        if asset.device_id is not None and asset.device_id not in device_ids:
            if _current_project(db, asset.device_id) in (project.id, None):
                asset.project_id = None
        elif asset.device_gpu_id is not None and asset.device_gpu_id not in card_ids:
            card = db.get(DeviceGpu, asset.device_gpu_id)
            if card is not None and card.removed_on is None:  # a card gone is this project's past
                asset.project_id, asset.archived_at = None, utcnow()
    for device_id in device_ids:
        device = db.get(Device, device_id)
        if device is None or device.archived_at is not None:
            raise ProjectError("device not found")
        if _device_kind(device) != project.kind:
            raise ProjectError(f"{device.name} belongs to the other section of the panel")
        if _current_project(db, device_id) == project.id and _moved_by_date(db, device_id):
            continue  # its cards are already here from the day it moved; its past stays put
        asset = _device_asset(db, ctx, device)
        if asset is None:
            raise ProjectError(f"{device.name} has a split set by hand on the partners page")
        _join(db, asset, project)
    for card_id in card_ids:
        card = db.get(DeviceGpu, card_id)
        if card is None or card.removed_on is not None:
            raise ProjectError("card not found")
        asset = db.scalars(select(Asset).where(Asset.device_gpu_id == card_id)).first()
        if asset is None:
            asset = ownership.create_asset(
                db,
                ctx,
                kind=AssetKind.GPU_CARD,
                name=_card_name(db, card),
                ownership_method=OwnershipMethod.FIXED_PERCENT,
                device_gpu_id=card_id,
                notes=MANAGED,
            )
        elif asset.notes not in MANAGED_NOTES:
            raise ProjectError("this card has a split set by hand on the partners page")
        _join(db, asset, project)
        asset.archived_at = None
    db.flush()


def _clear_shares(db: Session, asset: Asset) -> None:
    """Forget who owned the asset, so the next sync_ownership gives it its project's split from
    the start."""
    shares = db.scalars(select(OwnershipShare.id).where(OwnershipShare.asset_id == asset.id)).all()
    if shares:
        db.execute(
            delete(PartnerAllocation).where(PartnerAllocation.ownership_share_id.in_(shares))
        )
        db.execute(delete(OwnershipShare).where(OwnershipShare.id.in_(shares)))


def _join(db: Session, asset: Asset, project: Project) -> None:
    """A device moved here belongs to these partners, including what it has earned so far: it
    usually landed elsewhere only because it appeared before this project existed. A legacy card
    the owner places is an ordinary managed card from then on."""
    if asset.project_id != project.id:
        _clear_shares(db, asset)
    asset.project_id = project.id
    if asset.notes == MANAGED_LEGACY:
        asset.notes = MANAGED


def _recompute_history(db: Session, ctx: AuditContext, since: date | None = None) -> None:
    """Every day on the books, and from `since` when that is earlier."""
    first = min(filter(None, (db.scalar(select(func.min(DailyDevicePnl.day))), since)),
                default=accounting.business_today(db))
    distribution.refresh_from(db, ctx, first, max_days=3660)


def after_gpu_inventory_change(db: Session, ctx: AuditContext) -> None:
    """Keep card inventory, project ownership and the displayed project totals in sync."""
    sync_ownership(db, ctx)
    _recompute_history(db, ctx)


def _current_project(db: Session, device_id: int) -> int | None:
    """The project a machine works for now: its installed cards' one project, else the project
    holding it whole. None when its cards are split between projects or nobody holds it."""
    found = set(db.scalars(
        select(Asset.project_id)
        .join(DeviceGpu, DeviceGpu.id == Asset.device_gpu_id)
        .where(DeviceGpu.device_id == device_id, DeviceGpu.removed_on.is_(None),
               Asset.archived_at.is_(None), Asset.project_id.is_not(None))
    ))
    if len(found) == 1:
        return found.pop()
    if found:
        return None
    return db.scalar(select(Asset.project_id).where(
        Asset.device_id == device_id, Asset.archived_at.is_(None)))


def _moved_by_date(db: Session, device_id: int) -> bool:
    """Its cards' project differs from the project holding the machine whole: it was moved from a
    date, and the whole-machine asset keeps the earlier days where they were."""
    whole = db.scalar(select(Asset.project_id).where(
        Asset.device_id == device_id, Asset.archived_at.is_(None)))
    current = _current_project(db, device_id)
    return current is not None and whole is not None and whole != current


def _cover_from(db: Session, ctx: AuditContext, device_id: int, project_id: int, start: date,
                today: date) -> None:
    """A day on which the machine has no card on record goes to the whole-machine asset, which
    stays with the old project. The panel only records a card from the first reading it sees, so a
    machine moved from before then would leave those days behind. From `start` on, the project's
    first card on record is taken back to cover each such day: the owner said the machine worked
    for this project from then."""
    rows = list(db.scalars(select(DeviceGpu).where(DeviceGpu.device_id == device_id)))
    theirs = {r.id for r in rows if db.scalar(select(Asset.project_id).where(
        Asset.device_gpu_id == r.id)) == project_id}

    def covered(day: date) -> bool:
        return any((r.installed_on is None or r.installed_on <= day)
                   and (r.removed_on is None or r.removed_on > day) for r in rows)

    day = start
    while day <= today:
        if not covered(day):
            later = [r for r in rows if r.id in theirs and r.installed_on is not None
                     and r.installed_on > day]
            if not later:
                break
            first = min(r.installed_on for r in later)
            for r in later:
                if r.installed_on == first:
                    audit.record(db, ctx, "update", "device_gpu", r.id,
                                 {"installed_on": r.installed_on.isoformat()},
                                 {"installed_on": day.isoformat(),
                                  "why": "the machine was moved to its project from this day"})
                    r.installed_on = day
        day += timedelta(days=1)
    db.flush()


def _own_from_start(db: Session, ctx: AuditContext, device_id: int, project_id: int,
                    start: date) -> None:
    """A card on record only from the move's day on belongs to the project for its whole life. If
    it still carries an earlier project's split (several versions), that is dropped, and the
    project's split is set from its start by sync_ownership."""
    for card, asset in db.execute(
        select(DeviceGpu, Asset)
        .join(Asset, Asset.device_gpu_id == DeviceGpu.id)
        .where(DeviceGpu.device_id == device_id, Asset.project_id == project_id,
               DeviceGpu.installed_on >= start)
    ):
        versions = set(db.scalars(select(OwnershipShare.effective_from).where(
            OwnershipShare.asset_id == asset.id)))
        if len(versions) > 1:
            _clear_shares(db, asset)
            audit.record(db, ctx, "update", "asset", asset.id, None,
                         {"ownership": "reset to its project's split from the start",
                          "card": card.id})
    db.flush()


def move_device(
    db: Session, ctx: AuditContext, device: Device, project: Project, start: date
) -> int:
    """From `start` on, everything the machine earns belongs to `project`; what it earned before
    stays with the project it was in. Each card in it gets a new row from that day: the old row
    and its asset keep the earlier days, the new one joins the project. A card that arrived on or
    after that day joins as it is, having nothing earlier to keep. Returns how many cards moved."""
    if project.archived_at is not None:
        raise ProjectError("this project is closed")
    if _device_kind(device) != project.kind:
        raise ProjectError(f"{device.name} belongs to the other section of the panel")
    today = accounting.business_today(db)
    if start > today:
        raise ProjectError("the day can't be after today")
    cards = db.scalars(
        select(DeviceGpu)
        .where(DeviceGpu.device_id == device.id,
               DeviceGpu.removed_on.is_(None) | (DeviceGpu.removed_on > start))
        .order_by(DeviceGpu.id)
    ).all()
    if not cards:
        raise ProjectError(f"no cards are recorded in {device.name} after that day")
    moved = 0
    for card in cards:
        asset = db.scalars(select(Asset).where(Asset.device_gpu_id == card.id)).first()
        if asset is not None and asset.notes not in MANAGED_NOTES:
            raise ProjectError("this card has a split set by hand on the partners page")
        if asset is not None and asset.project_id == project.id:
            continue
        if card.installed_on is not None and card.installed_on >= start:
            if asset is None:
                asset = ownership.create_asset(
                    db, ctx, kind=AssetKind.GPU_CARD, name=_card_name(db, card),
                    ownership_method=OwnershipMethod.FIXED_PERCENT,
                    device_gpu_id=card.id, notes=MANAGED,
                )
            _join(db, asset, project)
            asset.archived_at = None
        else:
            ended = card.removed_on
            card.removed_on = start
            db.flush()  # one installed row per card at a time
            audit.record(db, ctx, "update", "device_gpu", card.id, {"removed_on": None},
                         {"removed_on": start.isoformat(), "why": f"moved to {project.name}"})
            copy = DeviceGpu(
                device_id=card.device_id, gpu_model_id=card.gpu_model_id, slot=card.slot,
                purchase_price_usd=Decimal(0), installed_on=start, removed_on=ended,
                uuid=card.uuid, pci_bus_id=card.pci_bus_id, last_seen_at=card.last_seen_at,
                notes=f"The same card as row {card.id}, in {project.name} from "
                      f"{start.isoformat()}. Its price stays on the earlier row.",
            )
            db.add(copy)
            db.flush()
            audit.record(db, ctx, "create", "device_gpu", copy.id, None, audit.snapshot(copy))
            new_asset = ownership.create_asset(
                db, ctx, kind=AssetKind.GPU_CARD, name=_card_name(db, copy),
                ownership_method=OwnershipMethod.FIXED_PERCENT,
                device_gpu_id=copy.id, notes=MANAGED,
            )
            new_asset.project_id = project.id
        moved += 1
    _cover_from(db, ctx, device.id, project.id, start, today)
    _own_from_start(db, ctx, device.id, project.id, start)
    audit.record(db, ctx, "update", "device", device.id, None,
                 {"moved_to_project": project.id, "from": start.isoformat()})
    sync_ownership(db, ctx, today)
    distribution.refresh_from(db, ctx, start, max_days=3660)
    return moved


def save_project(
    db: Session,
    ctx: AuditContext,
    project: Project | None,
    name: str,
    rows: list[dict[str, Any]],
    device_ids: list[int],
    card_ids: list[int],
    kind: str = "gpu",
) -> Project:
    name = name.strip()
    if not name:
        raise ProjectError("give the project a name")
    incomplete = project is None or not _totals(db, project.id)
    if project is None:
        project = Project(name=name, kind=kind)
        db.add(project)
    else:
        project.name = name
    db.flush()
    on = accounting.business_today(db)
    _set_contributions(db, ctx, project, rows, on)
    _set_items(db, ctx, project, device_ids, card_ids)
    covered = _cover_earlier_days(db, ctx, project, card_ids, on)
    sync_ownership(db, ctx, on)
    # Completed now: what its cards earned while nobody had entered who paid is divided too.
    since = _first_card_day(db, project.id) if incomplete else None
    _recompute_history(db, ctx, min(filter(None, (since, covered)), default=None))
    return project


def _cover_earlier_days(db: Session, ctx: AuditContext, project: Project, card_ids: list[int],
                        today: date) -> date | None:
    """A card put in a project also takes its machine's days on the books from before the panel
    first saw it (history typed in for them), as a move from the machine's first day would
    (`_cover_from`): otherwise those days have no card and no asset, and go to no partner. Not
    when another project holds the machine whole: those days are that project's. Answers the
    earliest day given, if any."""
    earliest = None
    for device_id in sorted({c.device_id for c in (db.get(DeviceGpu, i) for i in card_ids) if c}):
        if db.scalar(select(Asset.project_id).where(
                Asset.device_id == device_id, Asset.archived_at.is_(None))) is not None:
            continue
        first = db.scalar(select(func.min(DailyDevicePnl.day)).where(
            DailyDevicePnl.device_id == device_id))
        if first is None:
            continue
        before = {r.id: r.installed_on for r in db.scalars(
            select(DeviceGpu).where(DeviceGpu.device_id == device_id))}
        _cover_from(db, ctx, device_id, project.id, first, today)
        moved = [r for r in db.scalars(select(DeviceGpu).where(DeviceGpu.device_id == device_id))
                 if r.installed_on != before.get(r.id)]
        if moved:
            _own_from_start(db, ctx, device_id, project.id, first)
            earliest = min(filter(None, (earliest, first)))
    return earliest


def _first_card_day(db: Session, project_id: int) -> date | None:
    return db.scalar(
        select(func.min(DeviceGpu.installed_on))
        .join(Asset, Asset.device_gpu_id == DeviceGpu.id)
        .where(Asset.project_id == project_id, Asset.archived_at.is_(None))
    )


def has_history(db: Session, project: Project) -> bool:
    """Anything on the books: a contribution, an allocation, an expense, a payment or a coin sale
    naming it, or a machine or card of its (held now or before) with a day of results."""
    assets = db.scalars(select(Asset).where(Asset.project_id == project.id)).all()
    ids = [a.id for a in assets] or [-1]
    for model, column in ((Contribution, Contribution.asset_id),
                          (PartnerAllocation, PartnerAllocation.asset_id),
                          (Expense, Expense.asset_id)):
        if db.scalar(select(model.id).where(column.in_(ids)).limit(1)) is not None:
            return True
    for model, column in ((PartnerTransaction, PartnerTransaction.project_id),
                          (ElectricityPayment, ElectricityPayment.project_id),
                          (WalletSalePart, WalletSalePart.project_id)):
        if db.scalar(select(model.id).where(column == project.id).limit(1)) is not None:
            return True
    devices = {a.device_id for a in assets if a.device_id is not None}
    cards = [a.device_gpu_id for a in assets if a.device_gpu_id is not None]
    if cards:
        devices |= set(db.scalars(select(DeviceGpu.device_id).where(DeviceGpu.id.in_(cards))))
    return db.scalar(select(DailyDevicePnl.id).where(
        DailyDevicePnl.device_id.in_(devices or [-1])).limit(1)) is not None


def unsettled(db: Session, project: Project) -> tuple[Decimal, Decimal]:
    """(what its partners' balances on it add up to in size, its electricity still due): a deleted
    project stays on the money pages' lists while either is not nothing. Each partner's balance is
    the partners page's: their realized share of its net, plus their coin-sale differences, less
    what they were paid from it."""
    assets = distribution.project_asset_ids(db, project.id)
    earned = _allocated(db, assets, DistributionNature.REALIZED)
    moved = coin_value.for_project(coin_value.price_changes(db), project.id)
    paid = distribution.paid_by_project(db)
    partners = set(earned) | set(moved) | {pid for pid, v in paid.items() if project.id in v}
    balances = sum((abs(earned.get(pid, ZERO) + moved.get(pid, ZERO)
                        - paid.get(pid, {}).get(project.id, ZERO)) for pid in partners), ZERO)
    today = accounting.business_today(db)
    power = (_money_flow(db, project.id, assets, None, today)["electricity"]
             + electricity_bill.gap_usd(db, assets)
             - distribution.electricity_paid(db, project.id))
    return balances, power



SETTLED_BELOW = Decimal("0.005")  # half a cent is nothing


# ---------------------------------------------------------------- archive and delete
#
# The capital list's «أرشفة» and «حذف نهائي» (the owner, 2026-12-18): a card sold, thrown away or
# broken. Archived, a project leaves every current figure from that day (the capital list, its
# total and percentages, the recovery, the machines, the pace and projections): its cards are
# taken out of the books from that day and a machine it holds whole (or a card machine left with
# none of its cards) is archived, so nothing new is reckoned for it. Its money stays where it
# was earned: the partners page, the dues and the electricity still count it (`keeps_books`) and
# a paid month never changes. It can be restored. Deleted, it is the same and cannot be restored;
# it stays, marked deleted, wherever money is still owed on it (a partner's balance or its
# electricity), and leaves every list once nothing is. A project with nothing on the books and
# nothing held is simply removed.


def book_projects(db: Session, kind: str | None = None) -> list[Project]:
    """The projects whose money the partners page and the dues count: the active ones and the
    ones archived or deleted with their money kept (a project archived before migration 0043,
    only once settled, stays out, as it was)."""
    query = select(Project).where(
        (Project.archived_at.is_(None)) | Project.keeps_books.is_(True)).order_by(Project.id)
    return list(db.scalars(query.where(Project.kind == kind) if kind else query))


def _take_out(db: Session, ctx: AuditContext, project: Project, day: date) -> dict[str, Any]:
    """Its cards out of the books, its whole machines and the machines it empties archived (a
    one-card PC, a card machine, a Salad machine) with their platform links ended, so no estimate
    or income comes in for them after `day`. A card sharing a machine with cards that stay leaves
    the books on `day` (the others take that day whole); a machine that goes with it keeps `day`
    on its project (its row of the day reaches its partners, not nobody), and none after: it is
    archived now. Returns what was done, for a restore."""
    held = db.scalars(select(Asset).where(
        Asset.project_id == project.id, Asset.kind != AssetKind.SHARED_POOL,
        Asset.archived_at.is_(None))).all()
    taking: list[DeviceGpu] = []
    for asset in held:
        card = db.get(DeviceGpu, asset.device_gpu_id) if asset.device_gpu_id else None
        if card is not None and not (card.removed_on is not None and card.removed_on <= day):
            taking.append(card)
    whole = {a.device_id for a in held if a.device_id is not None}
    going = set(whole)
    for device_id in {c.device_id for c in taking}:
        staying = db.scalar(select(func.count()).select_from(DeviceGpu).where(
            DeviceGpu.device_id == device_id,
            DeviceGpu.id.not_in([c.id for c in taking]),
            (DeviceGpu.removed_on.is_(None)) | (DeviceGpu.removed_on > day)))
        if not staying:
            going.add(device_id)
    cards, machines, links = [], [], []
    for card in taking:
        cards.append({"id": card.id, "was": card.removed_on.isoformat() if card.removed_on
                      else None})
        before = {"removed_on": card.removed_on}
        out = day + timedelta(days=1) if card.device_id in going else day
        card.removed_on = max(out, card.installed_on) if card.installed_on else out
        audit.record(db, ctx, "update", "device_gpu", card.id, before,
                     {"removed_on": card.removed_on.isoformat(), "why": "project archived"})
    db.flush()
    for device_id in sorted(going):
        device = db.get(Device, device_id)
        if device is None or device.archived_at is not None:
            continue
        device_service.archive_device(db, ctx, device, f"project {project.name} archived")
        machines.append(device_id)
        for link in db.scalars(select(DevicePlatformLink).where(
                DevicePlatformLink.device_id == device_id,
                DevicePlatformLink.active_from <= day,
                DevicePlatformLink.active_to.is_(None) | (DevicePlatformLink.active_to > day))):
            before = {"active_to": link.active_to.isoformat() if link.active_to else None}
            link.active_to = day
            audit.record(db, ctx, "update", "device_platform_link", link.id, before,
                         {"active_to": day.isoformat(), "why": "project archived"})
            links.append(link.id)
    db.flush()
    # Not re-opened by a restore: the owner links the machine again if it comes back.
    return {"day": day.isoformat(), "cards": cards, "devices": machines, "links": links}


def _put_back(db: Session, ctx: AuditContext, effects: dict[str, Any]) -> None:
    """Undoes `_take_out`: a card whose removal is still the one it made (and not in a machine
    again under a newer row) is back in the books; a machine it archived is restored."""
    day = date.fromisoformat(effects["day"])
    for entry in effects.get("cards", []):
        card = db.get(DeviceGpu, entry["id"])
        if card is None or card.removed_on is None or card.removed_on < day:
            continue  # taken out again since, by hand
        again = card.uuid is not None and db.scalar(select(DeviceGpu.id).where(
            DeviceGpu.uuid == card.uuid, DeviceGpu.id != card.id,
            DeviceGpu.removed_on.is_(None)).limit(1))
        if again:
            continue
        before = {"removed_on": card.removed_on.isoformat()}
        card.removed_on = date.fromisoformat(entry["was"]) if entry["was"] else None
        audit.record(db, ctx, "update", "device_gpu", card.id, before,
                     {"removed_on": entry["was"], "why": "project restored"})
    for device_id in effects.get("devices", []):
        device = db.get(Device, device_id)
        if device is not None and device.archived_at is not None:
            device_service.restore_device(db, ctx, device)
    db.flush()


def archive(db: Session, ctx: AuditContext, project: Project) -> None:
    """«أرشفة»: out of every current figure from today, its money kept (see above)."""
    if project.deleted_at is not None:
        raise ProjectError("project_deleted")
    if project.archived_at is not None:
        raise ProjectError("project_archived")
    day = accounting.business_today(db)
    project.archive_effects = _take_out(db, ctx, project, day)
    project.archived_at, project.keeps_books = utcnow(), True
    db.flush()
    audit.record(db, ctx, "archive", "project", project.id, None,
                 {"name": project.name, **project.archive_effects})
    distribution.refresh_from(db, ctx, day)  # today's split without its cards


def restore(db: Session, ctx: AuditContext, project: Project) -> None:
    if project.deleted_at is not None:
        raise ProjectError("project_deleted")
    if project.archived_at is None:
        raise ProjectError("project_not_archived")
    if not project.keeps_books:  # archived before 0043, when it was settled: nothing kept
        raise ProjectError("project_archived_before")
    effects = project.archive_effects or {}
    if effects:
        _put_back(db, ctx, effects)
    project.archived_at, project.keeps_books, project.archive_effects = None, False, None
    db.flush()
    audit.record(db, ctx, "restore", "project", project.id, None, {"name": project.name})
    if effects:
        distribution.refresh_from(db, ctx, date.fromisoformat(effects["day"]))


def settled(db: Session, project: Project) -> bool:
    """Nothing owed on it: every partner's balance and its electricity, under half a cent."""
    balances, power = unsettled(db, project)
    return balances < SETTLED_BELOW and abs(power) < SETTLED_BELOW


def listed(db: Session, project: Project) -> bool:
    """Shown in the money pages' lists: not deleted, or deleted with money still owed on it."""
    return project.deleted_at is None or not settled(db, project)


def delete_project(db: Session, ctx: AuditContext, project: Project) -> Literal[
        "deleted", "marked"]:
    """«حذف نهائي». With nothing on the books and nothing held it is removed ("deleted"). Else it is
    archived (if it isn't) and marked deleted ("marked"): never restorable, its money kept until
    paid (see above)."""
    if project.deleted_at is not None:
        raise ProjectError("project_deleted")
    held = db.scalar(select(func.count()).select_from(Asset).where(
        Asset.project_id == project.id, Asset.kind != AssetKind.SHARED_POOL,
        Asset.archived_at.is_(None)))
    if not has_history(db, project) and not (held and project.archived_at is None):
        before = audit.snapshot(project)
        for asset in db.scalars(select(Asset).where(Asset.project_id == project.id)).all():
            db.execute(delete(OwnershipShare).where(OwnershipShare.asset_id == asset.id))
            db.delete(asset)
        db.flush()
        db.delete(project)
        db.flush()
        audit.record(db, ctx, "delete", "project", before.get("id"), before, None)
        return "deleted"
    if project.archived_at is None:
        archive(db, ctx, project)
    project.deleted_at, project.keeps_books = utcnow(), True
    db.flush()
    audit.record(db, ctx, "delete", "project", project.id, None,
                 {"name": project.name, "kept": "until nothing is owed on it"})
    return "marked"


def _money_flow(
    db: Session, project_id: int, assets: set[int], first: date | None, last: date
) -> dict[str, Any]:
    """Exactly this project's part of each device-day, plus the expenses charged to its pool.
    Income at the coins' worth now (services/coin_value.py), as the reports show it."""
    devices = distribution.project_device_ids(db, project_id)
    query = select(DailyDevicePnl).where(
        DailyDevicePnl.device_id.in_(devices or [-1]), DailyDevicePnl.day <= last
    )
    if first:
        query = query.where(DailyDevicePnl.day >= first)
    rows = list(db.scalars(query))
    fractions = distribution.project_fractions(db, rows, assets)
    flow = dict.fromkeys(FLOW_KEYS, ZERO)
    categories: dict[str, Decimal] = defaultdict(lambda: ZERO)
    known = dict(db.execute(select(Expense.id, Expense.category)).all())
    for row in rows:
        part = fractions[row.id]
        flow["rental"] += row.rental_value * part
        flow["mining"] += (row.mining_value + row.mining_revenue_unconfirmed) * part
        flow["coin_change"] += row.coin_delta.total * part
        flow["mining_unconfirmed"] += row.mining_revenue_unconfirmed * part
        flow["mining_estimated"] += row.mining_estimate_hashrate * part
        flow["fees"] += row.fees * part
        flow["electricity"] += row.electricity_cost * part
        flow["kwh"] += (row.energy_kwh_measured + row.energy_kwh_estimated) * part
        flow["expenses"] += row.other_expenses * part
        flow["estimated_revenue"] += (
            max(row.rental_revenue_estimate, row.rental_value)
            + max(
                row.mining_revenue_estimate,
                row.mining_value + row.mining_revenue_unconfirmed,
            )
            - row.fees_estimate
        ) * part
        for entry in (row.inputs or {}).get("expenses", []):
            category = known.get(entry["expense_id"])
            if category:
                categories[ExpenseCategory(category).value] += Decimal(entry["usd"]) * part
    shared = select(Expense).where(
        Expense.voided_at.is_(None),
        Expense.allocation == ExpenseAllocation.SHARED_POOL,
        Expense.asset_id.in_(assets or [-1]),
        Expense.incurred_on <= last,
    )
    if first:
        shared = shared.where(Expense.incurred_on >= first)
    for expense in db.scalars(shared):
        flow["expenses"] += expense.amount_usd
        categories[ExpenseCategory(expense.category).value] += expense.amount_usd
    flow = {k: v.quantize(accounting.STORE_QUANTUM) for k, v in flow.items()}
    flow["kwh"] = flow["kwh"].quantize(Decimal("0.0001"))
    flow["revenue"] = flow["rental"] + flow["mining"]
    flow["net"] = flow["revenue"] - flow["fees"] - flow["electricity"] - flow["expenses"]
    return {
        **flow,
        "expenses_by_category": {
            k: v.quantize(accounting.STORE_QUANTUM) for k, v in categories.items()
        },
    }


def _sum_flows(flows: list[dict[str, Any]]) -> dict[str, Any]:
    total = {k: sum((f[k] for f in flows), ZERO) for k in FLOW_KEYS}
    categories: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for flow in flows:
        for key, value in flow["expenses_by_category"].items():
            categories[key] += value
    return {**total, "expenses_by_category": dict(categories)}


def _rated_power(db: Session, device: Device) -> int | None:
    if _device_kind(device) != "asic":
        return None
    rate = cfg_service.device_rate_on(db, device.id, accounting.business_today(db))
    return rate.power_w_mining if rate else None


def _mining_usd_per_day(
    db: Session, device: Device, snap: DeviceStatusSnapshot | None, now: datetime
) -> dict[str, Any] | None:
    """What it really earns a day (services/earnings.py), shown while it mines."""
    if snap is None or snap.state is not OperatingState.RUNNING or not snap.hashrate:
        return None
    figure = earnings.device_earnings(db, device, now)
    if figure["per_day"] is None:
        return None
    return {
        "usd": figure["per_day"],
        "basis": figure["basis"],
        "days": figure["measured"]["days"] if figure["measured"] else 0,
        "estimate": figure.get("estimate"),
    }


def _rig_now(db: Session, device: Device) -> dict[str, Any]:
    now = utcnow()
    snap = device_service.current_snapshot(db, device.id)
    fresh = snap is not None and now - snap.captured_at <= STALE_AFTER
    # A card split off into its own machine is rented with its whole computer (its host).
    rented_as = [device.id] + ([device.host_device_id] if device.host_device_id else [])
    rental = db.scalars(
        select(Rental)
        .where(Rental.device_id.in_(rented_as), Rental.status == RentalStatus.ACTIVE)
        .order_by(Rental.started_at.desc())
        .limit(1)
    ).first()
    last = db.scalar(
        select(func.max(TelemetryReading.measured_at)).where(
            TelemetryReading.device_id == device.id
        )
    )
    readings = (
        db.scalars(
            select(TelemetryReading).where(
                TelemetryReading.device_id == device.id, TelemetryReading.measured_at == last
            )
        ).all()
        if last and now - last <= TELEMETRY_FRESH
        else []
    )
    temps = [r.gpu_temp_c for r in readings if r.gpu_temp_c is not None]
    power = [r.power_w for r in readings if r.power_w is not None]
    load = [r.utilization_percent for r in readings if r.utilization_percent is not None]
    # No fresh platform snapshot: the agent's readings tell, by the "mark offline after" setting.
    agent_live = last is not None and now - last <= cfg_service.offline_after(db, now)
    if fresh:
        state = "offline" if snap.online is False else snap.state.value
    elif last is not None:
        state = "running" if agent_live else "stopped"
    else:
        state = "unknown"
    figure = _mining_usd_per_day(db, device, snap, now) if fresh and not rental else None
    return {
        "id": device.id,
        "name": device.name,
        "state": state,
        "stopped_since": last if state == "stopped" and not fresh else None,
        "rental": _rental_part(db, device, rental, now) if rental else None,
        "max_temp_c": max(temps) if temps else None,
        "power_w": sum(power) if power else None,
        "rated_power_w": _rated_power(db, device),
        **_mining_fields(figure),
        "load_percent": max(load) if load else None,
        "hashrate": snap.hashrate if fresh and snap.state is OperatingState.RUNNING else None,
    }


def _rental_part(db: Session, device: Device, rental: Rental, now: datetime) -> dict[str, Any]:
    """A rental's money as this machine's: all of it, or its part when the rental is of a whole
    computer shared with machines split off it (services/card_machines.py)."""
    from app.services import card_machines  # imports this module's dependencies

    out = {**rental_money(db, rental), **rental_received(db, rental, now)}
    share = card_machines.rental_share(db, device, accounting.business_today(db))
    if share != 1:
        for key in ("usd_per_day", "received_per_day_usd"):
            if out.get(key) is not None:
                out[key] = (Decimal(out[key]) * share).quantize(Decimal("0.01"))
        out["share"] = share
    return out


def _mining_fields(figure: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "mining_usd_per_day": figure["usd"] if figure else None,
        "mining_basis": figure["basis"] if figure else None,
        "mining_days": figure["days"] if figure else None,
        # Where an estimate's figure came from, else None.
        "mining_estimate": figure.get("estimate") if figure else None,
    }


def rental_money(db: Session, rental: Rental) -> dict[str, Any]:
    """What a contract pays, in dollars at the latest rate. Null when no rate is known."""
    per_day = (
        rental.price
        if rental.price_period and rental.price_period.value == "day"
        else (rental.price * 24 if rental.price is not None else None)
    )
    usd_per_day = None
    if per_day is not None and rental.currency:
        conv = cfg_service.to_usd(db, per_day, rental.currency, utcnow())
        usd_per_day = conv[0] if conv else None
    return {
        "started_at": rental.started_at,
        "expected_end_at": rental.expected_end_at,
        "price_per_day": per_day,
        "currency": rental.currency,
        "usd_per_day": usd_per_day,
        "usd_per_hour": usd_per_day / 24 if usd_per_day is not None else None,
    }


RECEIVED_WINDOW = timedelta(hours=24)
RECEIVED_MIN = timedelta(hours=3)


def rental_received(db: Session, rental: Rental, now: datetime | None = None) -> dict[str, Any]:
    """What really reached the wallet for this machine over the last day of the rental, as a day's
    worth: the price less whatever Clore keeps. Nothing until there are a few hours to go on."""
    now = now or utcnow()
    since = max(now - RECEIVED_WINDOW, rental.started_at)
    hours = Decimal(str((now - since).total_seconds())) / 3600
    if now - since < RECEIVED_MIN or rental.device_id is None:
        return {"received_per_day_usd": None, "received_hours": None}
    total = db.scalar(
        select(func.coalesce(func.sum(RevenueRecord.usd_net_amount), 0)).where(
            RevenueRecord.device_id == rental.device_id,
            RevenueRecord.stream == RevenueStream.RENTAL,
            RevenueRecord.nature == RevenueNature.ACTUAL,
            RevenueRecord.source == RevenueSource.PLATFORM_REPORTED,
            RevenueRecord.superseded_by_id.is_(None),
            RevenueRecord.period_end > since,
            RevenueRecord.period_end <= now,
        )
    )
    return {
        "received_per_day_usd": (Decimal(total) * 24 / hours).quantize(Decimal("0.01")),
        "received_hours": hours.quantize(Decimal("0.1")),
    }


def _cap_estimated_owed(entry: dict[str, Any]) -> None:
    """What is owed of an estimate can't be more than what is owed: after a payout, the label says
    at most the unpaid balance, and nothing when nothing is owed."""
    owed = max(entry["owed"], ZERO)
    entry["estimated_owed"] = min(owed, max(entry["estimated_owed"], ZERO)).quantize(CENT)


def _allocated(db: Session, assets: set[int], nature: DistributionNature) -> dict[int, Decimal]:
    rows = db.execute(
        select(PartnerAllocation.partner_id, func.sum(PartnerAllocation.net_usd))
        .where(PartnerAllocation.asset_id.in_(assets or [-1]), PartnerAllocation.nature == nature)
        .group_by(PartnerAllocation.partner_id)
    )
    return dict(rows.all())


def _project_view(
    db: Session,
    project: Project,
    balances: dict[int, dict[str, Any]],
    paid: dict[int, dict[int | None, Decimal]],
    today: date,
    diffs: dict[tuple[int, int | None], Decimal],
) -> dict[str, Any]:
    assets = distribution.project_asset_ids(db, project.id)
    moved = coin_value.for_project(diffs, project.id)
    totals = _totals(db, project.id)
    percents = ownership._stored_percentages(totals) if totals else {}  # noqa: SLF001
    capital = sum(totals.values(), ZERO)
    realized = _allocated(db, assets, DistributionNature.REALIZED)
    estimated = _allocated(db, assets, DistributionNature.ESTIMATED)
    partners = []
    for pid in sorted(set(totals) | {p for p, v in realized.items() if v}
                      | {p for p, v in moved.items() if v}):
        b = balances[pid]
        received = paid.get(pid, {}).get(project.id, ZERO)
        partners.append(
            {
                "id": pid,
                "code": b["code"],
                "name": b["name"],
                "contributed_usd": totals.get(pid, ZERO),
                "percent": percents.get(pid, ZERO),
                "net_usd": realized.get(pid, ZERO),
                "estimated_usd": estimated.get(pid, ZERO),
                "paid_out_usd": received,
                # Their share of the net, so fees, electricity and expenses are already off it.
                # And what their Clore coins have gained or lost since they arrived.
                "price_diff_usd": moved.get(pid, ZERO),
                "balance_usd": realized.get(pid, ZERO) + moved.get(pid, ZERO) - received,
            }
        )
    all_time = _money_flow(db, project.id, assets, None, today)
    card_ids, now_here, whole_here, moved_here = _machines_now(db, project.id)
    devices = db.scalars(
        select(Device)
        .where(Device.id.in_(now_here | whole_here or [-1]), Device.archived_at.is_(None))
        .order_by(Device.id)
    ).all()
    missing = [] if totals else ["contributions"]
    if db.scalar(select(DeviceGpu.id).where(DeviceGpu.id.in_(card_ids or [-1]),
                                            DeviceGpu.purchase_price_usd == 0).limit(1)):
        missing.append("purchase_price")
    return {
        "id": project.id,
        "name": project.name,
        "archived_at": project.archived_at,
        "deleted_at": project.deleted_at,
        # Archived or deleted: the cards it held when it was archived.
        "archived_cards": [
            {"id": c["id"], "name": _card_name(db, card)}
            for c in (project.archive_effects or {}).get("cards", [])
            if (card := db.get(DeviceGpu, c["id"])) is not None],
        # Made by the panel for a new card model, or by the owner, and nobody has entered who
        # paid what yet: its results wait unallocated until then.
        "incomplete": not totals,
        "missing": missing,
        "capital_usd": capital,
        "partners": partners,
        # Deleting it keeps it, marked, while money is owed on it when true; else it is removed.
        "has_history": has_history(db, project),
        "all_time": all_time,
        "month": _money_flow(db, project.id, assets, today.replace(day=1), today),
        "recovered_percent": (
            all_time["net"] / capital * 100 if capital and all_time["net"] > 0 else ZERO
        ),
        "rigs": [_rig_now(db, d) for d in devices],
        "device_ids": sorted(whole_here | moved_here),
        "card_ids": card_ids,
    }


def _card_name(db: Session, card: DeviceGpu) -> str:
    model = db.get(GpuModel, card.gpu_model_id) if card.gpu_model_id else None
    label = model.model_name if model else f"GPU {card.id}"
    return f"{label} #{card.slot}" if card.slot is not None else label


def _assignable(db: Session, kind: str) -> list[dict[str, Any]]:
    """What a project can hold. Cards are offered only where a machine has more than one."""
    assets = list(db.scalars(select(Asset).where(Asset.archived_at.is_(None))))
    by_device = {a.device_id: a for a in assets if a.device_id is not None}
    by_card = {a.device_gpu_id: a for a in assets if a.device_gpu_id is not None}
    out: list[dict[str, Any]] = []
    for device in db.scalars(
        select(Device).where(Device.archived_at.is_(None)).order_by(Device.id)
    ):
        if _device_kind(device) != kind:
            continue
        asset = by_device.get(device.id)
        if asset is None or asset.notes == MANAGED:
            out.append(
                {
                    "kind": "device",
                    "id": device.id,
                    "name": device.name,
                    "project_id": _current_project(db, device.id) if asset else None,
                }
            )
        cards = db.scalars(
            select(DeviceGpu)
            .where(DeviceGpu.device_id == device.id, DeviceGpu.removed_on.is_(None))
            .order_by(DeviceGpu.id)
        ).all()
        # A telemetry-detected single card can still need a project choice when several GPU
        # projects exist and its model did not identify a unique match.
        if len(cards) > 1 or any(by_card.get(card.id)
                                 and by_card[card.id].notes in MANAGED_NOTES
                                 for card in cards):
            for card in cards:
                held = by_card.get(card.id)
                if held is None or held.notes in MANAGED_NOTES:
                    out.append(
                        {
                            "kind": "card",
                            "id": card.id,
                            "name": f"{device.name}: {_card_name(db, card)}",
                            "project_id": held.project_id if held else None,
                        }
                    )
    return out


def _earning_for_nobody(db: Session, kind: str) -> set[int]:
    """Machines a part of whose result today goes to nobody, by the split of
    distribution._device_weights: a card with no project and no machine asset to fall back on, or
    no card at all and no machine asset (its "device" target), or a machine asset of the panel's
    that no project holds. A machine whose every card is in a project is not one of them."""
    today = accounting.business_today(db)
    device_assets, card_assets = distribution._asset_maps(db)  # noqa: SLF001
    ownerless = {f"asset:{a}" for a in db.scalars(select(Asset.id).where(
        Asset.kind == AssetKind.DEVICE, Asset.project_id.is_(None), Asset.notes == MANAGED,
        Asset.archived_at.is_(None)))}
    weights = distribution._device_weights  # noqa: SLF001
    return {
        device_id for device_id in distribution.kind_device_ids(db, kind)
        if any(target == "device" or target in ownerless
               for target in weights(db, device_id, today, device_assets, card_assets))
    }


def _wallet_project(db: Session) -> int | None:
    """The Clore wallet holds rental money, so it belongs to the project of the rented machine."""
    from app.services import salad  # a Salad machine's money isn't in the Clore wallet

    found = set(
        db.scalars(
            select(Asset.project_id).where(
                Asset.device_id.in_(
                    select(DevicePlatformLink.device_id).where(
                        DevicePlatformLink.role == PlatformRole.RENTAL, salad.not_salad_link()
                    )
                ),
                Asset.project_id.is_not(None),
            )
        )
    )
    return found.pop() if len(found) == 1 else None


CENT = Decimal("0.01")
COST_KEYS = ("fees", "electricity", "expenses")


def _cents_column(values: list[Decimal]) -> list[Decimal]:
    """Each value to the cent so that together they still make their total to the cent: the
    leftover cents go to the values that lost the most in rounding (largest remainder)."""
    target = sum(values, ZERO).quantize(CENT)
    floors = [v.quantize(CENT, rounding=ROUND_FLOOR) for v in values]
    left = int((target - sum(floors, ZERO)) / CENT)
    order = sorted(range(len(values)), key=lambda i: values[i] - floors[i], reverse=True)
    for i in order[: max(left, 0)]:
        floors[i] += CENT
    return floors


def _to_cents(rows: list[dict[str, Any]], keys: tuple[str, ...]) -> None:
    """The page shows cents, so the figures it adds up are cents too: every column sums to its
    total and, where a partner's net is just income less costs, that still holds after rounding.
    Seen on 2026-11-15: rows of 31.96, 14.30 and 13.20 under a total of 59.45."""
    plain = {
        id(r): abs(r["net"] - r["revenue"] + sum((r[k] for k in COST_KEYS), ZERO)) < Decimal("1e-6")
        for r in rows
    }
    for key in keys:
        if key == "net":
            continue
        for r, v in zip(rows, _cents_column([r[key] for r in rows]), strict=True):
            r[key] = v
    nets = _cents_column([r["net"] for r in rows])
    for r, v in zip(rows, nets, strict=True):
        r["net"] = r["revenue"] - sum((r[k] for k in COST_KEYS), ZERO) if plain[id(r)] else v


def _due_in_cents(rows: list[dict[str, Any]], net: str, paid: str, diff: str, due: str,
                  moved: bool | None = None) -> None:
    """What each partner is owed, to the cent, the same on every page: the columns add up, and in
    each row owed = net + price change - paid. When a coin moved (`moved`, by default: a row's
    price change isn't zero) the price change takes the odd cent; when none did, the net takes it
    (net = owed + paid, price change 0), so a page that shows no price change still adds up. The
    owed and paid figures are the same either way."""
    if moved is None:
        moved = any(r.get(diff, ZERO) != 0 for r in rows)
    for key in (net, paid, due) if moved else (paid, due):
        for row, value in zip(rows, _cents_column([r[key] for r in rows]), strict=True):
            row[key] = value
    for row in rows:
        if moved:
            row[diff] = row[due] - row[net] + row[paid]
        else:
            row[net], row[diff] = row[due] + row[paid], ZERO


RECOVERY_DAYS = 30  # capital recovery: days left at the average share of this many last days


def _recovery(capital: Decimal, recovered: Decimal, recent: Decimal, days: int) -> dict[str, Any]:
    """How much of what a partner put in their share of the net has made back since the start,
    paid out or not, and roughly how many days are left at their average daily share over the
    last RECOVERY_DAYS days (over the days in it with results). None when that average is not
    above zero; 0 once recovered."""
    remaining = max(capital - recovered, ZERO)
    average = (recent / days).quantize(accounting.STORE_QUANTUM) if days else ZERO
    if remaining == 0:
        left: int | None = 0
    elif average > 0:
        left = int((remaining / average).to_integral_value(rounding=ROUND_CEILING))
    else:
        left = None
    return {
        "capital": capital, "recovered": recovered, "remaining": remaining,
        "recovered_pct": (min(max(recovered, ZERO), capital) * 100 / capital).quantize(
            Decimal("0.1")) if capital > 0 else None,
        "recent_net": recent, "recent_days": days, "avg_daily": average, "days_left": left,
    }


def _whole(db: Session, project: Project, today: date) -> dict[str, Any]:
    """The part of a project's statement that is the same whatever the period (from the start,
    as of today): read once per transaction (services/memo.py) for every period asked."""
    return memo.remember(db, ("statement_whole", project.id, today),
                         lambda: _read_whole(db, project, today))


def _read_whole(db: Session, project: Project, today: date) -> dict[str, Any]:
    assets = distribution.project_asset_ids(db, project.id)
    recent: dict[int, tuple[Decimal, frozenset[date]]] = {}
    for pid, day, net in db.execute(
        select(PartnerAllocation.partner_id, PartnerAllocation.day,
               func.sum(PartnerAllocation.net_usd))
        .where(
            PartnerAllocation.asset_id.in_(assets or [-1]),
            PartnerAllocation.nature == DistributionNature.REALIZED,
            PartnerAllocation.day >= today - timedelta(days=RECOVERY_DAYS - 1),
            PartnerAllocation.day <= today,
        )
        .group_by(PartnerAllocation.partner_id, PartnerAllocation.day)
    ):
        total, seen = recent.get(pid, (ZERO, frozenset()))
        recent[pid] = (total + net, seen | {day})
    return {
        "assets": assets,
        "totals": _totals(db, project.id),
        "earned": _allocated(db, assets, DistributionNature.REALIZED),
        "whole": _money_flow(db, project.id, assets, None, today),
        "month": dict(db.execute(
            select(PartnerAllocation.partner_id, func.sum(PartnerAllocation.net_usd))
            .where(
                PartnerAllocation.asset_id.in_(assets or [-1]),
                PartnerAllocation.nature == DistributionNature.REALIZED,
                PartnerAllocation.day >= today.replace(day=1),
            )
            .group_by(PartnerAllocation.partner_id)
        ).all()),
        "recent": recent,
        "estimated_owed": distribution.estimated_by_partner(db, assets, None, today),
        "billed_owed": electricity_bill.by_partner(db, assets, None, today),
        "settled": distribution.electricity_paid(db, project.id),
        "gap": electricity_bill.gap_usd(db, assets),
    }


SIDE_KEYS = ("revenue", "fees", "electricity", "expenses", "net")


def side_figures(db: Session, kind: str, first: date, last: date) -> dict[str, Decimal]:
    """The side's own money over [first, last], every digit, as the reports and the overview count
    it: its machines' rows at the coins' worth now, a real bill's gap in electricity, the shared
    pool's expenses. `expenses` is what is left between income and net once fees and electricity
    are off (the rows' other costs and the pool), so revenue - fees - electricity - expenses = net
    exactly."""
    rows = db.scalars(select(DailyDevicePnl).where(
        DailyDevicePnl.device_id.in_(distribution.kind_device_ids(db, kind) or [-1]),
        DailyDevicePnl.day >= first, DailyDevicePnl.day <= last)).all()
    assets = distribution.kind_asset_ids(db, kind)
    pool = sum((e.amount_usd for e in reports.shared_pool_expenses(db, first, last, assets)), ZERO)
    gap = sum((g for _d, _p, g in reports._bill_gaps(db, first, last, assets)),  # noqa: SLF001
              ZERO)
    revenue = sum((p.rental_value + p.mining_value + p.mining_revenue_unconfirmed for p in rows),
                  ZERO)
    fees = sum((p.fees for p in rows), ZERO)
    power = sum((p.electricity_cost for p in rows), ZERO) + gap
    net = sum((p.net_value for p in rows), ZERO) - pool - gap
    return {"revenue": revenue, "fees": fees, "electricity": power,
            "expenses": revenue - fees - power - net, "net": net}


def _period_price_diff(db: Session, project_ids: set[int], first: date, last: date,
                       everything: bool) -> Decimal:
    """The partners' coins' change of worth earned in the period (services/coin_value.py), by due
    month: the whole of it for the whole history, else the due months the period's days fall in
    (this month: the running month's, as the overview's hero counts it)."""
    from app.services import dues  # dues imports this module

    if everything:
        return sum((v for (_who, pid), v in coin_value.price_changes(db).items()
                    if pid in project_ids), ZERO)
    months = dues._months_to(db, accounting.business_today(db))  # noqa: SLF001
    lo, hi = dues._bucket(first, months), dues._bucket(last, months)  # noqa: SLF001
    return sum((v for (_who, pid, month), v in coin_value.price_changes(db, by_month=True).items()
                if pid in project_ids and lo <= month <= hi), ZERO)


HALF_CENT = Decimal("0.005")
# Where the side's odd cent goes when the columns' cents do not add up: the first column that
# holds money of its own beyond the partners' rows (as `_to_cents` puts a row's in its net).
RESIDUE_ORDER = ("revenue", "electricity", "expenses", "fees", "net")


def reconcile(statement: dict[str, Any], real: dict[str, bool] | None = None) -> None:
    """The statement's partner rows against the side's own figures (`side`, the totals row, in
    cents): what the partners' rows leave out is `price_diff` (their coins' change of worth, in
    the side's income and net) and `unassigned` (what reaches no partner: a project nobody has
    entered contributions for, electricity charged to nobody, the shared pool), so column by
    column totals + unassigned (+ price_diff on income and net) = side, and the side's revenue -
    fees - electricity - expenses = net.

    `real`: which columns hold unassigned money to the half cent, every digit (partners_statement
    knows). A column that does not is the partners' rows' cents (+ price_diff): its unassigned is
    0.00, never a rounding residue, and the odd cent that leaves goes into the cents of a column
    that has money of its own (RESIDUE_ORDER). Run again by whatever changes the rows
    (dues.month_view): a column then stays as it was, real when its unassigned was not 0.00."""
    side, totals, moved = statement["side"], statement["totals"], statement["price_diff"]
    if real is None:
        real = {k: statement["unassigned"][k] != 0 for k in SIDE_KEYS}
    for k in SIDE_KEYS:
        if not real[k]:
            side[k] = totals[k] + (moved if k in ("revenue", "net") else ZERO)
    residue = side["revenue"] - side["fees"] - side["electricity"] - side["expenses"] - side["net"]
    if residue:
        into = next((k for k in RESIDUE_ORDER if real[k]), "expenses")
        side[into] += {"revenue": -residue, "net": residue}.get(into, residue)
    statement["unassigned"] = {
        k: side[k] - totals[k] - (moved if k in ("revenue", "net") else ZERO) for k in SIDE_KEYS}


def partners_statement(db: Session, kind: str, first: date, last: date) -> dict[str, Any]:
    """One side's money between two days: what each partner earned, paid and is owed, and what
    electricity cost. "Owed" and "due" are always as of now, whatever the period: paying clears
    what's outstanding, not one stretch of it."""
    today = accounting.business_today(db)
    names = dict(db.execute(select(Partner.id, Partner.name)).all())
    paid_now = memo.remember(db, ("paid_by_project", today),
                             lambda: distribution.paid_by_project(db, today))
    paid_to_end = paid_now if last == today else distribution.paid_by_project(db, last)
    paid_before = distribution.paid_by_project(db, first - timedelta(days=1))
    # A period from the first day of anything counted (a machine's day, a partner's part, a
    # shared expense) to today is the whole history: its figures are the from-the-start ones.
    books_from = memo.remember(db, "books_from", lambda: db.scalar(select(func.least(
        select(func.min(DailyDevicePnl.day)).scalar_subquery(),
        select(func.min(PartnerAllocation.day)).scalar_subquery(),
        select(func.min(Expense.incurred_on)).where(Expense.voided_at.is_(None))
        .scalar_subquery()))))
    everything = last >= today and (books_from is None or first <= books_from)
    whole_history = everything
    rows: dict[int, dict[str, Any]] = {}
    keys = ("revenue", "fees", "electricity", "expenses", "net", "paid", "price_diff", "owed",
            "contributed")
    diffs = coin_value.price_changes(db)

    def row(pid: int) -> dict[str, Any]:
        return rows.setdefault(
            pid,
            {"id": pid, "name": names[pid], "unconfirmed": False, "projects": [],
             **dict.fromkeys((*keys, "all_net", "all_paid", "estimated", "estimated_owed",
                              "electricity_bill", "electricity_bill_owed"), ZERO)},
        )

    projects, electricity = [], []
    recent_days: dict[int, set[date]] = defaultdict(set)
    recent_net: dict[int, Decimal] = defaultdict(lambda: ZERO)
    raw: dict[int, Decimal] = defaultdict(lambda: ZERO)  # capital before the page's cents
    # The net of the projects in the current figures, for the recovery (an archived project's
    # capital and what it made are out of it).
    current_net: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for project in book_projects(db, kind):
        current = project.archived_at is None
        shown = current or listed(db, project)
        marks = {"archived_at": project.archived_at, "deleted_at": project.deleted_at}
        fixed = _whole(db, project, today)
        assets, totals, earned = fixed["assets"], fixed["totals"], fixed["earned"]
        percents = ownership._stored_percentages(totals) if totals else {}  # noqa: SLF001
        whole, month = fixed["whole"], fixed["month"]
        period = whole if everything else _money_flow(db, project.id, assets, first,
                                                       min(last, today))
        waiting = whole["mining_unconfirmed"] >= Decimal("0.005")
        in_period: dict[int, dict[str, Decimal]] = {}
        recent: dict[int, tuple[Decimal, frozenset[date]]] = defaultdict(
            lambda: (ZERO, frozenset()))
        for pid, (total, seen) in fixed["recent"].items():
            recent[pid] = (total, seen)
            if current:
                recent_net[pid] += total
                recent_days[pid] |= seen
        for pid, amount in totals.items():
            if current:
                row(pid)["contributed"] += amount
                raw[pid] += amount
            else:
                row(pid)
        for pid, *values in db.execute(
            select(
                PartnerAllocation.partner_id,
                func.sum(PartnerAllocation.revenue_usd),
                func.sum(PartnerAllocation.fees_usd),
                func.sum(PartnerAllocation.electricity_usd),
                func.sum(PartnerAllocation.expenses_usd),
                func.sum(PartnerAllocation.net_usd),
            )
            .where(
                PartnerAllocation.asset_id.in_(assets or [-1]),
                PartnerAllocation.nature == DistributionNature.REALIZED,
                PartnerAllocation.day >= first,
                PartnerAllocation.day <= last,
            )
            .group_by(PartnerAllocation.partner_id)
        ):
            figures = dict(
                zip(("revenue", "fees", "electricity", "expenses", "net"), values, strict=True)
            )
            in_period[pid] = figures
            for key, value in figures.items():
                row(pid)[key] += value
        # The part of the revenue (period) and of what is owed (all time) that is mining
        # estimated from an entered hashrate, by the path the money took (the card that earned it,
        # its owners that day); what is owed of it is capped below at the unpaid balance.
        estimated_owed = fixed["estimated_owed"]
        estimated = estimated_owed if everything else distribution.estimated_by_partner(
            db, assets, first, min(last, today))
        # Their part of a real bill's gap: in the period (inside their electricity and net) and
        # from the start (inside what they are owed).
        billed_owed = fixed["billed_owed"]
        billed = billed_owed if everything else electricity_bill.by_partner(db, assets, first,
                                                                             last)
        moved = coin_value.for_project(diffs, project.id)
        for pid in set(totals) | set(earned) | set(in_period) | {p for p, v in moved.items() if v}:
            entry = row(pid)
            received = paid_now.get(pid, {}).get(project.id, ZERO)
            entry["price_diff"] += moved.get(pid, ZERO)
            entry["all_net"] += earned.get(pid, ZERO)
            if current:
                current_net[pid] += earned.get(pid, ZERO)
            entry["all_paid"] += received
            entry["owed"] += earned.get(pid, ZERO) + moved.get(pid, ZERO) - received
            entry["paid"] += paid_to_end.get(pid, {}).get(project.id, ZERO) - paid_before.get(
                pid, {}
            ).get(project.id, ZERO)
            entry["unconfirmed"] = entry["unconfirmed"] or waiting
            entry["estimated"] += estimated.get(pid, ZERO)
            entry["estimated_owed"] += estimated_owed.get(pid, ZERO)
            entry["electricity_bill"] += billed.get(pid, ZERO)
            entry["electricity_bill_owed"] += billed_owed.get(pid, ZERO)
            if not shown:  # deleted and settled: its money stays in the totals, off the list
                continue
            entry["projects"].append(
                {
                    "id": project.id,
                    "name": project.name,
                    **marks,
                    "percent": percents.get(pid, ZERO),
                    "contributed": totals.get(pid, ZERO),
                    **dict.fromkeys(("revenue", "fees", "electricity", "expenses", "net"), ZERO),
                    **in_period.get(pid, {}),
                    "month_net": month.get(pid, ZERO),
                    "total_net": earned.get(pid, ZERO),
                    "paid_total": received,
                    "price_diff": moved.get(pid, ZERO),
                    "owed": earned.get(pid, ZERO) + moved.get(pid, ZERO) - received,
                    "estimated": estimated.get(pid, ZERO),
                    "estimated_owed": estimated_owed.get(pid, ZERO),
                    "electricity_bill": billed.get(pid, ZERO).quantize(CENT),
                    "electricity_bill_owed": billed_owed.get(pid, ZERO).quantize(CENT),
                    "recovery": _recovery(totals.get(pid, ZERO), earned.get(pid, ZERO),
                                          recent[pid][0], len(recent[pid][1])),
                }
            )
        if not shown:
            continue
        projects.append(
            {
                "id": project.id,
                "name": project.name,
                **marks,
                # An archived project's capital is out of the side's capital and its shares.
                "capital_usd": sum(totals.values(), ZERO) if current else ZERO,
                "partners": [
                    {"id": pid, "name": names[pid], "percent": percents.get(pid, ZERO),
                     "contributed_usd": amount}
                    for pid, amount in totals.items()
                ],
            }
        )
        settled = fixed["settled"]
        # The cost is the real bill over the periods a bill covers: the panel's figure plus the
        # gap as it landed on the partners, so it is what their electricity adds up to.
        gap = fixed["gap"] if everything else electricity_bill.gap_usd(db, assets, first, last)
        cost = period["electricity"] + gap
        electricity.append(
            {
                "project_id": project.id,
                "project": project.name,
                **marks,
                "kwh": period["kwh"],
                "cost_usd": cost,
                "panel_cost_usd": period["electricity"],
                "gap_usd": gap,
                "per_partner_usd": cost / len(totals) if totals else ZERO,
                "partners": len(totals),
                "paid_usd": distribution.electricity_paid(db, project.id, first, last),
                "due_usd": whole["electricity"] + fixed["gap"] - settled,
            }
        )
    partners = sorted(rows.values(), key=lambda r: r["id"])
    # What each partner is really charged for a project's electricity, as their invoice says: one
    # paying their own price pays less than an equal part, and the rest is charged to nobody (the
    # owner's rule of 2026-11-27). Shown instead of an equal split, so every page gives one price.
    charged: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for entry in partners:
        for share in entry["projects"]:
            charged[share["id"]].append({"id": entry["id"], "name": entry["name"],
                                         "usd": share.get("electricity", ZERO)})
    for line in electricity:
        line["charged"] = charged.get(line["project_id"], [])
        line["uncharged_usd"] = line["cost_usd"] - sum((c["usd"] for c in line["charged"]), ZERO)
    for entry in partners:
        entry["recovery"] = _recovery(raw[entry["id"]], current_net[entry["id"]],
                                      recent_net[entry["id"]], len(recent_days[entry["id"]]))
    moved = any(entry["price_diff"] != 0 for entry in partners)
    # The period is everyone's whole history (the "all" view): its net and paid are the ones the
    # owed figure comes from.
    everything = all(entry["net"] == entry["all_net"] and entry["paid"] == entry["all_paid"]
                     for entry in partners)
    plain = {entry["id"]: abs(entry["net"] - entry["revenue"] + sum(
        (entry[k] for k in COST_KEYS), ZERO)) < Decimal("1e-6") for entry in partners}
    # Every digit, before the cents: what the side's figures hold beyond the partners' rows.
    raw_rows = {k: sum((entry[k] for entry in partners), ZERO) for k in SIDE_KEYS}
    _to_cents(partners, keys)
    _due_in_cents(partners, "all_net", "all_paid", "price_diff", "owed", moved)
    if everything and not moved:
        # No price change to show: net - paid is the owed figure to the cent in each row. The odd
        # cent moves into the net (and its income), never into what is owed.
        for entry in partners:
            entry["net"], entry["paid"] = entry["all_net"], entry["all_paid"]
            if plain[entry["id"]]:
                entry["revenue"] = entry["net"] + sum((entry[k] for k in COST_KEYS), ZERO)
    for entry in partners:
        del entry["all_net"], entry["all_paid"]
    # Each project's dues to the cent the same way, across its partners, so a project's due ring
    # adds up to the dues it shows.
    per_project: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for entry in partners:
        for share in entry["projects"]:
            per_project[share["id"]].append(share)
    for shares in per_project.values():
        _due_in_cents(shares, "total_net", "paid_total", "price_diff", "owed")
    for entry in partners:
        entry["electricity_bill"] = entry["electricity_bill"].quantize(CENT)
        entry["electricity_bill_owed"] = entry["electricity_bill_owed"].quantize(CENT)
        entry["estimated"] = entry["estimated"].quantize(CENT)
        for share in entry["projects"]:
            share["estimated"] = share["estimated"].quantize(CENT)
            _cap_estimated_owed(share)
        entry["estimated_owed"] = sum((sh["estimated_owed"] for sh in entry["projects"]), ZERO)
        _cap_estimated_owed(entry)
    raw_side = side_figures(db, kind, first, min(last, today))
    raw_moved = _period_price_diff(db, {p.id for p in book_projects(db, kind)}, first,
                                   min(last, today), whole_history)
    real = {k: abs(raw_side[k] - raw_rows[k] - (raw_moved if k in ("revenue", "net") else ZERO))
            >= HALF_CENT for k in SIDE_KEYS}
    # To the cent as the pages show money (half up); `reconcile` settles the cents with the rows.
    side = {k: raw_side[k].quantize(CENT, rounding=ROUND_HALF_UP) for k in SIDE_KEYS}
    statement = {
        "from": first,
        "to": last,
        "partners": partners,
        "totals": {k: sum((r[k] for r in partners), ZERO)
                   for k in (*keys, "estimated", "estimated_owed", "electricity_bill",
                             "electricity_bill_owed")},
        # The totals row (the side's own figures, as the overview's hero) and what the partners'
        # rows leave out of it (`reconcile`).
        "side": side,
        "price_diff": raw_moved.quantize(CENT, rounding=ROUND_HALF_UP),
        "projects": projects,
        "electricity": electricity,
        "electricity_payments": [
            {"id": e.id, "project_id": e.project_id, "amount_usd": e.amount_usd,
             "paid_on": e.paid_on, "reference": e.reference, "voided_at": e.voided_at}
            for e in db.scalars(
                select(ElectricityPayment)
                .where(ElectricityPayment.project_id.in_([p["id"] for p in projects] or [-1]))
                .order_by(ElectricityPayment.paid_on.desc(), ElectricityPayment.id.desc())
            )
        ],
    }
    reconcile(statement, real)
    return statement


def pay_electricity(
    db: Session,
    ctx: AuditContext,
    project: Project,
    on: date,
    amount: Decimal | None = None,
    reference: str | None = None,
) -> ElectricityPayment:
    """With no amount, what's due is paid and its counter goes to zero. A real bill can differ from
    the panel's reckoning, so an amount may be more than that."""
    if on > accounting.business_today(db):
        raise ProjectError("a date in the future")
    today = accounting.business_today(db)
    assets = distribution.project_asset_ids(db, project.id)
    due = _money_flow(db, project.id, assets, None, today)["electricity"]
    due += electricity_bill.gap_usd(db, assets)  # a real bill's period costs the bill
    due -= distribution.electricity_paid(db, project.id)
    value = due if amount is None else amount
    if value <= 0:
        raise ProjectError("no electricity is due")
    row = ElectricityPayment(
        project_id=project.id, amount_usd=value, paid_on=on, reference=reference,
        created_by=ctx.user_id,
    )
    db.add(row)
    db.flush()
    audit.record(db, ctx, "create", "electricity_payment", row.id, None, audit.snapshot(row))
    return row


def overview(db: Session, kind: str = "gpu") -> dict[str, Any]:
    """One side of the panel only: nothing here adds graphics cards and ASIC machines together."""
    today = accounting.business_today(db)
    balances = {b["partner_id"]: b for b in distribution.partner_balances(db, today)}
    paid = distribution.paid_by_project(db, today)
    projects = active_projects(db, kind)
    contributed: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for project in projects:
        for pid, amount in _totals(db, project.id).items():
            contributed[pid] += amount
    diffs = coin_value.price_changes(db)
    views = [_project_view(db, p, balances, paid, today, diffs) for p in projects]
    assignable = _assignable(db, kind)
    nobody = _earning_for_nobody(db, kind)
    earned: dict[int, Decimal] = defaultdict(lambda: ZERO)
    received: dict[int, Decimal] = defaultdict(lambda: ZERO)
    moved: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for view in views:
        for partner in view["partners"]:
            earned[partner["id"]] += partner["net_usd"]
            received[partner["id"]] += partner["paid_out_usd"]
            moved[partner["id"]] += partner["price_diff_usd"]
    partners = []
    for pid in sorted(set(contributed) | set(earned)):
        partners.append(
            {
                "id": pid,
                "name": balances[pid]["name"],
                "contributed_usd": contributed[pid],
                "net_usd": earned[pid],
                "paid_out_usd": received[pid],
                "price_diff_usd": moved[pid],
                "balance_usd": earned[pid] + moved[pid] - received[pid],
            }
        )
    # The figures above keep every digit; these are the cents the page shows.
    shown = [{"net": p["net_usd"], "paid": p["paid_out_usd"], "owed": p["balance_usd"],
              "price_diff": p["price_diff_usd"]} for p in partners]
    _due_in_cents(shown, "net", "paid", "price_diff", "owed")
    for partner, cents in zip(partners, shown, strict=True):
        partner["shown"] = cents
    return {
        "projects": views,
        "capital_usd": sum(contributed.values(), ZERO),
        "all_time": _sum_flows([v["all_time"] for v in views]),
        "month": _sum_flows([v["month"] for v in views]),
        "partners": partners,
        "wallet_project_id": _wallet_project(db) if kind == "gpu" else None,
        "assignable": assignable,
        # Machines whose earnings go, in part, to nobody until the owner places them.
        "unassigned": [a for a in assignable if a["kind"] == "device" and a["id"] in nobody],
        "has_tariff": cfg_service.tariff_on(db, today, kind) is not None,
        # The «المؤرشفة (n)» link: archived ones, and deleted ones still owed on (`archived`).
        "archived_count": len(_archived(db, kind)),
    }


def _archived(db: Session, kind: str) -> list[Project]:
    return [p for p in book_projects(db, kind) if p.archived_at is not None and listed(db, p)]


def archived(db: Session, kind: str = "gpu") -> dict[str, Any]:
    """GET /api/projects?archived=1: the archived projects (restorable) and the deleted ones that
    still have money owed on them, newest first, each as the capital list shows a project."""
    today = accounting.business_today(db)
    balances = {b["partner_id"]: b for b in distribution.partner_balances(db, today)}
    paid = distribution.paid_by_project(db, today)
    diffs = coin_value.price_changes(db)
    rows = sorted(_archived(db, kind), key=lambda p: (p.archived_at, p.id), reverse=True)
    return {"kind": kind, "archived": True,
            "projects": [_project_view(db, p, balances, paid, today, diffs) for p in rows]}

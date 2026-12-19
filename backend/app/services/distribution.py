"""Profit distribution to partners, partner transactions and balances.

1. Each device's daily result is split between its assets: a card that has its own asset
   receives 1/N of the device result (N = cards installed that day); the rest goes to the
   device asset. A partner who funded one card therefore never shares in other devices.
2. shared_pool expenses are charged to their pool asset.
3. Each asset's result is split across the ownership version in force that day with the
   largest-remainder method at storage precision (8 dp), so partner amounts always sum to
   exactly the asset amount. Display rounding happens only in the UI/report layer.
   Income goes by ownership. Electricity and expenses come off every partner of the asset
   equally, however much each put in, on every day (on 2026-11-27 the owner took back the split
   of electricity by ownership they had asked for on 2026-11-26). A partner with their own
   electricity price (`partner_price`, the owner's rules of 2026-11-27: for the asset's project,
   or for all their projects) pays their equal part of the asset's kWh at it instead of their
   part of the real cost, from the day it is set; the gap is charged to nobody, so the others'
   figures and the project's own electricity cost don't move.
4. A project's real electricity bill (`electricity_bill`, the owner's rules of 2026-11-27): on the
   bill's last day, the gap between it and the panel's figure for its period is charged (or, when
   the bill is lower, credited) to the partners ticked on it, by their share of the project, on
   their allocation of the project's pool asset: in electricity and net, and in
   `electricity_bill_usd`. That asset's partner rows then differ from its result by the gap, which
   the bill table and the reports add (`electricity_bill.gap_usd`).
5. Realized (actual) and estimated results are written as separate rows and never mixed.
   Loss policy applies to realized results: "allocate" shares losses by ownership;
   "carry_forward" hands out nothing on a day the asset loses (the loss is carried) and, on a day
   in profit, first pays back what is carried: the partners' rows are worked out as under
   "allocate" (equal electricity, own prices), then the amount paid back comes off each by
   ownership.
Recomputing a day replaces that day's allocation rows (idempotent). An entry that changes the
books recomputes every day from its date to today (`refresh_from`), however far back.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO, allocate, fixed, to_decimal
from app.core.timeutil import utcnow
from app.models import (
    Asset,
    Contribution,
    DailyDevicePnl,
    Device,
    DeviceGpu,
    ElectricityPayment,
    Expense,
    Partner,
    PartnerAllocation,
    PartnerElectricityPrice,
    PartnerTransaction,
    Project,
)
from app.models.common import (
    AssetKind,
    DeviceType,
    DistributionNature,
    ExpenseAllocation,
    WithdrawalKind,
)
from app.services import accounting, audit, electricity_bill, memo, ownership, partner_price
from app.services.accounting import STORE_QUANTUM
from app.services.audit import AuditContext

MANAGED = "managed:project"  # an asset the projects page keeps, not one split by hand
# A card asset the panel made before cards routed themselves to projects, still with no project
# when that release was installed (migration 0026). It waits for the owner: never routed by
# itself, and until it has a project its part stays with the machine's owners, as before.
MANAGED_LEGACY = "managed:project:legacy"
MANAGED_NOTES = (MANAGED, MANAGED_LEGACY)

COMPONENTS = ("revenue", "fees", "electricity", "expenses", "net")


@dataclass
class AssetDay:
    actual: dict[str, Decimal] = field(default_factory=lambda: dict.fromkeys(COMPONENTS, ZERO))
    estimate_net: Decimal = ZERO
    # The kWh behind `actual["electricity"]`; a machine whose revenue came net of electricity
    # adds none, since its power is paid already.
    kwh: Decimal = ZERO


@dataclass
class DayDistribution:
    assets: dict[int, AssetDay]
    unallocated: list[dict[str, Any]]


def _device_components(p: DailyDevicePnl) -> dict[str, Decimal]:
    return {
        "revenue": p.rental_revenue_actual + p.mining_revenue_actual + p.mining_revenue_unconfirmed,
        "fees": p.fees,
        "electricity": p.electricity_cost,
        "expenses": p.other_expenses,
        "net": p.net_profit_actual,
    }


def _split(amount: Decimal, weights: dict[Any, Decimal]) -> dict[Any, Decimal]:
    return allocate(amount.quantize(STORE_QUANTUM), weights, quantum=STORE_QUANTUM)


def _asset_maps(db: Session) -> tuple[dict[int, int], dict[int, int]]:
    """A card the panel added but no project holds yet has no owners: its part of the machine
    stays with the machine's owners instead of going to nobody."""
    device_assets, card_assets = memo.remember(db, "asset_maps", lambda: _read_asset_maps(db))
    return dict(device_assets), dict(card_assets)


def _read_asset_maps(db: Session) -> tuple[dict[int, int], dict[int, int]]:
    device_assets = {a.device_id: a.id for a in db.scalars(
        select(Asset).where(Asset.kind == AssetKind.DEVICE, Asset.archived_at.is_(None)))}
    card_assets = {a.device_gpu_id: a.id for a in db.scalars(
        select(Asset).where(
            Asset.kind == AssetKind.GPU_CARD, Asset.archived_at.is_(None),
            Asset.project_id.is_not(None) | Asset.notes.is_(None)
            | Asset.notes.not_in(MANAGED_NOTES)))}
    return device_assets, card_assets


def _device_weights(db: Session, device_id: int, day: date, device_assets: dict[int, int],
                    card_assets: dict[int, int]) -> dict[str, Decimal]:
    """Who receives a device's result that day: each card with its own asset gets 1/N, the rest
    goes to the device asset. Target "device" means nobody owns that part yet."""
    cards = db.scalars(select(DeviceGpu.id).where(
        DeviceGpu.device_id == device_id,
        (DeviceGpu.installed_on.is_(None)) | (DeviceGpu.installed_on <= day),
        (DeviceGpu.removed_on.is_(None)) | (DeviceGpu.removed_on > day),
    ).order_by(DeviceGpu.id)).all()
    return _weights_of(device_id, cards, device_assets, card_assets)


def weights_by_row(db: Session, rows: list[DailyDevicePnl]) -> dict[int, dict[str, Decimal]]:
    """{pnl row id: `_device_weights` of that device-day}, reading the cards once for all rows."""
    device_assets, card_assets = _asset_maps(db)
    cards: dict[int, list[DeviceGpu]] = defaultdict(list)
    for c in db.scalars(select(DeviceGpu).where(
            DeviceGpu.device_id.in_({r.device_id for r in rows} or {-1})).order_by(DeviceGpu.id)):
        cards[c.device_id].append(c)
    return {r.id: _weights_of(r.device_id, [
        c.id for c in cards[r.device_id]
        if (c.installed_on is None or c.installed_on <= r.day)
        and (c.removed_on is None or c.removed_on > r.day)], device_assets, card_assets)
        for r in rows}


def _weights_of(device_id: int, cards: list[int], device_assets: dict[int, int],
                card_assets: dict[int, int]) -> dict[str, Decimal]:
    weights: dict[str, Decimal] = {}
    for card_id in cards:
        target = f"asset:{card_assets[card_id]}" if card_id in card_assets else "device"
        weights[target] = weights.get(target, ZERO) + 1
    if not weights:
        weights = {"device": Decimal(1)}
    if "device" in weights and device_id in device_assets:
        weights[f"asset:{device_assets[device_id]}"] = (
            weights.pop("device") + weights.get(f"asset:{device_assets[device_id]}", ZERO))
    return weights


def project_asset_ids(db: Session, project_id: int) -> set[int]:
    return set(memo.remember(db, ("project_assets", project_id), lambda: set(db.scalars(
        select(Asset.id).where(Asset.project_id == project_id, Asset.archived_at.is_(None))))))


def project_device_ids(db: Session, project_id: int) -> set[int]:
    """Devices a project holds whole or in part (through one of their cards)."""
    return set(memo.remember(db, ("project_devices", project_id),
                             lambda: _read_project_device_ids(db, project_id)))


def _read_project_device_ids(db: Session, project_id: int) -> set[int]:
    assets = db.scalars(select(Asset).where(
        Asset.project_id == project_id, Asset.archived_at.is_(None))).all()
    ids = {a.device_id for a in assets if a.device_id is not None}
    cards = [a.device_gpu_id for a in assets if a.device_gpu_id is not None]
    if cards:
        ids |= set(db.scalars(select(DeviceGpu.device_id).where(DeviceGpu.id.in_(cards))))
    return ids


def kind_device_ids(db: Session, kind: str) -> set[int]:
    wanted = DeviceType.ASIC if kind == "asic" else DeviceType.GPU_RIG
    return set(memo.remember(db, ("kind_devices", wanted), lambda: set(db.scalars(
        select(Device.id).where(Device.device_type == wanted)))))


def kind_asset_ids(db: Session, kind: str) -> set[int]:
    """Everything owned on one side of the panel: its projects' assets and its devices' assets."""
    return set(memo.remember(db, ("kind_assets", kind), lambda: _read_kind_asset_ids(db, kind)))


def _read_kind_asset_ids(db: Session, kind: str) -> set[int]:
    in_projects = select(Project.id).where(Project.kind == kind)
    ids = set(db.scalars(select(Asset.id).where(Asset.project_id.in_(in_projects))))
    devices = kind_device_ids(db, kind)
    ids |= set(db.scalars(select(Asset.id).where(Asset.device_id.in_(devices or [-1]))))
    cards = select(DeviceGpu.id).where(DeviceGpu.device_id.in_(devices or [-1]))
    ids |= set(db.scalars(select(Asset.id).where(Asset.device_gpu_id.in_(cards))))
    return ids


def project_fractions(db: Session, rows: list[DailyDevicePnl], asset_ids: set[int]
                      ) -> dict[int, Decimal]:
    """{pnl row id: the part of that device-day belonging to these assets}."""
    targets = {f"asset:{a}" for a in asset_ids}
    out: dict[int, Decimal] = {}
    by_row = weights_by_row(db, rows)  # the cards read once, not once per device-day
    for row in rows:
        weights = by_row[row.id]
        total = sum(weights.values(), ZERO)
        out[row.id] = sum((w for t, w in weights.items() if t in targets), ZERO) / total
    return out


def asset_results(db: Session, day: date) -> DayDistribution:
    assets: dict[int, AssetDay] = defaultdict(AssetDay)
    unallocated: list[dict[str, Any]] = []
    rows = list(db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.day == day)
                           .order_by(DailyDevicePnl.device_id)))
    by_row = weights_by_row(db, rows) if rows else {}  # the cards read once for the day

    for pnl in rows:
        weights = by_row[pnl.id]
        comps = _device_components(pnl)
        split = {k: _split(v, weights) for k, v in comps.items()}
        est = _split(pnl.net_profit_estimate, weights)
        kwh = _split(ZERO if pnl.electricity_already_netted
                     else pnl.energy_kwh_measured + pnl.energy_kwh_estimated, weights)
        for target in weights:
            if target == "device":
                unallocated.append({"device_id": pnl.device_id, "reason": "device_has_no_asset",
                                    "net_actual": fixed(split["net"][target]),
                                    "net_estimate": fixed(est[target])})
                continue
            asset_id = int(target.split(":")[1])
            for k in COMPONENTS:
                assets[asset_id].actual[k] += split[k][target]
            assets[asset_id].estimate_net += est[target]
            assets[asset_id].kwh += kwh[target]

    for exp in db.scalars(select(Expense).where(
            Expense.incurred_on == day, Expense.voided_at.is_(None),
            Expense.allocation == ExpenseAllocation.SHARED_POOL)):
        a = assets[exp.asset_id]
        a.actual["expenses"] += exp.amount_usd
        a.actual["net"] -= exp.amount_usd
        a.estimate_net -= exp.amount_usd
    return DayDistribution(dict(assets), unallocated)


def carried_losses(db: Session, day: date) -> dict[int, Decimal]:
    """{asset: its realized losses before `day` not yet recovered} (carry_forward policy). Every
    earlier device-day is read once and split to its assets as `asset_results` splits it; a day
    with nothing on an asset changes nothing, so only the days with results are walked."""
    rows = list(db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.day < day)))
    nets: dict[int, dict[date, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    by_row = weights_by_row(db, rows) if rows else {}
    for row in rows:
        for target, part in _split(row.net_profit_actual, by_row[row.id]).items():
            if target != "device":
                nets[int(target.split(":")[1])][row.day] += part
    for exp in db.scalars(select(Expense).where(
            Expense.incurred_on < day, Expense.voided_at.is_(None),
            Expense.allocation == ExpenseAllocation.SHARED_POOL)):
        nets[exp.asset_id][exp.incurred_on] -= exp.amount_usd
    out: dict[int, Decimal] = {}
    for asset_id, by_day in nets.items():
        loss = ZERO
        for d in sorted(by_day):
            net = by_day[d]
            loss = loss - net if net < 0 else loss - min(loss, net)
        out[asset_id] = loss
    return out


def carried_loss_before(db: Session, asset_id: int, day: date) -> Decimal:
    """Unrecovered realized losses of one asset before `day` (carry_forward policy)."""
    return carried_losses(db, day).get(asset_id, ZERO)


def _after_costs(net: Decimal, costs: Decimal, weights: dict[int, Decimal],
                 cost_of: dict[int, Decimal]) -> dict[int, Decimal]:
    """What's left before costs goes by ownership, then each pays their equal part."""
    before = _split(net + costs, weights)
    return {pid: before[pid] - cost_of[pid] for pid in weights}


def _own_prices(db: Session, day: date) -> Callable[[int, int | None], Decimal | None]:
    """Each partner's own price in USD per kWh on `day` in a project (None: a card in no project,
    which only an "all" price reaches); None: the tariff. Read once a partner and project."""
    priced = db.scalar(select(func.count()).select_from(PartnerElectricityPrice).where(
        PartnerElectricityPrice.effective_from <= day))
    cache: dict[tuple[int, int | None], Decimal | None] = {}

    def price_of(pid: int, project_id: int | None) -> Decimal | None:
        if not priced:
            return None
        if (pid, project_id) not in cache:
            cache[pid, project_id] = partner_price.usd_per_kwh_on(db, pid, day, project_id)
        return cache[pid, project_id]

    return price_of


def estimated_by_partner(db: Session, assets: set[int], first: date | None, last: date
                         ) -> dict[int, Decimal]:
    """{partner id: their part of the mining estimated from an entered hashrate} on these assets
    over [first, last], along the path the money takes in `distribute_day`: each device-day's
    estimate split over its cards (`weights_by_row`), each asset-day's part by the ownership in
    force that day. A partner who doesn't own the card that earned it gets nothing of it."""
    query = select(DailyDevicePnl).where(
        DailyDevicePnl.day <= last,
        DailyDevicePnl.inputs.has_key("mining_estimate_from_hashrate"))
    if first is not None:
        query = query.where(DailyDevicePnl.day >= first)
    rows = [r for r in db.scalars(query) if r.mining_estimate_hashrate > 0]
    if not rows or not assets:
        return {}
    per_asset_day: dict[tuple[int, date], Decimal] = defaultdict(lambda: ZERO)
    by_row = weights_by_row(db, rows)
    for row in rows:
        for target, part in _split(row.mining_estimate_hashrate, by_row[row.id]).items():
            if target != "device" and int(target.split(":")[1]) in assets:
                per_asset_day[int(target.split(":")[1]), row.day] += part
    out: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for (asset_id, day), amount in per_asset_day.items():
        shares = ownership.ownership_on(db, asset_id, day)
        if not shares:
            continue
        for pid, part in _split(amount, {sh.partner_id: sh.percent for sh in shares}).items():
            out[pid] += part
    return dict(out)


def distribute_day(db: Session, day: date, loss_policy: str) -> DayDistribution:
    db.execute(delete(PartnerAllocation).where(PartnerAllocation.day == day))
    result = asset_results(db, day)
    price_of = _own_prices(db, day)
    project_of = dict(db.execute(select(Asset.id, Asset.project_id).where(
        Asset.id.in_(list(result.assets) or [-1]))).all())
    made: dict[tuple[int, int, DistributionNature], PartnerAllocation] = {}
    carried: dict[int, Decimal] | None = None  # read once a day, when a profit needs it
    for asset_id, res in sorted(result.assets.items()):
        shares = ownership.ownership_on(db, asset_id, day)
        if not shares:
            result.unallocated.append({"asset_id": asset_id, "reason": "no_ownership_version",
                                       "net_actual": fixed(res.actual["net"]),
                                       "net_estimate": fixed(res.estimate_net)})
            continue
        weights = {s.partner_id: s.percent for s in shares}
        share_ids = {s.partner_id: s.id for s in shares}

        equal = {pid: Decimal(1) for pid, weight in weights.items() if weight > 0} or weights
        parts = {k: _split(res.actual[k], weights) for k in ("revenue", "fees")}
        parts["electricity"] = _split(res.actual["electricity"], equal)
        at_tariff: dict[int, Decimal] = {}
        total_power = sum(equal.values(), ZERO)
        for pid in weights:
            price = price_of(pid, project_of.get(asset_id))
            if price is not None and total_power > 0:
                at_tariff[pid] = parts["electricity"].get(pid, ZERO)
                parts["electricity"][pid] = (
                    res.kwh * equal.get(pid, ZERO) / total_power * price).quantize(STORE_QUANTUM)
        parts["expenses"] = _split(res.actual["expenses"], equal)
        costs = res.actual["electricity"] + res.actual["expenses"]
        cost_of = {pid: parts["electricity"].get(pid, ZERO) + parts["expenses"].get(pid, ZERO)
                   for pid in weights}

        # `costs` stays the real total: before costs goes by ownership, then each takes off their
        # own, so a priced partner keeps the gap and nobody else pays it.
        net_parts = _after_costs(res.actual["net"], costs, weights, cost_of)
        if loss_policy == "carry_forward":
            # Holding back is a question about the asset: a day at a loss hands out nothing (the
            # loss is carried); a day in profit first pays back what is carried, taken off each
            # partner by ownership, after the same costs as under "allocate".
            if res.actual["net"] < 0:
                net_parts = dict.fromkeys(weights, ZERO)
            else:
                if carried is None:
                    carried = carried_losses(db, day)
                held = min(carried.get(asset_id, ZERO), res.actual["net"])
                if held > 0:
                    back = _split(held, weights)
                    net_parts = {pid: net_parts[pid] - back[pid] for pid in weights}
        est_parts = _after_costs(res.estimate_net, costs, weights, cost_of)
        for pid in weights:
            made[asset_id, pid, DistributionNature.REALIZED] = PartnerAllocation(
                day=day, asset_id=asset_id, partner_id=pid, ownership_share_id=share_ids[pid],
                nature=DistributionNature.REALIZED, percent=weights[pid],
                revenue_usd=parts["revenue"][pid], fees_usd=parts["fees"][pid],
                electricity_usd=parts["electricity"].get(pid, ZERO),
                expenses_usd=parts["expenses"].get(pid, ZERO),
                electricity_tariff_usd=at_tariff.get(pid), electricity_bill_usd=ZERO,
                net_usd=net_parts[pid])
            made[asset_id, pid, DistributionNature.ESTIMATED] = PartnerAllocation(
                day=day, asset_id=asset_id, partner_id=pid, ownership_share_id=share_ids[pid],
                nature=DistributionNature.ESTIMATED, percent=weights[pid], net_usd=est_parts[pid],
                electricity_bill_usd=ZERO)
    _land_bills(db, day, made)
    db.add_all(made.values())
    db.flush()
    return result


def _land_bills(db: Session, day: date,
                made: dict[tuple[int, int, DistributionNature], PartnerAllocation]) -> None:
    """Each ticked partner's part of the gap of a bill ending today, on their rows of the
    project's pool (made here when the pool had no result today). The realized row carries it in
    electricity, net and `electricity_bill_usd`; the estimated one in its net, as any cost."""
    for asset_id, pid, part, percent in electricity_bill.parts_on(db, day):
        for nature in (DistributionNature.REALIZED, DistributionNature.ESTIMATED):
            row = made.get((asset_id, pid, nature))
            if row is None:
                share = next((s for s in ownership.ownership_on(db, asset_id, day)
                              if s.partner_id == pid), None)
                row = made[asset_id, pid, nature] = PartnerAllocation(
                    day=day, asset_id=asset_id, partner_id=pid,
                    ownership_share_id=share.id if share else None, nature=nature,
                    percent=share.percent if share else percent, revenue_usd=ZERO, fees_usd=ZERO,
                    electricity_usd=ZERO, expenses_usd=ZERO, net_usd=ZERO,
                    electricity_bill_usd=ZERO)
            row.net_usd -= part
            if nature is DistributionNature.REALIZED:
                row.electricity_usd += part
                row.electricity_bill_usd += part


def recompute_range(db: Session, ctx: AuditContext, first: date, last: date,
                    now: datetime | None = None) -> dict[str, Any]:
    """Recompute device P&L and partner allocations for every day in [first, last]."""
    if last < first:
        raise ValueError("end date before start date")
    days = device_rows = 0
    unallocated: list[dict[str, Any]] = []
    flagged: dict[str, int] = defaultdict(int)
    d = first
    while d <= last:
        day_ctx = accounting.make_day_context(db, d, now)
        rows = accounting.compute_day(db, d, now, day_ctx)
        dist = distribute_day(db, d, day_ctx.config.loss_policy)
        for r in rows:
            for f in r.inputs.get("flags", []):
                flagged[f] += 1
        unallocated += [{"day": d.isoformat(), **u} for u in dist.unallocated]
        days += 1
        device_rows += len(rows)
        d += timedelta(days=1)
    # A real bill's gap is reckoned on its period's last day from the panel's figure for the whole
    # period: when the range changed days of a period that ends after it, that day follows.
    for end in electricity_bill.ends_after(db, first, last):
        distribute_day(db, end, accounting.make_day_context(db, end, now).config.loss_policy)
    summary = {"from": first.isoformat(), "to": last.isoformat(), "days": days,
               "device_days": device_rows, "unallocated": unallocated, "flags": dict(flagged)}
    audit.record(db, ctx, "recompute", "accounting", None, None,
                 {k: summary[k] for k in ("from", "to", "days", "device_days")})
    return summary


def refresh_from(db: Session, ctx: AuditContext, first: date, max_days: int | None = None
                 ) -> None:
    """After an entry changes the books: every day from its date to today is recomputed at once
    (the sync pass only redoes the last few days), however far back it is, so an old expense,
    tariff, voided entry or hand-entered income always reaches the books. A future date redoes
    today only. `max_days` is ignored (kept for older callers): a cap would leave the days before
    it out of the books without a word."""
    del max_days
    today = accounting.business_today(db)
    recompute_range(db, ctx, min(first, today), today)


# ---------------------------------------------------------------- partner money movements


def record_transaction(db: Session, ctx: AuditContext, *, partner_id: int, kind: WithdrawalKind,
                       amount_usd: Decimal, occurred_on: date, reference: str | None = None,
                       notes: str | None = None, project_id: int | None = None,
                       due_month: date | None = None, month_due_usd: Decimal | None = None,
                       month_prices: dict[str, Any] | None = None) -> PartnerTransaction:
    """`due_month`, `month_due_usd` and `month_prices` only for a month's «تم الدفع»
    (dues.pay_month)."""
    amount = to_decimal(amount_usd)
    if amount == 0 or (amount < 0 and kind is not WithdrawalKind.ADJUSTMENT):
        raise ValueError("amount must be positive (negative only for adjustments)")
    row = PartnerTransaction(partner_id=partner_id, project_id=project_id, kind=kind,
                             amount_usd=amount,
                             occurred_on=occurred_on, reference=reference, notes=notes,
                             created_by=ctx.user_id, due_month=due_month,
                             month_due_usd=month_due_usd, month_prices=month_prices)
    db.add(row)
    db.flush()
    audit.record(db, ctx, "create", "partner_transaction", row.id, None, audit.snapshot(row))
    return row


def void_transaction(db: Session, ctx: AuditContext, row: PartnerTransaction, reason: str
                     ) -> PartnerTransaction:
    if row.voided_at is not None:
        raise ValueError("already voided")
    if not reason.strip():
        raise ValueError("a reason is required")
    row.voided_at, row.void_reason = utcnow(), reason.strip()
    db.flush()
    audit.record(db, ctx, "void", "partner_transaction", row.id, None,
                 {"void_reason": row.void_reason})
    return row


SETTLED = "settle:"  # the reference shared by the rows of one "paid" press


def owed_by_project(db: Session, partner_id: int, kind: str) -> dict[int, Decimal]:
    """{project on this side: what this partner is owed from it}, as the dashboard shows it."""
    from app.services import coin_value  # imports this module's callers

    paid = paid_by_project(db).get(partner_id, {})
    diffs = coin_value.price_changes(db)
    out = {}
    # An archived or deleted project whose money is kept (keeps_books) is still owed on.
    for project_id in db.scalars(select(Project.id).where(
            Project.kind == kind, Project.archived_at.is_(None) | Project.keeps_books.is_(True))
            .order_by(Project.id)):
        earned = db.scalar(select(func.coalesce(func.sum(PartnerAllocation.net_usd), 0)).where(
            PartnerAllocation.partner_id == partner_id,
            PartnerAllocation.asset_id.in_(project_asset_ids(db, project_id) or [-1]),
            PartnerAllocation.nature == DistributionNature.REALIZED))
        moved = diffs.get((partner_id, project_id), ZERO).quantize(STORE_QUANTUM)
        if earned or moved or project_id in paid:
            out[project_id] = earned + moved - paid.get(project_id, ZERO)
    return out


def settle_partner(db: Session, ctx: AuditContext, partner_id: int, kind: str, on: date,
                   amount: Decimal | None = None) -> list[PartnerTransaction]:
    """The "paid" button. With no amount the partner's counter goes to zero on this side, a project
    in the red included, since that loss came off what they took home. An amount pays off their
    projects in order, up to what each owes them. One press is one reference, undone as one."""
    from app.services import coin_value  # imports this module's callers

    if on > accounting.business_today(db):
        raise ValueError("a date in the future")
    owed = owed_by_project(db, partner_id, kind)
    total = sum(owed.values(), ZERO)
    if total <= 0:
        raise ValueError("nothing is owed to this partner")
    if amount is not None and amount > total:
        raise ValueError("that is more than is owed")
    reference = f"{SETTLED}{uuid4().hex}"
    pay = dict(owed)
    # Paying everything settles their coins at today's prices (services/coin_value.py).
    kept = coin_value.month_prices(db) if amount is None else None
    if amount is not None:
        pay, left = {}, amount
        for project_id, due in owed.items():
            take = min(max(due, ZERO), left)
            if take > 0:
                pay[project_id] = take
                left -= take
    rows = []
    for project_id, value in pay.items():
        if value:
            rows.append(record_transaction(
                db, ctx, partner_id=partner_id, project_id=project_id, amount_usd=value,
                kind=WithdrawalKind.SETTLEMENT if value > 0 else WithdrawalKind.ADJUSTMENT,
                occurred_on=on, reference=reference, month_prices=kept))
    return rows


def undo_transaction(db: Session, ctx: AuditContext, row: PartnerTransaction, reason: str
                     ) -> list[PartnerTransaction]:
    """Going back on a payment: it stays in the record, marked, and the money is owed again."""
    rows = [row]
    if row.reference and row.reference.startswith(SETTLED):
        rows = list(db.scalars(select(PartnerTransaction).where(
            PartnerTransaction.reference == row.reference,
            PartnerTransaction.voided_at.is_(None))))
    return [void_transaction(db, ctx, r, reason) for r in rows]


def electricity_paid(db: Session, project_id: int, first: date | None = None,
                     last: date | None = None) -> Decimal:
    query = select(func.coalesce(func.sum(ElectricityPayment.amount_usd), 0)).where(
        ElectricityPayment.project_id == project_id, ElectricityPayment.voided_at.is_(None))
    if first:
        query = query.where(ElectricityPayment.paid_on >= first)
    if last:
        query = query.where(ElectricityPayment.paid_on <= last)
    return db.scalar(query)


def undo_electricity_payment(db: Session, ctx: AuditContext, row: ElectricityPayment, reason: str
                             ) -> ElectricityPayment:
    if row.voided_at is not None:
        raise ValueError("already voided")
    row.voided_at, row.void_reason = utcnow(), reason
    db.flush()
    audit.record(db, ctx, "void", "electricity_payment", row.id, None, {"void_reason": reason})
    return row


def paid_by_project(db: Session, as_of: date | None = None
                    ) -> dict[int, dict[int | None, Decimal]]:
    """{partner: {project: what they've received from it}}. A payment that names no project pays
    off the partner's projects in order, up to what each has earned (by `as_of`, when given, so a
    past day's split doesn't move with later earnings); any excess stays on the last. None holds
    what belongs to no project, for a partner who isn't in one."""
    query = select(PartnerTransaction.partner_id, PartnerTransaction.project_id,
                   func.sum(PartnerTransaction.amount_usd)).where(
        PartnerTransaction.voided_at.is_(None)).group_by(
        PartnerTransaction.partner_id, PartnerTransaction.project_id)
    if as_of is not None:
        query = query.where(PartnerTransaction.occurred_on <= as_of)
    out: dict[int, dict[int | None, Decimal]] = defaultdict(dict)
    unnamed: dict[int, Decimal] = {}
    for partner_id, project_id, amount in db.execute(query):
        if project_id is None:
            unnamed[partner_id] = amount
        else:
            out[partner_id][project_id] = amount
    if not unnamed:
        return out
    active = select(Project.id).where(Project.archived_at.is_(None)
                                      | Project.keeps_books.is_(True))
    held: dict[int, set[int]] = defaultdict(set)
    put_in = (select(Contribution.partner_id, Asset.project_id, func.sum(Contribution.amount_usd))
              .join(Asset, Asset.id == Contribution.asset_id)
              .where(Asset.project_id.in_(active))
              .group_by(Contribution.partner_id, Asset.project_id))
    earnings = (select(PartnerAllocation.partner_id, Asset.project_id,
                       func.sum(PartnerAllocation.net_usd))
                .join(Asset, Asset.id == PartnerAllocation.asset_id)
                .where(Asset.project_id.in_(active),
                       PartnerAllocation.nature == DistributionNature.REALIZED)
                .group_by(PartnerAllocation.partner_id, Asset.project_id))
    if as_of is not None:
        put_in = put_in.where(Contribution.contributed_on <= as_of)
        earnings = earnings.where(PartnerAllocation.day <= as_of)
    for partner_id, project_id, total in db.execute(put_in):
        if total > 0:
            held[partner_id].add(project_id)
    earned: dict[tuple[int, int], Decimal] = {}
    for partner_id, project_id, net in db.execute(earnings):
        earned[(partner_id, project_id)] = net
        held[partner_id].add(project_id)
    for partner_id, left in unnamed.items():
        mine = sorted(held[partner_id])
        if not mine:
            out[partner_id][None] = left
            continue
        for project_id in mine:
            have = out[partner_id].get(project_id, ZERO)
            room = max(earned.get((partner_id, project_id), ZERO) - have, ZERO)
            take = left if project_id == mine[-1] else min(room, left)
            if take:
                out[partner_id][project_id] = have + take
                left -= take
    return out


def partner_balances(db: Session, as_of: date, kind: str | None = None) -> list[dict[str, Any]]:
    """Everyone's position, or with `kind` only what they have on that side of the panel. As of
    today it carries how far their coins have moved since they arrived (coin_value); an
    earlier day's position doesn't, since today's price says nothing about it."""
    from app.services import coin_value  # imports this module's callers

    diffs = (coin_value.price_changes(db)
             if as_of >= accounting.business_today(db) else {})
    assets = kind_asset_ids(db, kind) if kind else None

    def by_partner(query, column=None) -> dict[int, Any]:  # noqa: ANN001
        if assets is not None:
            query = query.where(column.in_(assets or [-1]))
        return {row[0]: row[1:] for row in db.execute(query)}

    contributed = by_partner(select(Contribution.partner_id, func.sum(Contribution.amount_usd))
                             .where(Contribution.contributed_on <= as_of)
                             .group_by(Contribution.partner_id), Contribution.asset_id)
    realized = by_partner(
        select(PartnerAllocation.partner_id, func.sum(PartnerAllocation.revenue_usd),
               func.sum(PartnerAllocation.fees_usd), func.sum(PartnerAllocation.electricity_usd),
               func.sum(PartnerAllocation.expenses_usd), func.sum(PartnerAllocation.net_usd))
        .where(PartnerAllocation.day <= as_of,
               PartnerAllocation.nature == DistributionNature.REALIZED)
        .group_by(PartnerAllocation.partner_id), PartnerAllocation.asset_id)
    estimated = by_partner(
        select(PartnerAllocation.partner_id, func.sum(PartnerAllocation.net_usd))
        .where(PartnerAllocation.day <= as_of,
               PartnerAllocation.nature == DistributionNature.ESTIMATED)
        .group_by(PartnerAllocation.partner_id), PartnerAllocation.asset_id)
    paid = paid_by_project(db, as_of)
    here = set(db.scalars(select(Project.id).where(Project.kind == kind))) if kind else None
    out = []
    for p in db.scalars(select(Partner).order_by(Partner.id)):
        r = realized.get(p.id, (ZERO,) * 5)
        paid_out = sum((v for project, v in paid.get(p.id, {}).items()
                        if here is None or project in here), ZERO)
        if here is not None and not (p.id in contributed or p.id in realized or paid_out):
            continue
        moved = sum((v for (pid, project), v in diffs.items()
                     if pid == p.id and (here is None or project in here)),
                    ZERO).quantize(STORE_QUANTUM)
        out.append({
            "partner_id": p.id, "code": p.code, "name": p.name, "is_active": p.is_active,
            "contributed_usd": contributed.get(p.id, (ZERO,))[0],
            "revenue_usd": r[0], "fees_usd": r[1], "electricity_usd": r[2],
            "expenses_usd": r[3], "net_realized_usd": r[4],
            "net_estimated_usd": estimated.get(p.id, (ZERO,))[0],
            "paid_out_usd": paid_out, "price_diff_usd": moved,
            "balance_usd": r[4] + moved - paid_out,
        })
    return out

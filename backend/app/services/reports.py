"""Daily / monthly profit reports and day drill-down (GPU.md §10).

Reports read the stored accounting results (`daily_device_pnl`, `partner_allocations`) —
they never recompute. Every day of the requested range appears, including days with no
data (flagged `computed=False`) so nothing silently disappears. Actual and estimated
amounts stay in separate columns; mining payouts are shown separately from recognised
mining revenue (never added).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.core.timeutil import PeriodPreset, accounting_day_of, period_days, utcnow
from app.models import (
    Asset,
    Contribution,
    DailyDevicePnl,
    DeviceGpu,
    Expense,
    Partner,
    PartnerAllocation,
    Project,
)
from app.models.common import AssetKind, DeviceType, DistributionNature, ExpenseAllocation
from app.services import card_names, coin_value, distribution
from app.services import settings as cfg

MAX_DAYS = 3660  # "all days" is capped at ~10 years per request

# `mining_estimate_hashrate` is the part of the unconfirmed mining estimated from a hashrate on
# days booked before round 5 (accounting._kept_estimate): already inside it, shown only to label it.
# Income and net are at the coins' worth now (the owner, 2026-12-15: services/coin_value.py);
# `coin_change` is how far the price has moved them from what they were booked at, already inside.
MONEY_COLUMNS = (
    "rental_revenue_actual", "mining_revenue_actual", "mining_revenue_unconfirmed",
    "mining_estimate_hashrate",
    "mining_payouts_received",
    "revenue_estimate", "mining_estimate", "fees", "electricity_cost", "other_expenses",
    "net_profit_actual", "net_profit_estimate", "coin_change",
)
QUANTITY_COLUMNS = ("rental_hours", "mining_hours", "energy_kwh_measured", "energy_kwh_estimated")
# Per machine for the period: the period's `daily_device_pnl` grouped by device, with the same
# project part as the day rows, so the machines plus `shared_costs` add up to the totals.
MACHINE_MONEY = (
    "rental_revenue_actual", "mining_revenue_actual", "mining_revenue_unconfirmed",
    "mining_estimate_hashrate", "fees",
    "electricity_cost", "other_expenses", "net_profit_actual", "coin_change",
)
MACHINE_QUANTITIES = ("energy_kwh_measured", "energy_kwh_estimated")
STORE_QUANTUM = Decimal("0.00000001")
PARTNER_PARTS = ("revenue", "fees", "electricity", "expenses", "net")
PCT_QUANTUM = Decimal("0.1")


class ReportError(ValueError):
    pass


def business_today(db: Session) -> date:
    now = utcnow()
    c = cfg.accounting_config(db, now)
    return accounting_day_of(now, c.timezone, c.day_start_hour)


def resolve_period(db: Session, preset: str | None, start: date | None,
                   end: date | None) -> tuple[date, date]:
    today = business_today(db)
    if preset == "all":
        first = db.scalar(select(func.min(DailyDevicePnl.day)))
        start, end = (first or today), today
    elif preset:
        try:
            start, end = period_days(PeriodPreset(preset), today)
        except ValueError as exc:
            raise ReportError(f"unknown period {preset!r}") from exc
    elif start is None or end is None:
        raise ReportError("give a period preset or both from and to")
    if end < start:
        raise ReportError("end date before start date")
    if (end - start).days >= MAX_DAYS:
        raise ReportError("range too long")
    return start, end


def _device_asset_ids(db: Session, device_id: int) -> list[int]:
    ids = list(db.scalars(select(Asset.id).where(Asset.device_id == device_id)))
    cards = select(DeviceGpu.id).where(DeviceGpu.device_id == device_id)
    ids += list(db.scalars(select(Asset.id).where(Asset.device_gpu_id.in_(cards))))
    return ids


def shared_pool_expenses(db: Session, start: date, end: date,
                         asset_ids: set[int] | None = None) -> list[Expense]:
    """Shared-pool expenses incurred in the period, which reports take off that day's net. With
    `asset_ids` (a project's or one side's assets), only those charged to these pools."""
    query = select(Expense).where(
        Expense.incurred_on >= start, Expense.incurred_on <= end,
        Expense.voided_at.is_(None), Expense.allocation == ExpenseAllocation.SHARED_POOL)
    if asset_ids is not None:
        query = query.where(Expense.asset_id.in_(asset_ids or [-1]))
    return list(db.scalars(query))


def daily_rows(db: Session, start: date, end: date, device_id: int | None = None,
               project_id: int | None = None, kind: str | None = None, *,
               bills: bool = True) -> dict[str, Any]:
    """With `bills` (the reports), a real electricity bill's gap is in the electricity and net of
    its period's last day, as it is in the partners' figures (`electricity_bill_gap` says how
    much). The dashboard asks without: it keeps the panel's measured figure."""
    empty = {k: ZERO for k in MONEY_COLUMNS + QUANTITY_COLUMNS}
    rows: dict[date, dict[str, Any]] = {}
    d = start
    while d <= end:
        rows[d] = {"day": d, "computed": False, "devices": 0, **empty, "partners": {},
                   "partner_parts": {}, "electricity_bill_gap": ZERO, "coins": {}}
        d += timedelta(days=1)

    q = select(DailyDevicePnl).where(DailyDevicePnl.day >= start, DailyDevicePnl.day <= end)
    if device_id is not None:
        q = q.where(DailyDevicePnl.device_id == device_id)
    project_assets: set[int] = set()
    if project_id is not None:
        project_assets = distribution.project_asset_ids(db, project_id)
        q = q.where(DailyDevicePnl.device_id.in_(
            distribution.project_device_ids(db, project_id) or [-1]))
    elif kind is not None:
        project_assets = distribution.kind_asset_ids(db, kind)
    if kind is not None:
        q = q.where(DailyDevicePnl.device_id.in_(distribution.kind_device_ids(db, kind) or [-1]))
    scoped = project_id is not None or kind is not None
    pnl_rows = list(db.scalars(q))
    fractions = distribution.project_fractions(db, pnl_rows, project_assets) if project_id else {}
    weights = distribution.weights_by_row(db, pnl_rows)
    for p in pnl_rows:
        r = rows[p.day]
        part = fractions.get(p.id, Decimal(1))  # a project's part of a machine it shares by card
        r["computed"] = True
        r["devices"] += 1
        moved = p.coin_delta
        r["rental_revenue_actual"] += p.rental_value * part
        r["mining_revenue_actual"] += p.mining_value * part
        r["coin_change"] += moved.total * part
        for coin, units in moved.coins.items():
            r["coins"][coin] = r["coins"].get(coin, ZERO) + units * part
        r["mining_revenue_unconfirmed"] += p.mining_revenue_unconfirmed * part
        r["mining_estimate_hashrate"] += p.mining_estimate_hashrate * part
        r["mining_payouts_received"] += p.mining_payouts_received * part
        r["revenue_estimate"] += (p.rental_revenue_estimate + p.mining_revenue_estimate) * part
        r["mining_estimate"] += p.mining_revenue_estimate * part
        r["fees"] += p.fees * part
        r["electricity_cost"] += p.electricity_cost * part
        r["other_expenses"] += p.other_expenses * part
        r["net_profit_actual"] += p.net_value * part
        r["net_profit_estimate"] += p.net_estimate_value * part
        for k in QUANTITY_COLUMNS:
            # hours describe the machine, whoever owns it; energy is a project's part of it, so
            # the machine rows (which split it by card) add up to these totals
            r[k] += getattr(p, k) * (part if k in MACHINE_QUANTITIES else 1)

    shared_costs = ZERO
    pool = (shared_pool_expenses(db, start, end, project_assets if scoped else None)
            if device_id is None else [])
    only = project_assets if project_id else None
    # A bill's gap lands on its project's pool, so like shared-pool expenses it belongs to no
    # device: a report on one machine leaves it out, as its partners' rows there do.
    gaps = (_bill_gaps(db, start, end, project_assets if scoped else None)
            if bills and device_id is None else [])
    split = _project_split(db, pnl_rows, fractions, only, pool, weights, gaps)
    if device_id is None:  # shared-pool expenses belong to the business, not one device
        for e in pool:
            shared_costs += e.amount_usd
            r = rows[e.incurred_on]
            r["other_expenses"] += e.amount_usd
            r["net_profit_actual"] -= e.amount_usd
            r["net_profit_estimate"] -= e.amount_usd
    bill_gap = ZERO
    for day, _project, amount in gaps:
        bill_gap += amount
        r = rows[day]
        r["electricity_bill_gap"] += amount
        r["electricity_cost"] += amount
        r["net_profit_actual"] -= amount
        r["net_profit_estimate"] -= amount

    aq = select(PartnerAllocation.day, PartnerAllocation.partner_id,
                func.sum(PartnerAllocation.net_usd), func.sum(PartnerAllocation.revenue_usd),
                func.sum(PartnerAllocation.fees_usd), func.sum(PartnerAllocation.electricity_usd),
                func.sum(PartnerAllocation.expenses_usd)).where(
        PartnerAllocation.day >= start, PartnerAllocation.day <= end,
        PartnerAllocation.nature == DistributionNature.REALIZED,
    ).group_by(PartnerAllocation.day, PartnerAllocation.partner_id)
    if device_id is not None:
        aq = aq.where(PartnerAllocation.asset_id.in_(_device_asset_ids(db, device_id) or [-1]))
    if scoped:
        aq = aq.where(PartnerAllocation.asset_id.in_(project_assets or [-1]))
    # Each partner's own day: their realized allocation, which a report filtered to one partner
    # shows instead of the machines' totals.
    moved_by_project = _partner_coin_change(db, pnl_rows, weights, only)
    moved: dict[tuple[date, int], Decimal] = defaultdict(lambda: ZERO)
    for (day, partner_id, _project), change in moved_by_project.items():
        moved[(day, partner_id)] += change
    for day, partner_id, net, revenue, fees, electricity, expenses in db.execute(aq):
        change = moved.get((day, partner_id), ZERO)
        rows[day]["partners"][partner_id] = net + change
        rows[day]["partner_parts"][partner_id] = {
            "revenue": revenue + change, "fees": fees, "electricity": electricity,
            "expenses": expenses, "net": net + change}

    ordered = list(rows.values())
    totals = {k: sum((r[k] for r in ordered), ZERO) for k in MONEY_COLUMNS + QUANTITY_COLUMNS}
    coins: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for r in ordered:
        for coin, units in r["coins"].items():
            coins[coin] += units
    partner_totals: dict[int, Decimal] = defaultdict(lambda: ZERO)
    part_totals: dict[int, dict[str, Decimal]] = {}
    for r in ordered:
        for pid, v in r["partners"].items():
            partner_totals[pid] += v
        for pid, parts in r["partner_parts"].items():
            acc = part_totals.setdefault(pid, dict.fromkeys(PARTNER_PARTS, ZERO))
            for k in PARTNER_PARTS:
                acc[k] += parts[k]
    partners_query = select(Partner).order_by(Partner.id)
    if scoped:
        partners_query = partners_query.where(Partner.id.in_(
            select(Contribution.partner_id).where(Contribution.asset_id.in_(project_assets or [-1]))
        ) | Partner.id.in_(list(partner_totals) or [-1]))
    partners = [{"id": p.id, "code": p.code, "name": p.name}
                for p in db.scalars(partners_query)]
    return {"from": start, "to": end, "device_id": device_id, "project_id": project_id,
            "partners": partners,
            "by_project": _by_project(db, start, end, project_id, kind, moved_by_project),
            "rows": ordered, "totals": {**totals, "partners": dict(partner_totals),
                                        "partner_parts": part_totals,
                                        "electricity_bill_gap": bill_gap,
                                        "coins": dict(sorted(coins.items()))},
            # Today's price of each coin in the period, None for a coin with none yet.
            "coin_prices": {c: coin_value.ledger(db).prices.get(c) for c in sorted(coins)},
            "machines": _machine_rows(db, pnl_rows, weights, fractions, only),
            "projects": split["projects"], "shared_costs": shared_costs,
            "electricity_bill_gap": bill_gap,
            "electricity_pct": electricity_pct(
                totals["electricity_cost"], totals["rental_revenue_actual"]
                + totals["mining_revenue_actual"] + totals["mining_revenue_unconfirmed"]),
            "days_not_computed": sum(1 for r in ordered if not r["computed"])}


def _partner_coin_change(db: Session, pnl_rows: list[DailyDevicePnl],
                         weights: dict[int, dict[str, Decimal]], only: set[int] | None
                         ) -> dict[tuple[date, int, int | None], Decimal]:
    """{(day, partner, project): their part of the coins' price change}: each machine-day's change
    shared
    as its result is (`weights_by_row`, then each asset's owners that day), so a partner's column
    moves with the coins as the machines' do. With `only`, the parts outside it are left out."""
    moved = [(p, p.coin_delta.total) for p in pnl_rows]
    moved = [(p, change) for p, change in moved if change]
    if not moved:
        return {}
    days = {p.day for p, _ in moved}
    project_of = dict(db.execute(select(Asset.id, Asset.project_id)).all())
    owners: dict[tuple[date, int], list[tuple[int, Decimal]]] = defaultdict(list)
    for day, asset_id, partner_id, percent in db.execute(
            select(PartnerAllocation.day, PartnerAllocation.asset_id, PartnerAllocation.partner_id,
                   PartnerAllocation.percent).where(
                PartnerAllocation.day >= min(days), PartnerAllocation.day <= max(days),
                PartnerAllocation.nature == DistributionNature.REALIZED)):
        owners[(day, asset_id)].append((partner_id, percent))
    out: dict[tuple[date, int, int | None], Decimal] = defaultdict(lambda: ZERO)
    for p, change in moved:
        w = weights[p.id]
        total = sum(w.values(), ZERO)
        for target, weight in w.items():
            if target == "device" or not total:
                continue
            asset_id = int(target[6:])
            if only is not None and asset_id not in only:
                continue
            for partner_id, percent in owners.get((p.day, asset_id), []):
                key = (p.day, partner_id, project_of.get(asset_id))
                out[key] += change * weight / total * percent / 100
    return out


def _bill_gaps(db: Session, start: date, end: date, asset_ids: set[int] | None
               ) -> list[tuple[date, int | None, Decimal]]:
    """(day, project, gap) of the real electricity bills as they landed on the partners
    (`electricity_bill`), over the period; with `asset_ids`, only on these assets."""
    query = select(PartnerAllocation.day, Asset.project_id,
                   func.sum(PartnerAllocation.electricity_bill_usd)).join(
        Asset, Asset.id == PartnerAllocation.asset_id).where(
        PartnerAllocation.day >= start, PartnerAllocation.day <= end,
        PartnerAllocation.nature == DistributionNature.REALIZED,
        PartnerAllocation.electricity_bill_usd != 0,
    ).group_by(PartnerAllocation.day, Asset.project_id).order_by(PartnerAllocation.day)
    if asset_ids is not None:
        query = query.where(PartnerAllocation.asset_id.in_(asset_ids or [-1]))
    return [(day, project_id, amount) for day, project_id, amount in db.execute(query)]


def electricity_pct(cost: Decimal, income: Decimal) -> Decimal | None:
    """Electricity as a percentage of income, rounded like the electricity page; None with no
    income to set it against."""
    return (cost * 100 / income).quantize(PCT_QUANTUM) if income > 0 else None


def _project_split(db: Session, pnl_rows: list[DailyDevicePnl], fractions: dict[int, Decimal],
                   only: set[int] | None, pool: list[Expense],
                   weights: dict[int, dict[str, Decimal]],
                   gaps: list[tuple[date, int | None, Decimal]] = ()) -> dict[str, Any]:
    """The period per project, by the partner split: each device-day goes to the projects whose
    assets receive it that day (`distribution._device_weights`, so a machine moved from a date
    counts for its old project before that day and for its new one from it). A part no project
    holds (no asset, or an asset in no project) is the line with project None. Shared-pool
    expenses and a real bill's gap go to their pool's project. Each device-day is shared out
    exactly (the last project
    takes what is left), so the projects add up to the report's totals. With `only` (a project's
    assets) the parts outside them are not in the report, so they are left out here too.

    """
    project_of = dict(db.execute(select(Asset.id, Asset.project_id)).all())
    names = dict(db.execute(select(Project.id, Project.name)).all())
    acc: dict[int | None, dict[str, Any]] = {}

    def entry(key: int | None) -> dict[str, Any]:
        return acc.setdefault(key, {"project_id": key, "name": names.get(key) if key else None,
                                    "days": 0, **{k: ZERO for k in MACHINE_MONEY}})

    for p in pnl_rows:
        w = weights[p.id]
        total = sum(w.values(), ZERO)
        groups: dict[int | None, Decimal] = defaultdict(lambda: ZERO)
        for target, weight in w.items():
            if only is not None and (target == "device" or int(target[6:]) not in only):
                continue
            key = None if target == "device" else project_of.get(int(target[6:]))
            groups[key] += weight
        keys = sorted(groups, key=lambda k: (k is None, k or 0))
        if not keys:
            continue
        part = fractions.get(p.id, Decimal(1))
        for key in keys:
            entry(key)["days"] += 1
        for column in MACHINE_MONEY:
            value = coin_value.value_of(p, column)
            left = value * part
            for i, key in enumerate(keys):
                share = left if i == len(keys) - 1 else value * (groups[key] / total)
                left -= share
                acc[key][column] += share
    for e in pool:
        row = entry(project_of.get(e.asset_id))
        row["other_expenses"] += e.amount_usd
        row["net_profit_actual"] -= e.amount_usd
    for _day, project_id, amount in gaps:
        row = entry(project_id)
        row["electricity_cost"] += amount
        row["net_profit_actual"] -= amount
    projects = [{**r, "income": r["rental_revenue_actual"] + r["mining_revenue_actual"]
                 + r["mining_revenue_unconfirmed"]}
                for _, r in sorted(acc.items(), key=lambda kv: (kv[0] is None, kv[0] or 0))]

    return {"projects": projects}


def _machine_rows(db: Session, pnl_rows: list[DailyDevicePnl],
                  weights: dict[int, dict[str, Decimal]], fractions: dict[int, Decimal],
                  only: set[int] | None) -> list[dict[str, Any]]:
    """The per-machine tab: one row per card (or per machine without cards, such as an ASIC), by
    ascending device id then the card's first day. Each device-day goes to the targets the partner
    split gives it (`distribution.weights_by_row`), a card its share, so a card's row covers only
    the days it was in the machine and a swapped card has its own row. Shared out exactly (the last
    target takes what is left), so the rows add up to the report. With `only` (a project's assets)
    the parts outside them are left out, as in `_project_split`. Income is rental + mining +
    unconfirmed mining (as `distribution._device_components` and the electricity page count it);
    electricity as a percentage of that income, rounded like the electricity page, or None with no
    income."""
    namer = card_names.Namer(db)
    assets = namer.assets
    project_names = dict(db.execute(select(Project.id, Project.name)).all())

    legacy = namer.legacy()

    def ident(device_id: int, target: str) -> str:
        # One row per physical card and project (services/card_names.py): a machine's own days
        # from before its card was tracked join that card's row under its one name; a card that
        # moved to other partners keeps a row in each project.
        if target == "device":
            card = legacy.get(device_id)
            return f"{namer.ident[card.id]}|-" if card is not None else f"machine:{device_id}|-"
        asset = assets.get(int(target[6:]))
        if asset is None:
            return target
        return f"{namer.ident_of_asset(asset)}|{asset.project_id or '-'}"

    acc: dict[str, dict[str, Any]] = {}
    for p in sorted(pnl_rows, key=lambda r: (r.device_id, r.day)):
        w = weights[p.id]
        total = sum(w.values(), ZERO)
        targets = sorted((t for t in w if only is None or (t != "device" and int(t[6:]) in only)),
                         key=lambda t: (t == "device", int(t[6:]) if t != "device" else 0))
        part = fractions.get(p.id, Decimal(1))
        left = {k: coin_value.value_of(p, k) * part for k in MACHINE_MONEY + MACHINE_QUANTITIES}
        for i, target in enumerate(targets):
            m = acc.setdefault(ident(p.device_id, target), {
                "device_id": p.device_id, "asset_id": None, "first_day": p.day, "days": 0,
                "_days": set(), **{k: ZERO for k in MACHINE_MONEY + MACHINE_QUANTITIES}})
            if target != "device":
                asset_id = int(target[6:])
                # The latest machine and asset name the row: a card's project now.
                if m["asset_id"] is None or p.day >= m.get("_last", p.day):
                    m["asset_id"], m["device_id"], m["_last"] = asset_id, p.device_id, p.day
            m["_days"].add(p.day)
            for k in MACHINE_MONEY + MACHINE_QUANTITIES:
                share = (left[k] if i == len(targets) - 1
                         else coin_value.value_of(p, k) * w[target] / total)
                if i < len(targets) - 1:
                    left[k] -= share
                m[k] += share
    out = []
    for key, m in sorted(acc.items(), key=lambda kv: (kv[1]["first_day"], kv[0])):
        m["days"] = len(m.pop("_days"))
        m.pop("_last", None)
        asset = assets.get(m["asset_id"]) if m["asset_id"] else None
        card = namer.asset_card(asset) if asset is not None else None
        if card is None and key.startswith("card:"):
            card = namer.rows_of[key.split("|")[0]][-1]
        device = namer.devices.get(m["device_id"])
        if card is not None:
            name, (model, brand, edition) = namer.card_name(card), namer.facts(card)
            edit = {"card_id": card.id, "device_id": card.device_id}
        else:
            name = namer.machine_name(device) if device is not None else f"#{m['device_id']}"
            gpu = device is not None and device.device_type is DeviceType.GPU_RIG
            model = namer.machine_model(device) if gpu else None
            brand, edition = (device.manufacturer, device.edition) if gpu else (None, None)
            edit = {"device_id": device.id} if gpu else None
        project_id = asset.project_id if asset else None
        income = (m["rental_revenue_actual"] + m["mining_revenue_actual"]
                  + m["mining_revenue_unconfirmed"])
        out.append({
            **{k: v for k, v in m.items() if k != "first_day"}, "name": name,
            "device_name": device.name if device is not None else None,
            "card": card is not None, "slot": card.slot if card else None,
            "project_id": project_id,
            "project": project_names.get(project_id) if project_id else None, "income": income,
            "net_per_day": (m["net_profit_actual"] / m["days"]).quantize(STORE_QUANTUM),
            "electricity_pct": electricity_pct(m["electricity_cost"], income),
            # What the edition mark needs: the card (or card-less machine) and what it knows.
            "edition_of": edit, "model": model, "brand": brand, "edition": edition,
        })
    return out


def _by_project(db: Session, start: date, end: date, project_id: int | None,
                kind: str | None = None,
                moved: dict[tuple[date, int, int | None], Decimal] | None = None
                ) -> list[dict[str, Any]]:
    """Where each partner's money came from in the period, with their part of the coins' price
    change (`moved`, from `_partner_coin_change`)."""
    change: dict[tuple[int, int | None], Decimal] = defaultdict(lambda: ZERO)
    for (_day, partner_id, project), value in (moved or {}).items():
        change[(partner_id, project)] += value
    query = select(PartnerAllocation.partner_id, Project.id, Project.name,
                   func.max(PartnerAllocation.percent), func.sum(PartnerAllocation.net_usd)).join(
        Asset, Asset.id == PartnerAllocation.asset_id).join(
        Project, Project.id == Asset.project_id).where(
        PartnerAllocation.day >= start, PartnerAllocation.day <= end,
        PartnerAllocation.nature == DistributionNature.REALIZED,
    ).group_by(PartnerAllocation.partner_id, Project.id, Project.name).order_by(Project.id)
    if project_id is not None:
        query = query.where(Project.id == project_id)
    if kind is not None:
        query = query.where(Project.kind == kind)
    return [{"partner_id": pid, "project_id": proj, "project": name, "percent": percent,
             "net_usd": net + change.get((pid, proj), ZERO)}
            for pid, proj, name, percent, net in db.execute(query)]


def monthly_rows(report: dict[str, Any], whole_first_month: bool = False) -> list[dict[str, Any]]:
    """The day rows added up per month, each with its net against the month before it. A month the
    period cuts at its start is not a fair comparison, so the month after it gets no change; with
    `whole_first_month` (the "all" preset) the period starts where the data starts, so it counts."""
    months: dict[str, dict[str, Any]] = {}
    for r in report["rows"]:
        key = r["day"].strftime("%Y-%m")
        m = months.setdefault(key, {"month": key, "days": 0, "days_not_computed": 0,
                                    **{k: ZERO for k in MONEY_COLUMNS + QUANTITY_COLUMNS},
                                    "partners": defaultdict(lambda: ZERO)})
        m["days"] += 1
        m["days_not_computed"] += 0 if r["computed"] else 1
        for k in MONEY_COLUMNS + QUANTITY_COLUMNS:
            m[k] += r[k]
        for pid, v in r["partners"].items():
            m["partners"][pid] += v
    out: list[dict[str, Any]] = []
    previous: dict[str, Any] | None = None
    start = report.get("from")
    for m in months.values():
        cut = (previous is not None and not whole_first_month and start is not None
               and start > date.fromisoformat(f"{previous['month']}-01"))
        out.append({**m, "partners": dict(m["partners"]), **_change(m, None if cut else previous)})
        previous = m
    return out


def _change(month: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
    """Net against the month before it in the report. None when there is no such month or it has
    no results at all; the percentage is of the previous net's size (so it reads right after a
    loss) and None when that net was zero."""
    if previous is None or previous["days_not_computed"] == previous["days"]:
        return {"previous_net": None, "change": None, "change_pct": None}
    before = previous["net_profit_actual"]
    change = month["net_profit_actual"] - before
    pct = (change * 100 / abs(before)).quantize(PCT_QUANTUM) if before != 0 else None
    return {"previous_net": before, "change": change, "change_pct": pct}


def day_detail(db: Session, day: date, kind: str | None = None) -> dict[str, Any]:
    namer = card_names.Namer(db)  # each machine as the card(s) it held that day
    names = {d: namer.name_on(d, day) for d in namer.devices}
    devices = []
    side = distribution.kind_device_ids(db, kind) if kind else None
    shown = []
    for p in db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.day == day)
                        .order_by(DailyDevicePnl.device_id)):
        if side is not None and p.device_id not in side:
            continue
        shown.append(p)
        # Income and net at the coins' worth now, as the report row (services/coin_value.py);
        # `inputs` keeps the records at what they were booked at.
        devices.append({"device_id": p.device_id, "device_name": names.get(p.device_id),
                        "coin_change": p.coin_delta.total, "coins": p.coin_delta.coins,
                        **{k: coin_value.value_of(p, k) for k in (
                            "rental_hours", "mining_hours", "downtime_hours",
                            "rental_revenue_actual", "rental_revenue_estimate",
                            "mining_recognition", "mining_revenue_actual",
                            "mining_revenue_estimate", "mining_revenue_unconfirmed",
                            "mining_payouts_received", "fees",
                            "fees_estimate", "energy_kwh_measured", "energy_kwh_estimated",
                            "electricity_cost", "electricity_already_netted", "other_expenses",
                            "net_profit_actual", "net_profit_estimate", "is_final",
                            "computed_at", "inputs", "mining_estimate_hashrate")}})
    asset_names = dict(db.execute(select(Asset.id, Asset.name)).all())
    asset_kinds = dict(db.execute(select(Asset.id, Asset.kind)).all())
    allocations = [
        {"asset_id": a.asset_id, "asset_name": asset_names.get(a.asset_id),
         "asset_kind": (asset_kinds.get(a.asset_id) or AssetKind.SHARED_POOL).value,
         "partner_id": a.partner_id, "nature": a.nature.value, "percent": a.percent,
         "net_usd": a.net_usd}
        for a in db.scalars(select(PartnerAllocation).where(PartnerAllocation.day == day)
                            .order_by(PartnerAllocation.asset_id, PartnerAllocation.partner_id,
                                      PartnerAllocation.nature))
    ]
    expenses = [
        {"id": e.id, "category": e.category.value, "description": e.description,
         "amount_usd": e.amount_usd, "allocation": e.allocation.value,
         "device_id": e.device_id, "asset_id": e.asset_id}
        for e in db.scalars(select(Expense).where(Expense.incurred_on == day,
                                                  Expense.voided_at.is_(None)))
    ]
    gaps = _bill_gaps(db, day, day, distribution.kind_asset_ids(db, kind) if kind else None)
    moved = _partner_coin_change(db, shown, distribution.weights_by_row(db, shown), None)
    return {"day": day, "devices": devices, "allocations": allocations, "expenses": expenses,
            "by_project": _by_project(db, day, day, None, kind, moved),
            # A real electricity bill ending today: its gap is in the partners' allocations.
            "electricity_bill_gap": sum((g for _d, _p, g in gaps), ZERO)}

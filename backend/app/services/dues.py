"""Monthly dues: each month on its own (the owner, 2026-11-28), the dues page and the banner.

Dues fall on the 1st of every month. From the 1st, the banner says the month before's dues are
ready and lists them as the dues page shows that month (`partner_months`, `_electricity_months`):
each partner's due for the month (its profit, plus any late adjustment or loss taken off) and each
project's electricity still open for the month. The first due month is `first_due_month`: the
stored setting `dues_first_month` (a panel from before migration 0046 keeps its 2026-11 there),
else the month the books start; any day on the books before it rolls into it. A partner's line
is settled once that month of theirs is paid, covered by payments that name no month, or a loss;
a project's electricity once the month's electricity is paid (payments cover the oldest months
first). The banner stays until every line is settled, or the owner dismisses it for
that month. From the 28th a one-line reminder says how many days are left to the next due date; it
is dismissed on its own.

Dismissals are kept per side in `app_settings` (key DISMISSED + side), versioned like every
setting: the latest row holds every "<month>:due" and "<month>:reminder" dismissed so far.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.models import (
    AppSetting,
    DailyDevicePnl,
    Partner,
    PartnerAllocation,
    PartnerTransaction,
)
from app.models.common import DistributionNature, WithdrawalKind
from app.services import (
    accounting,
    audit,
    coin_value,
    distribution,
    electricity_bill,
    memo,
    project,
)
from app.services.audit import AuditContext

DISMISSED = "due_banner_dismissed_"
# The first due month, when stored (a panel from before migration 0046 keeps "2026-11" there).
FIRST_MONTH_KEY = "dues_first_month"
# Kept for callers that don't pass the database yet (`month_from`, `running_month`): the first
# due month of the panel this was built for. New code calls `first_due_month(db)`.
FIRST_DUE_MONTH = "2026-11"
# Used instead of the books' first month when no first due month is stored (the tests pin one).
DEFAULT_FIRST_MONTH: str | None = None
REMIND_FROM_DAY = 28
# The platform and withdrawal fee when no rules are stored: none. (A panel from before migration
# 0046 has its owner's $1.25 a month from 2026-11 stored as its rules.)
MONTHLY_FEE = Decimal(0)
# Stored codes, translated where they are shown: a fee voided because the rules changed. A fee
# itself carries no note (its kind says what it is).
FEE_CHANGED = "fee_changed"
MONTH_RE = r"\d{4}-(0[1-9]|1[0-2])"
SETTLED_BELOW = Decimal("0.005")  # a due under half a cent is nothing
CENT = Decimal("0.01")
# What pays a partner what they're owed: the "paid" button, or a profit payment entered by hand.
PAYMENTS = (WithdrawalKind.SETTLEMENT, WithdrawalKind.DISTRIBUTION_PAID)
What = Literal["due", "reminder"]


def month_key(day: date) -> str:
    return day.isoformat()[:7]


def _next_first(day: date) -> date:
    return (day.replace(day=1) + timedelta(days=32)).replace(day=1)


def dismissed(db: Session, kind: str) -> list[str]:
    row = db.scalars(
        select(AppSetting).where(AppSetting.key == DISMISSED + kind)
        .order_by(AppSetting.effective_from.desc(), AppSetting.id.desc()).limit(1)
    ).first()
    return list(row.value) if row is not None and isinstance(row.value, list) else []


def dismiss(db: Session, ctx: AuditContext, kind: str, month: str, what: What,
            user_id: int | None) -> None:
    """Hide that month's banner ("due") or its 28th reminder ("reminder") on one side."""
    before = dismissed(db, kind)
    entry = f"{month}:{what}"
    if entry in before:
        return
    after = sorted([*before, entry])[-48:]  # two years of both is plenty to remember
    when = datetime.now(UTC)
    db.add(AppSetting(key=DISMISSED + kind, value=after, effective_from=when,
                      reason="Due banner dismissed", created_by=user_id))
    db.flush()
    # As catalog.set_setting records a setting's change.
    audit.record(db, ctx, "set_setting", "app_setting", DISMISSED + kind, {"value": before},
                 {"value": after, "effective_from": when})


def first_due_month(db: Session) -> str:
    """The first month that is due on its own (see the module's doc)."""
    def find() -> str:
        stored = db.scalar(
            select(AppSetting.value).where(AppSetting.key == FIRST_MONTH_KEY)
            .order_by(AppSetting.effective_from.desc(), AppSetting.id.desc()).limit(1))
        if isinstance(stored, str) and re.fullmatch(MONTH_RE, stored):
            return stored
        if DEFAULT_FIRST_MONTH:
            return DEFAULT_FIRST_MONTH
        first = db.scalar(select(func.least(
            select(func.min(DailyDevicePnl.day)).scalar_subquery(),
            select(func.min(PartnerAllocation.day)).scalar_subquery())))
        return month_key(first or accounting.business_today(db))

    return memo.remember(db, FIRST_MONTH_KEY, find)


def month_from(first: date, first_month: str | None = None) -> date | None:
    """Where a due month's own figures start: its 1st, or the start of the books for the first
    due month (`first_month`; give `first_due_month(db)`)."""
    return None if month_key(first) <= (first_month or FIRST_DUE_MONTH) else first


def banner(db: Session, kind: str, today: date | None = None) -> dict[str, Any]:
    today = today or accounting.business_today(db)
    due_on = today.replace(day=1)
    first = (due_on - timedelta(days=1)).replace(day=1)
    month = month_key(first)
    hidden = set(dismissed(db, kind))
    out: dict[str, Any] = {"kind": kind, "today": today, "due": None, "reminder": None}
    first_month = first_due_month(db)

    if today.day >= REMIND_FROM_DAY and f"{month_key(today)}:reminder" not in hidden:
        upcoming = _next_first(today)
        out["reminder"] = {"month": month_key(today), "due_on": upcoming,
                           "days_left": (upcoming - today).days}

    if month < first_month or f"{month}:due" in hidden:
        return out
    # The month's lines exactly as the dues page shows them.
    months = _months(running_month(today, first_month), first_month)
    lines = partner_months(db, kind, today)
    names = dict(db.execute(select(Partner.id, Partner.name)).all())
    partners = []
    for pid in sorted(lines):
        r = lines[pid][month]
        if not _shown(r):
            continue
        partners.append({
            "id": pid, "name": names[pid], "owed_usd": r["due_usd"],
            "profit_usd": r["profit_usd"], "lines": r["lines"], "paid_usd": r["paid_usd"],
            "open_usd": r["open_usd"], "status": r["status"], "paid_on": r["paid_on"],
            "settled": r["status"] in (PAID, COVERED, LOSS)})
    power = [
        {"project_id": e["project_id"], "project": e["project"], "due_usd": e["open_usd"],
         "month_usd": e["cost_usd"], "paid_usd": e["paid_usd"], "status": e["status"],
         "settled": e["status"] == PAID}
        for e in _electricity_months(db, kind, months, today).get(month, [])
    ]
    if not partners and not power:
        return out
    if all(p["settled"] for p in partners) and all(e["settled"] for e in power):
        return out
    out["due"] = {
        "month": month,
        "due_on": due_on,
        "partners": partners,
        "electricity": power,
        "electricity_due_usd": sum((e["due_usd"] for e in power), ZERO),
        # Where the month's own figures start: the 1st, or the start of the books for the first.
        "from": month_from(first, first_month),
    }
    return out


# ---------------------------------------------------------------- monthly dues (2026-11-28)
#
# Each month is due on its own (the owner, 2026-11-28). A partner's figure for month M is their
# realized net on M's days plus their Clore coin price differences from sales dated in M; the
# first due month (`first_due_month`) also takes in every earlier day. The figures are to the cent
# as the partners page rounds them (`project._due_in_cents` over the partners): each month is the
# difference of two month-end totals in cents, and the running month ends on the page's own
# all-time figure, so the months add up to the page's total exactly.
#
# On top of a month's figure:
# - «تعديل متأخر على شهر K»: a paid month K is closed at what it was paid for (`month_due_usd`).
#   When its figure moves later (a late pool reward, a recompute across the month end), the
#   difference lands, whole, on the first unpaid month after K: normally the running month.
# - «خصم خسارة شهر K»: an unpaid month whose due is below zero can't be paid; its loss comes off
#   the next unpaid months with a positive due, oldest first, as far as they go. The rest waits.
# Payments: a month's «تم الدفع» pays exactly what is open on it and closes it. A part of a month
# (less than is open, or a withdrawal on the running month before its due date) names the month
# without closing it: it stays that month's, so the month's open amount is its due less its parts.
# An older payment that names no
# month (the "pay everything" button, or a profit payment entered by hand) pays the oldest open
# months first; whatever is left of it is ahead on the running month. A withdrawal or an
# adjustment entered by hand is not a month's payment: it is counted on the running month.
# The months' open amounts therefore add up to the partners page's «المستحق الآن», to the cent.

RUNNING, PAID, OPEN, LOSS, COVERED = "running", "paid", "open", "loss", "settled"


class DueError(ValueError):
    pass


def month_first(key: str) -> date:
    return date.fromisoformat(f"{key}-01")


def month_last(key: str) -> date:
    return _next_first(month_first(key)) - timedelta(days=1)


def _months(running: str, first_month: str | None = None) -> list[str]:
    """The due months from the first (default: the pinned or the legacy one) to `running`."""
    out, day = [], month_first(first_month or DEFAULT_FIRST_MONTH or FIRST_DUE_MONTH)
    while month_key(day) <= running:
        out.append(month_key(day))
        day = _next_first(day)
    return out


def _bucket(day: date, months: list[str]) -> str:
    """The due month a day counts in: the first due month takes in the days before it."""
    return min(max(month_key(day), months[0]), months[-1])


def _figures(db: Session, kind: str, months: list[str], today: date) -> dict[str, Any]:
    """Per partner of the side: the month figures in cents (net, price difference, both), the
    page's paid and owed in cents, and per project what is owed now (unrounded), in the partners
    page's partner set and rounding."""
    paid_now = distribution.paid_by_project(db, today)
    # What their coins moved: each month at today's worth while open, at its payment's prices once
    # paid (services/coin_value.py).
    diffs = coin_value.price_changes(db)
    by_month = coin_value.price_changes(db, by_month=True)
    # An archived or deleted project's money is still due (project.book_projects).
    projects = project.book_projects(db, kind)
    project_ids = [p.id for p in projects]
    raw: dict[int, dict[str, Decimal]] = {}
    owed_by: dict[int, dict[int, Decimal]] = defaultdict(dict)
    net_by: dict[int, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    diff_by: dict[int, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    month_of = func.date_trunc("month", PartnerAllocation.day)
    for p in projects:
        assets = distribution.project_asset_ids(db, p.id)
        earned = project._allocated(db, assets, DistributionNature.REALIZED)  # noqa: SLF001
        moved = coin_value.for_project(diffs, p.id)
        for pid in (set(project._totals(db, p.id)) | set(earned)  # noqa: SLF001
                    | {x for x, v in moved.items() if v}):
            received = paid_now.get(pid, {}).get(p.id, ZERO)
            r = raw.setdefault(pid, dict.fromkeys(("net", "paid", "diff", "owed"), ZERO))
            owed = earned.get(pid, ZERO) + moved.get(pid, ZERO) - received
            r["net"] += earned.get(pid, ZERO)
            r["paid"] += received
            r["diff"] += moved.get(pid, ZERO)
            r["owed"] += owed
            owed_by[pid][p.id] = owed
        for pid, month, net in db.execute(
                select(PartnerAllocation.partner_id, month_of, func.sum(PartnerAllocation.net_usd))
                .where(PartnerAllocation.asset_id.in_(assets or [-1]),
                       PartnerAllocation.nature == DistributionNature.REALIZED)
                .group_by(PartnerAllocation.partner_id, month_of)):
            day = month.date() if isinstance(month, datetime) else month
            net_by[pid][_bucket(day, months)] += net
    for (pid, project_id, month), value in by_month.items():
        if project_id in project_ids:
            diff_by[pid][month] += value
    ids = sorted(raw)
    page = [dict(raw[pid]) for pid in ids]
    project._due_in_cents(page, "net", "paid", "diff", "owed")  # noqa: SLF001
    # Month-end totals in cents, the page's way; the running month's is the page's own.
    ends: list[list[dict[str, Decimal]]] = []
    net_sum = dict.fromkeys(ids, ZERO)
    diff_sum = dict.fromkeys(ids, ZERO)
    for key in months[:-1]:
        rows = []
        for pid in ids:
            net_sum[pid] += net_by[pid].get(key, ZERO)
            diff_sum[pid] += diff_by[pid].get(key, ZERO)
            rows.append({"net": net_sum[pid], "paid": ZERO, "diff": diff_sum[pid],
                         "due": net_sum[pid] + diff_sum[pid]})
        project._due_in_cents(rows, "net", "paid", "diff", "due")  # noqa: SLF001
        ends.append(rows)
    ends.append([{"net": r["net"], "due": r["owed"] + r["paid"]} for r in page])
    out: dict[int, dict[str, Any]] = {}
    for i, pid in enumerate(ids):
        months_of: dict[str, dict[str, Decimal]] = {}
        before_net = before_due = ZERO
        for key, rows in zip(months, ends, strict=True):
            net, due = rows[i]["net"], rows[i]["due"]
            months_of[key] = {"net": net - before_net, "figure": due - before_due,
                              "price_diff": due - before_due - net + before_net}
            before_net, before_due = net, due
        out[pid] = {"months": months_of, "paid": page[i]["paid"], "owed": page[i]["owed"],
                    "owed_by_project": owed_by[pid]}
    return {"partners": out, "project_ids": project_ids}


def due_on(month: str) -> date:
    """A month's due date: the 1st of the month after it."""
    return _next_first(month_first(month))


def _payments(db: Session, project_ids: list[int], months: list[str]) -> dict[int, Any]:
    """Per partner: what was paid on each month (all of it, the part of it that didn't close the
    month, the press that closed it with its due then, and each press listed), and what was paid
    without a month: as a payment (oldest months first) or otherwise (withdrawals and adjustments
    entered by hand, on the running month)."""
    out: dict[int, dict[str, Any]] = defaultdict(lambda: {
        "months": {}, "loose": ZERO, "other": ZERO, "fees": defaultdict(lambda: ZERO)})
    # A row naming no project counts too (the page spreads it over the partner's projects): a
    # withdrawal entered with no project is still not a month's payment.
    for row in db.scalars(
            select(PartnerTransaction).where(
                PartnerTransaction.voided_at.is_(None),
                or_(PartnerTransaction.project_id.in_(project_ids or [-1]),
                    PartnerTransaction.project_id.is_(None)))
            .order_by(PartnerTransaction.id)):
        mine = out[row.partner_id]
        if row.kind is WithdrawalKind.FEE:
            if row.due_month is not None:
                mine["fees"][_bucket(row.due_month, months)] += row.amount_usd
            else:
                mine["other"] += row.amount_usd
            continue
        if row.due_month is not None:
            key = _bucket(row.due_month, months)
            paid = mine["months"].setdefault(key, {
                "amount": ZERO, "parts": ZERO, "close": None, "list": {}})
            paid["amount"] += row.amount_usd
            if row.month_due_usd is None:
                paid["parts"] += row.amount_usd
            elif paid["close"] is None:
                paid["close"] = {"due": row.month_due_usd, "on": row.occurred_on, "id": row.id}
            # One press is one line, however many projects it was spread over.
            press = paid["list"].setdefault(row.reference or f"#{row.id}", {
                "id": row.id, "on": row.occurred_on, "amount_usd": ZERO, "notes": row.notes,
                "closes": row.month_due_usd is not None,
                "early": row.occurred_on < due_on(key)})
            press["amount_usd"] += row.amount_usd
        elif row.kind in PAYMENTS or (row.reference or "").startswith(distribution.SETTLED):
            mine["loose"] += row.amount_usd
        else:
            mine["other"] += row.amount_usd
    return out


def _partner_months(months: list[str], figures: dict[str, Any], pays: dict[str, Any]
                    ) -> dict[str, dict[str, Any]]:
    """One partner's months, oldest first: lines, due, paid, open and status (see above). The
    page's paid in cents is what every payment of theirs adds up to, so what names no month as a
    payment is the rest of it once the months' and the other movements are taken out."""
    running = months[-1]
    paid_months = {k: v["close"] | {"amount": v["amount"]} for k, v in pays["months"].items()
                   if k != running and v["close"] is not None}
    parts = {k: v["parts"] for k, v in pays["months"].items() if v["close"] is None}
    pending: list[dict[str, Any]] = []  # {"type": "late"|"loss", "month", "amount"}, in order
    rows: dict[str, dict[str, Any]] = {}
    for key in months:
        f = figures["months"][key]
        value = f["figure"]
        lines: list[dict[str, Any]] = []
        fee = pays["fees"].get(key, ZERO)
        if fee:  # the month's platform and withdrawal fee comes off its due
            lines.append({"type": "fee", "month": key, "amount_usd": -fee})
            value -= fee
        for item in [i for i in pending if i["type"] == "late"]:
            lines.append({"type": "late", "month": item["month"], "amount_usd": item["amount"]})
            value += item["amount"]
            pending.remove(item)
        for item in [i for i in pending if i["type"] == "loss"]:
            if value <= 0:
                break
            take = min(value, -item["amount"])
            lines.append({"type": "loss", "month": item["month"], "amount_usd": -take})
            rows[item["month"]]["lines"].append(
                {"type": "moved", "month": key, "amount_usd": take})
            rows[item["month"]]["moved"] += take
            value -= take
            item["amount"] += take
            if item["amount"] >= 0:
                pending.remove(item)
        row: dict[str, Any] = {
            "month": key, "net_usd": f["net"], "price_diff_usd": f["price_diff"],
            "profit_usd": f["figure"], "lines": lines, "moved": ZERO, "paid_usd": ZERO,
            "paid_on": None, "payment_id": None, "running": key == running, "loss": False,
            "due_on": due_on(key),
            "payments": sorted(pays["months"].get(key, {"list": {}})["list"].values(),
                               key=lambda x: (x["on"], x["id"]))}
        paid = paid_months.get(key)
        if paid is not None:
            drift = value - paid["due"]
            if abs(drift) >= SETTLED_BELOW:
                pending.append({"type": "late", "month": key, "amount": drift})
            row.update(due_usd=paid["due"], status=PAID, paid_on=paid["on"],
                       payment_id=paid["id"], paid_usd=paid["due"], open_usd=ZERO)
        else:
            row["due_usd"] = value
            if value < 0 and key != running:
                row["loss"] = True
                pending.append({"type": "loss", "month": key, "amount": value})
        rows[key] = row
    # What names no month: first what each paid month took of it when it was paid, then the
    # oldest open months, the rest ahead on the running month. A month's parts are its own.
    other = pays["other"].quantize(CENT)
    loose = (figures["paid"] - other
             - sum((p["amount"] for p in pays["months"].values()), ZERO)
             - sum(pays["fees"].values(), ZERO))
    for paid in paid_months.values():
        loose -= paid["due"] - paid["amount"]
    for key in months:
        row = rows[key]
        if row.get("status") == PAID:
            continue
        # A loss month's due is what is left of its loss once later months took it off.
        row["due_usd"] += row["moved"]
        mine = parts.get(key, ZERO)
        open_ = row["due_usd"] - mine
        if key == running:
            take = loose
        else:
            take = min(loose, open_) if loose > 0 and open_ > 0 else ZERO
        loose -= take
        row["paid_usd"] = mine + take + (other if key == running else ZERO)
        row["open_usd"] = row["due_usd"] - row["paid_usd"]
        if key == running:
            row["status"] = RUNNING
        elif row["loss"]:
            row["status"] = LOSS
        elif row["open_usd"] >= SETTLED_BELOW:
            row["status"] = OPEN
        else:
            row["status"] = COVERED
    for row in rows.values():
        del row["moved"], row["loss"]
    return rows


def _electricity_months(db: Session, kind: str, months: list[str], today: date
                        ) -> dict[str, list[dict[str, Any]]]:
    """Each project's electricity per month: the month's cost (the real bill's gap included, as
    on the bill table and in the electricity due) and what is still open of it, the payments
    covering the oldest months first."""
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in project.book_projects(db, kind):
        if not project.listed(db, p):  # deleted, and nothing owed on it any more
            continue
        assets = distribution.project_asset_ids(db, p.id)
        left = distribution.electricity_paid(db, p.id)
        # Each month is the cents of the cost to its end less the cents of the cost to the end of
        # the month before, so the months add up to the all-time electricity, to the cent, and a
        # month paid at the figure shown is paid (the partner months are built the same way).
        raw = before = ZERO
        for key in months:
            first = None if key == months[0] else month_first(key)
            last = today if key == months[-1] else month_last(key)
            raw += project._money_flow(db, p.id, assets, first, last)["electricity"]  # noqa: SLF001
            raw += electricity_bill.gap_usd(db, assets, first, last)
            cost = raw.quantize(CENT) - before
            before = raw.quantize(CENT)
            covered = min(max(left, ZERO), max(cost, ZERO)).quantize(CENT)
            left -= cost
            if not cost and not covered:
                continue
            open_ = cost - covered
            out[key].append({
                "project_id": p.id, "project": p.name,
                "archived_at": p.archived_at, "deleted_at": p.deleted_at,
                "cost_usd": cost, "paid_usd": covered,
                "open_usd": open_,
                "status": RUNNING if key == months[-1] else (
                    OPEN if open_ >= SETTLED_BELOW else PAID)})
    return out


def _shown(row: dict[str, Any]) -> bool:
    """A partner's month with anything on it."""
    return any((row["profit_usd"], row["lines"], row["paid_usd"], row["open_usd"]))


def running_month(today: date, first_month: str | None = None) -> str:
    """The business month under way (never before the first due month, `first_month`; give
    `first_due_month(db)`)."""
    return max(month_key(today), first_month or FIRST_DUE_MONTH)


def _months_to(db: Session, today: date) -> list[str]:
    """Every due month from the first to the running one."""
    first_month = first_due_month(db)
    return _months(running_month(today, first_month), first_month)


def partner_months(db: Session, kind: str, today: date | None = None
                   ) -> dict[int, dict[str, dict[str, Any]]]:
    """{partner: {month: their line}} for one side, oldest month first."""
    today = today or accounting.business_today(db)
    months = _months_to(db, today)
    figures = _figures(db, kind, months, today)
    pays = _payments(db, figures["project_ids"], months)
    _pending_fees(db, kind, months, figures, pays)
    return {pid: _partner_months(months, f, pays[pid])
            for pid, f in figures["partners"].items()}


def _pending_fees(db: Session, kind: str, months: list[str], figures: dict[str, Any],
                  pays: dict[str, Any]) -> None:
    """Each month not paid yet shows the fee the rules give it, even before `ensure_fees` (the
    sync pass, a payment) has written it, so a month's due never changes when it is first paid.
    What the written fees and the page's paid count is moved by the same difference."""
    rules = fee_rules(db, kind)
    for pid, f in figures["partners"].items():
        if not f["owed_by_project"]:
            continue
        mine = pays[pid]
        for key in months:
            if key != months[-1] and (mine["months"].get(key) or {}).get("close"):
                continue  # a paid month keeps the fee it has
            target = fee_for(_rule_for(rules, key, pid), f["months"][key]["figure"])
            have = mine["fees"].get(key, ZERO)
            if abs(have - target) >= SETTLED_BELOW:
                mine["fees"][key] = target
                f["paid"] += target - have


def open_count(db: Session, kind: str) -> dict[str, Any]:
    """The sidebar badge: how many (partner, ended month) lines are open, and their total."""
    rows = [r for months in partner_months(db, kind).values() for r in months.values()
            if r["status"] == OPEN]
    return {"open_count": len(rows), "open_usd": sum((r["open_usd"] for r in rows), ZERO)}


def monthly(db: Session, kind: str, *, electricity: bool = True) -> dict[str, Any]:
    """The dues page: every month from the first due month, newest first, each with a line per
    partner and the electricity per project, and the count and total of what is open on ended
    months (the sidebar badge)."""
    today = accounting.business_today(db)
    months = _months_to(db, today)
    running = months[-1]
    lines = partner_months(db, kind, today)
    names = dict(db.execute(select(Partner.id, Partner.name)).all())
    power = _electricity_months(db, kind, months, today) if electricity else {}
    blocks = []
    for key in reversed(months):
        partners = [{"id": pid, "name": names[pid], **lines[pid][key]}
                    for pid in sorted(lines) if _shown(lines[pid][key])]
        blocks.append({
            "month": key, "running": key == running,
            "from": month_from(month_first(key), months[0]), "to": month_last(key),
            "due_on": due_on(key), "days_left": (due_on(key) - today).days,
            "partners": partners,
            "electricity": power.get(key, []),
            "total_due_usd": sum((r["due_usd"] for r in partners), ZERO),
            "total_open_usd": sum((r["open_usd"] for r in partners if r["status"] == OPEN),
                                  ZERO),
        })
    open_lines = [r for b in blocks for r in b["partners"] if r["status"] == OPEN]
    return {"kind": kind, "today": today, "running": running, "months": blocks,
            "open_count": len(open_lines),
            "open_usd": sum((r["open_usd"] for r in open_lines), ZERO)}


# ---------------------------------------------------------------- platform and withdrawal fee
#
# The owner sets it (2026-12-01): from a month on, a default for every partner and, if wanted, one
# per partner: a fixed amount a month, a percentage of the month's profit, or none. The rules are
# kept in `app_settings` (FEES_KEY + side) as versions by month, so a change applies from its month
# on and never rewrites a month before it. With none stored there is no fee (MONTHLY_FEE, 0); a
# panel from before migration 0046 has its owner's $1.25 a month from 2026-11 stored.
#
# Each month's fee is a transaction (WithdrawalKind.FEE) naming its month, so every page counts it.
# `ensure_fees` brings them in line with the rules: a month not paid yet (the running one
# included) follows them, its fee added, changed or voided; a paid month keeps the fee it has, and
# one that never had one gets it once (its due was closed, so it lands on the next month as a late
# change). A fee is never more than the month's profit, and a month without profit pays none.

FEES_KEY = "partner_fees_"
FEE_MODES = ("fixed", "percent", "none")


class FeeError(ValueError):
    pass


def _default_rules(db: Session) -> dict[str, Any]:
    rule = ({"mode": "fixed", "value": str(MONTHLY_FEE)} if MONTHLY_FEE > 0
            else {"mode": "none", "value": "0"})
    return {"versions": [{"from": first_due_month(db), "default": rule, "partners": {}}]}


def fee_rules(db: Session, kind: str) -> dict[str, Any]:
    """{"versions": [{"from": "YYYY-MM", "default": rule, "partners": {"<id>": rule}}]}, oldest
    first; a rule is {"mode": "fixed"|"percent"|"none", "value": "<USD or percent>"}."""
    row = db.scalars(
        select(AppSetting).where(AppSetting.key == FEES_KEY + kind)
        .order_by(AppSetting.effective_from.desc(), AppSetting.id.desc()).limit(1)).first()
    if row is None or not isinstance(row.value, dict) or not row.value.get("versions"):
        return _default_rules(db)
    return row.value


def _clean_rule(rule: Any) -> dict[str, str]:
    if not isinstance(rule, dict) or rule.get("mode") not in FEE_MODES:
        raise FeeError("a fee is fixed, percent or none")
    if rule["mode"] == "none":
        return {"mode": "none", "value": "0"}
    try:
        value = Decimal(str(rule.get("value")))
    except ArithmeticError as exc:
        raise FeeError("the fee is a number") from exc
    if not value.is_finite() or value < 0 or (rule["mode"] == "percent" and value > 100):
        raise FeeError("the fee is 0 or more (a percentage at most 100)")
    if value > 10_000:
        raise FeeError("the fee is too large")
    return {"mode": rule["mode"], "value": str(value.normalize() if value else Decimal(0))}


def set_fee_rules(db: Session, ctx: AuditContext, kind: str, from_month: str,
                  default: Any, partners: dict[str, Any], user_id: int | None
                  ) -> dict[str, Any]:
    """A new version of the rules from `from_month` on (it replaces any from that month or later),
    then every month not paid yet follows it."""
    if not re.fullmatch(MONTH_RE, from_month or ""):
        raise FeeError("the month is YYYY-MM")
    from_month = max(from_month, first_due_month(db))
    version = {"from": from_month, "default": _clean_rule(default),
               "partners": {str(int(pid)): _clean_rule(r) for pid, r in (partners or {}).items()}}
    before = fee_rules(db, kind)
    after = {"versions": [v for v in before["versions"] if v["from"] < from_month] + [version]}
    when = datetime.now(UTC)
    db.add(AppSetting(key=FEES_KEY + kind, value=after, effective_from=when,
                      reason="Partner fees", created_by=user_id))
    db.flush()
    audit.record(db, ctx, "set_setting", "app_setting", FEES_KEY + kind, {"value": before},
                 {"value": after, "effective_from": when})
    ensure_fees(db, ctx, kind)
    return after


def _rule_for(rules: dict[str, Any], month: str, partner_id: int) -> dict[str, str] | None:
    versions = [v for v in rules["versions"] if v["from"] <= month]
    if not versions:
        return None
    v = versions[-1]
    return v["partners"].get(str(partner_id)) or v["default"]


def fee_for(rule: dict[str, str] | None, profit: Decimal) -> Decimal:
    """The fee a month with this profit pays under the rule: never more than the profit."""
    if rule is None or rule["mode"] == "none" or profit <= 0:
        return ZERO
    value = Decimal(rule["value"])
    fee = value if rule["mode"] == "fixed" else profit * value / 100
    return min(fee, profit).quantize(CENT, rounding=ROUND_FLOOR)


def ensure_fees(db: Session, ctx: AuditContext, kind: str, today: date | None = None) -> int:
    """Brings each partner's monthly fee in line with the rules (see above). Returns how many fees
    were added, changed or voided."""
    today = today or accounting.business_today(db)
    months = _months_to(db, today)
    running = months[-1]
    figures = _figures(db, kind, months, today)
    if not figures["partners"]:
        return 0
    rules = fee_rules(db, kind)
    pays = _payments(db, figures["project_ids"], months)
    live: dict[tuple[int, str], list[PartnerTransaction]] = defaultdict(list)
    ever: set[tuple[int, str]] = set()
    # This side's fees only: a partner in both a GPU and an ASIC project has each side's fee on
    # that side's project. Reading the other side's as its own made the two passes void and add
    # each other's fee every sync (seen live on 2026-12-05).
    for row in db.scalars(select(PartnerTransaction).where(
            PartnerTransaction.kind == WithdrawalKind.FEE,
            PartnerTransaction.due_month.is_not(None),
            PartnerTransaction.project_id.in_(figures["project_ids"] or [-1]),
            PartnerTransaction.partner_id.in_(list(figures["partners"])))
            .order_by(PartnerTransaction.id)):
        key = (row.partner_id, _bucket(row.due_month, months))
        ever.add(key)
        if row.voided_at is None:
            live[key].append(row)
    changed = 0
    for pid, f in figures["partners"].items():
        owed = f["owed_by_project"]
        if not owed:
            continue
        project_id = max(sorted(owed), key=lambda p: owed[p])
        for key in months:
            target = fee_for(_rule_for(rules, key, pid), f["months"][key]["figure"])
            closed = key != running and (pays[pid]["months"].get(key) or {}).get("close")
            rows = live.get((pid, key), [])
            if closed:  # a paid month keeps its fee; one that never had one gets it once
                if (pid, key) not in ever and target > 0:
                    _add_fee(db, ctx, kind, pid, project_id, key, target, today)
                    changed += 1
                continue
            have = sum((r.amount_usd for r in rows), ZERO)
            if abs(have - target) < SETTLED_BELOW:
                continue
            changed += 1
            for extra in rows[1:] if target > 0 else rows:
                distribution.void_transaction(db, ctx, extra, FEE_CHANGED)
            if target <= 0:
                continue
            if rows:
                before = rows[0].amount_usd
                rows[0].amount_usd = target
                db.flush()
                audit.record(db, ctx, "update", "partner_transaction", rows[0].id,
                             {"amount_usd": before}, {"amount_usd": target})
            else:
                _add_fee(db, ctx, kind, pid, project_id, key, target, today)
    return changed


def _add_fee(db: Session, ctx: AuditContext, kind: str, pid: int, project_id: int, key: str,
             amount: Decimal, today: date) -> None:
    distribution.record_transaction(
        db, ctx, partner_id=pid, project_id=project_id, amount_usd=amount,
        kind=WithdrawalKind.FEE, occurred_on=today, notes=None,
        reference=f"fee:{kind}:{key}:{pid}", due_month=month_first(key))


def fees_view(db: Session, kind: str) -> dict[str, Any]:
    """The rules with each partner of the side by name, for the settings window."""
    names = dict(db.execute(select(Partner.id, Partner.name)).all())
    today = accounting.business_today(db)
    months = _months_to(db, today)
    ids = sorted(_figures(db, kind, months, today)["partners"])
    return {"kind": kind, "running": months[-1], **fee_rules(db, kind),
            "partners": [{"id": pid, "name": names.get(pid)} for pid in ids]}


def lock_key(kind: str, partner_id: int) -> str:
    return f"dues:{kind}:{partner_id}"


def pay_month(db: Session, ctx: AuditContext, kind: str, partner_id: int, month: str,
              on: date | None = None, amount: Decimal | None = None, notes: str | None = None
              ) -> list[PartnerTransaction]:
    """A payment of one partner's month, as one press (one reference, undone as one) spread over
    their projects on this side the way the "paid" button spreads an amount, each row tied to the
    month (the owner, 2026-11-29):
    - no amount, or all that is open on an ended month: «تم الدفع», which closes the month at
      its due (carried on every row);
    - less than that: a part of the due, which leaves the rest open;
    - on the running month (before its due date): a withdrawal of part of what it has made so
      far, with the owner's reason if given. It stays on that month when the month ends, so the
      month's due at its date is what is left.
    `notes` is kept on every row (the reason for paying before the due date)."""
    today = accounting.business_today(db)
    on = on or today
    if on > today:
        raise DueError("a date in the future")
    first_month = first_due_month(db)
    running = running_month(today, first_month)
    if month > running:
        raise DueError("that month has not started")
    if month < first_month:
        raise DueError("that month is part of the first due month")
    if month == running and amount is None:
        raise DueError("a running month is paid in part: give the amount")
    if amount is not None and amount <= 0:
        raise DueError("the amount is more than zero")
    notes = (notes or "").strip()[:500] or None
    # One press at a time per partner and side: a second press waits for the first to commit,
    # then reads the month as paid and records nothing.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
               {"key": lock_key(kind, partner_id)})
    ensure_fees(db, ctx, kind, today)
    months = _months(running, first_month)
    figures = _figures(db, kind, months, today)
    if partner_id not in figures["partners"]:
        raise DueError("nothing is owed to this partner on this side")
    pays = _payments(db, figures["project_ids"], months)
    row = _partner_months(months, figures["partners"][partner_id], pays[partner_id])[month]
    if row["status"] == PAID:
        raise DueError("that month is already paid")
    if row["status"] == LOSS:
        raise DueError("that month is a loss: nothing to pay")
    open_ = row["open_usd"]
    if open_ < SETTLED_BELOW:
        raise DueError("nothing is open on that month")
    if amount is not None and amount > open_ + SETTLED_BELOW:
        raise DueError("more than is open on that month")
    closes = month != running and (amount is None or amount >= open_ - SETTLED_BELOW)
    amount = row["open_usd"] if closes else amount.quantize(CENT)
    owed = figures["partners"][partner_id]["owed_by_project"]
    order = sorted(owed)
    pay: dict[int, Decimal] = {}
    left = amount
    for project_id in order:
        room = max(owed[project_id], ZERO).quantize(CENT, rounding=ROUND_FLOOR)
        take = left if project_id == order[-1] else min(room, left)
        if take > 0:
            pay[project_id] = take
            left -= take
    reference = f"{distribution.SETTLED}{uuid4().hex}"
    # A closed month keeps its coins at the prices it was paid at (services/coin_value.py).
    kept = coin_value.month_prices(db) if closes else None
    return [distribution.record_transaction(
        db, ctx, partner_id=partner_id, project_id=project_id, amount_usd=value,
        kind=WithdrawalKind.SETTLEMENT, occurred_on=on, reference=reference, notes=notes,
        due_month=month_first(month), month_due_usd=row["due_usd"] if closes else None,
        month_prices=kept)
        for project_id, value in pay.items()]


def open_months(lines: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """A partner's ended months with something open on them, oldest first."""
    return [{"month": key, "open_usd": r["open_usd"]} for key, r in lines.items()
            if r["status"] == OPEN]


def month_view(db: Session, kind: str, month: str, statement: dict[str, Any]) -> None:
    """The partners page on one month (`project.partners_statement` for its days): each partner's
    owed is that month's due, with its open amount and status for «تم الدفع»; the all-time owed
    stays as `all_owed`; `month` says whether it is running and what earlier months have open."""
    today = accounting.business_today(db)
    first_month = first_due_month(db)
    running = running_month(today, first_month)
    if month > running:
        return
    lines = partner_months(db, kind, today)
    for p in statement["partners"]:
        line = lines.get(p["id"], {}).get(month)
        p["all_owed"] = p["owed"]
        p["all_paid"] = p["paid"]
        # The month's own: its due, what was paid on it and what is still open of it.
        p["due"] = line["due_usd"] if line else ZERO
        p["paid"] = line["paid_usd"] if line else ZERO
        p["owed"] = line["open_usd"] if line else ZERO
        p["month"] = ({k: line[k] for k in ("due_usd", "paid_usd", "open_usd", "status",
                                             "paid_on", "payment_id", "lines", "payments",
                                             "due_on")}
                      if line else None)
    # No price change in the month, and the month's dues cover exactly the statement's days (the
    # first due month also takes in the days before it): the shown net is the month's net in the
    # dues' own cents, so net - paid is the due to the cent and the net column adds up to the
    # side's net rounded. The odd cent goes into the net (and its income), never into the due.
    books_from = db.scalar(select(func.min(PartnerAllocation.day)))
    same_days = month != first_month or books_from is None or books_from >= month_first(month)
    mine = [(p, lines.get(p["id"], {}).get(month)) for p in statement["partners"]]
    if same_days and all(line is None or line["price_diff_usd"] == 0 for _p, line in mine):
        for p, line in mine:
            shown = line["net_usd"] if line else ZERO
            if p["net"] == p["revenue"] - sum((p[k] for k in project.COST_KEYS), ZERO):
                p["revenue"] += shown - p["net"]
            p["net"] = shown
        for key in ("net", "revenue"):
            statement["totals"][key] = sum((p[key] for p in statement["partners"]), ZERO)
    statement["totals"]["all_owed"] = statement["totals"]["owed"]
    statement["totals"]["all_paid"] = statement["totals"]["paid"]
    for key in ("owed", "paid", "due"):
        statement["totals"][key] = sum((p[key] for p in statement["partners"]), ZERO)
    if "side" in statement:
        project.reconcile(statement)  # the net column changed: what it leaves out did too
    # What the month's dues add to or take off its profit, by kind (lines of the partners shown):
    # the platform and withdrawal fee, a change to a month after it was paid, a loss taken off.
    adjust = dict.fromkeys(("fee", "late", "loss"), ZERO)
    for _p, line in mine:
        for item in line["lines"] if line else []:
            if item["type"] in adjust:
                adjust[item["type"]] += item["amount_usd"]
    statement["month"] = {
        "month": month, "running": month == running, "adjustments": adjust,
        "earlier_open_usd": sum((r["open_usd"] for rows in lines.values()
                                 for key, r in rows.items()
                                 if key < month and r["status"] == OPEN), ZERO),
    }

"""Partner invoices (the owner's requests of 2026-11-28): what one partner earned over a period,
what came off it, how their cards worked (in days), the electricity at the tariff in the local
currency and their capital; saved with the partner so it is never lost.

- **Period:** [start, end): from a 1st to the next 1st by default. The first due month (November
  2026) starts at the start of the books, as on the dues page, so its invoice adds up to what was
  paid. The dates can be changed; the invoice then covers exactly those days.
- **Money:** the partner's realized figures for the days (`partner_period`). When the period is its
  due month exactly, the net is the dues page's (what is paid, to the cent) and its adjustments
  (coin price difference, late changes, a loss taken off) are listed; income is then net + costs,
  so the statement always adds up. The month's payment (amount and day) is shown whenever the
  period ends in a paid month.
- **Payments:** the month's own payments are listed: parts, withdrawals before the due date (with
  the owner's reason) and the press that closed it, then what is still open after them.
- **Real bill:** their part of a real electricity bill's gap (landed in the period) is its own
  line under the panel's electricity, with the bill, so a credit to the ticked partners shows.
- **Saved and live (2026-11-29):** `save` keeps the whole invoice (`PartnerInvoice.data`) under a
  number. It follows the books: every read works it out again in memory (`view`; a read writes
  nothing), so it shows today's figures, a paid month's too (the owner, 2026-12-01); a payment
  or its undoing stores it (`refresh`). `final` says the month is paid: its local figures then
  stay at the rate it was made at. A change after the payment (its fee, a late reward) is
  settled on a later month and the invoice says which (`moved`). A payment of a month keeps the
  month's invoice with the partner (saving one if there is none).
- **Local currency:** every local figure is at the rate in force at the period's end.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO, cents
from app.core.timeutil import utcnow
from app.models import DailyDevicePnl, PartnerInvoice
from app.services import accounting, audit, dues, electricity_bill, exports, local_currency
from app.services.audit import AuditContext
from app.services.partner_period import partner_period

MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
MONTHS_AR = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر",
             "أكتوبر", "نوفمبر", "ديسمبر")
MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July", "August",
             "September", "October", "November", "December")
MAX_DAYS = 370
CENT = Decimal("0.01")


class InvoiceError(ValueError):
    pass


def month_name(month: str, lang: str) -> str:
    year, m = month.split("-")
    return f"{(MONTHS_AR if lang == 'ar' else MONTHS_EN)[int(m) - 1]} {year}"


def default_period(db: Session, month: str) -> tuple[date, date]:
    """[start, end) of a month's invoice: its 1st to the next 1st; the first due month from the
    start of the books, as the dues page counts it."""
    if not MONTH_RE.match(month):
        raise InvoiceError("month must be YYYY-MM")
    first = dues.month_first(month)
    if dues.month_from(first, dues.first_due_month(db)) is None:
        start = db.scalar(select(func.min(DailyDevicePnl.day)))
        first = min(first, start) if start else first
    return first, dues.month_last(month) + timedelta(days=1)


def _cents(v: Decimal) -> Decimal:
    return cents(v)  # half-up, as every page and PDF shows it


def _status(running: bool, line: dict[str, Any] | None) -> str:
    if running:
        return "running"
    if line and line["status"] in ("paid", "settled") and line["paid_usd"] > 0:
        return "paid"
    return "loss" if line and line["status"] == "loss" else "open"


def build(db: Session, kind: str, partner_id: int, start: date, end: date,
          rate: Decimal | None = None) -> dict[str, Any]:
    """The invoice for [start, end), as JSON-ready values; local figures at `rate`, else at the
    rate in force at the period's end. LookupError: no such partner. InvoiceError: a bad
    period."""
    if end <= start:
        raise InvoiceError("the end must be after the start")
    if (end - start).days > MAX_DAYS:
        raise InvoiceError("period too long")
    today = accounting.business_today(db)
    last = end - timedelta(days=1)
    if start > today:
        raise InvoiceError("the period has not started")
    month = dues.month_key(last)
    period = partner_period(db, kind, partner_id, start, last, rate)
    line = None
    theirs: dict[str, Any] = {}
    first_month = dues.first_due_month(db)
    if first_month <= month <= dues.running_month(today, first_month):
        theirs = dues.partner_months(db, kind, today).get(partner_id, {})
        line = theirs.get(month)
    whole = line is not None and (start, end) == default_period(db, month)

    t = period["totals"]
    fees, power, other = _cents(t["fees"]), _cents(t["electricity"]), _cents(t["expenses"])
    # Their part of a real bill's gap is inside their electricity: shown on its own line, a
    # credit when the bill came in under the panel's figure.
    bill = _cents(t["electricity_bill"])
    net = Decimal(line["net_usd"]) if whole else _cents(t["net"])
    revenue = net + fees + power + other  # the statement adds up to the net paid, to the cent
    rental = min(_cents(t["rental_usd"]), max(revenue, ZERO))
    # The month's fixed platform and withdrawal fee (dues.MONTHLY_FEE) is shown with the
    # platform's fees, so it comes off the net; income stays what it was.
    platform_fees = fees
    fixed_fee = ZERO
    if whole:
        fixed_fee = -sum((Decimal(x["amount_usd"]) for x in line["lines"] if x["type"] == "fee"),
                         ZERO)
    fees, net = fees + fixed_fee, net - fixed_fee
    adjustments: list[dict[str, Any]] = []
    if whole:
        if abs(line["price_diff_usd"]) >= CENT:
            adjustments.append({"type": "price_diff", "month": month,
                                "amount_usd": line["price_diff_usd"]})
        adjustments += [{"type": x["type"], "month": x["month"], "amount_usd": x["amount_usd"]}
                        for x in line["lines"] if x["type"] != "fee"]
    total = net + sum((Decimal(a["amount_usd"]) for a in adjustments), ZERO)
    status = _status(last >= today, line)
    rate = period["electricity"]["local_usd"]
    currency = local_currency.current(db)

    def local(usd: Decimal | None) -> Decimal | None:
        """In the local currency at its stored rate, to its last place."""
        return local_currency.to_local(db, usd, rate)

    payments = [{"on": p["on"], "amount_usd": _cents(p["amount_usd"]), "notes": p["notes"],
                 "early": p["early"], "closes": p["closes"]}
                for p in (line["payments"] if line else [])]
    listed = sum((p["amount_usd"] for p in payments), ZERO)
    # Paid on the month but not by its own presses (an older payment that named no month).
    other_paid = _cents(line["paid_usd"]) - listed if line and status != "paid" else ZERO
    return audit.to_jsonable(exports.plain({
        "partner": period["partner"], "kind": kind, "month": month,
        # The local currency it was made in: a voided invoice keeps its names and decimals.
        "local_currency": {**currency.fields(), "is_usd": currency.is_usd,
                           "subunit_factor": currency.subunit_factor},
        "month_name": {"ar": month_name(month, "ar"), "en": month_name(month, "en")},
        "from": start, "to": end, "last": last, "issued_on": today, "number": None,
        "days": period["days"], "status": status, "whole_month": whole,
        "due_on": dues.due_on(month), "days_left": (dues.due_on(month) - today).days,
        "paid": ({"usd": line["paid_usd"], "local": local(line["paid_usd"]), "on": line["paid_on"],
                  "month": month} if status == "paid" else None),
        # The month's own payments: parts, withdrawals before the due date (with the reason) and
        # the press that closed it; what is still open on the month after them.
        "payments": payments,
        # A change to this month after it was paid (its fee, a late reward...) is settled on a
        # later month: which, and how much (negative: taken off there).
        "moved": next(({"month": key, "month_name": {"ar": month_name(key, "ar"),
                                                     "en": month_name(key, "en")},
                        "usd": _cents(x["amount_usd"])}
                       for key, r in theirs.items() if key > month for x in r["lines"]
                       if x["type"] == "late" and x["month"] == month), None)
        if whole and status == "paid" else None,
        "other_paid_usd": other_paid if abs(other_paid) >= CENT else ZERO,
        "open_usd": (_cents(line["open_usd"]) if line and status not in ("paid", "loss")
                     and (payments or abs(other_paid) >= CENT) else None),
        "open_local": (local(_cents(line["open_usd"])) if line and status not in ("paid", "loss")
                     and (payments or abs(other_paid) >= CENT) else None),
        "money": {"rental_usd": rental, "mining_usd": revenue - rental, "revenue_usd": revenue,
                  "fees_usd": fees, "platform_fees_usd": platform_fees,
                  "fixed_fee_usd": fixed_fee,
                  "fixed_fee_local": local(fixed_fee) if fixed_fee else None,
                  "electricity_usd": power - bill, "bill_usd": bill,
                  "electricity_local": period["electricity"]["cost_local"],
                  "panel_electricity_local": local(power - bill),
                  "expenses_usd": other, "net_usd": net, "net_local": local(net),
                  "adjustments": adjustments, "total_usd": total, "total_local": local(total)},
        "bills": _bills(db, partner_id, [p["id"] for p in period["projects"]], start, last),
        "electricity": period["electricity"],
        "work": period["work"],
        "recovery": period["recovery"],
        "projects": [{k: p[k] for k in ("id", "name", "deleted", "percent", "kwh",
                                         "electricity_local", "price",
                                         "rental_pct", "mining_pct", "worked_days", "net",
                                         "revenue", "rental_usd", "mining_usd", "electricity")}
                     for p in period["projects"]],
        "expenses": period["expenses"],
    }))


def _bills(db: Session, partner_id: int, project_ids: list[int], start: date, last: date
           ) -> list[dict[str, Any]]:
    """The real electricity bills whose gap landed on this partner in [start, last] (it lands on a
    bill's last day): the bill, the panel's figure, and their part of the difference."""
    out = []
    for b in electricity_bill.listing(db, project_ids):
        if b["voided_at"] is not None or not start <= b["period_end"] <= last:
            continue
        mine = next((p for p in b["partners"] if p["partner_id"] == partner_id), None)
        if mine is None or not mine["gap_usd"]:
            continue
        out.append({"project": b["project"], "from": b["period_start"], "to": b["period_end"],
                    "amount": b["amount"], "currency": b["currency"],
                    "bill_usd": _cents(b["amount_usd"]), "panel_usd": _cents(b["panel_usd"]),
                    "percent": mine["percent"], "gap_usd": _cents(mine["gap_usd"])})
    return out


def _number(db: Session, kind: str, month: str, partner_id: int) -> str:
    base = f"INV-{'G' if kind == 'gpu' else 'A'}-{month.replace('-', '')}-{partner_id:03d}"
    taken = set(db.scalars(select(PartnerInvoice.number).where(
        PartnerInvoice.number.like(f"{base}%"))))
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def _issue(data: dict[str, Any], number: str, issued_on: str) -> dict[str, Any]:
    """A built invoice under its number. It follows the books (refreshed whenever it is read);
    `final` says its month is paid."""
    return {**data, "number": number, "issued_on": issued_on,
            "updated_at": utcnow().isoformat(timespec="seconds"),
            "final": data["status"] == "paid"}


def save(db: Session, ctx: AuditContext, kind: str, partner_id: int, start: date, end: date,
         *, payment_reference: str | None = None, user_id: int | None = None) -> PartnerInvoice:
    built = build(db, kind, partner_id, start, end)
    data = _issue(built, _number(db, kind, built["month"], partner_id), built["issued_on"])
    row = PartnerInvoice(kind=kind, partner_id=partner_id, number=data["number"],
                         month=data["month"] if data["whole_month"] else None,
                         period_start=start, period_end=end, issued_on=date.fromisoformat(
                             data["issued_on"]), payment_reference=payment_reference, data=data,
                         created_by=user_id)
    db.add(row)
    db.flush()
    audit.record(db, ctx, "create", "partner_invoice", row.id, None,
                 {"number": row.number, "partner_id": partner_id, "from": start.isoformat(),
                  "to": end.isoformat(), "total_usd": data["money"]["total_usd"]})
    return row


def live(row: PartnerInvoice) -> bool:
    """Every saved invoice follows the books until it is voided, a paid month's too (the owner,
    2026-12-01): `final` only says its month is paid."""
    return row.voided_at is None


def _kept_rate(row: PartnerInvoice) -> Decimal | None:
    """The rate a paid (final) invoice was made at: its local figures stay as they were sent."""
    if not row.data.get("final"):
        return None
    kept = (row.data.get("electricity") or {}).get("local_usd")
    return Decimal(str(kept)) if kept not in (None, "") else None


def view(db: Session, row: PartnerInvoice) -> dict[str, Any]:
    """A saved invoice as it reads now, worked out without writing anything (what a GET shows):
    a live one rebuilt from the books (same number, same issue date; a paid one at the rate it
    was made at), a voided one as it was kept."""
    if not live(row):
        return row.data
    try:
        built = build(db, row.kind, row.partner_id, row.period_start, row.period_end,
                      _kept_rate(row))
    except (InvoiceError, LookupError):
        return row.data  # kept as it was rather than lost
    return _issue(built, row.number, row.data["issued_on"])


def refresh(db: Session, row: PartnerInvoice) -> PartnerInvoice:
    """A saved invoice that is still live, rebuilt from the books and stored (`view`), after a
    payment or its undoing. A voided one is left as it is."""
    if live(row):
        row.data = view(db, row)
        db.flush()
    return row


def _month_rows(db: Session, kind: str, partner_id: int, month: str) -> list[PartnerInvoice]:
    """This partner's invoices ending in that month, voided ones left out."""
    first = dues.month_first(month)
    return list(db.scalars(select(PartnerInvoice).where(
        PartnerInvoice.kind == kind, PartnerInvoice.partner_id == partner_id,
        PartnerInvoice.voided_at.is_(None),
        PartnerInvoice.period_end > first,
        PartnerInvoice.period_end <= dues.due_on(month)).order_by(PartnerInvoice.id)))


def after_month_paid(db: Session, ctx: AuditContext, kind: str, partner_id: int, month: str,
                     reference: str | None, user_id: int | None, *, closes: bool = True
                     ) -> PartnerInvoice:
    """After a payment of a month: the month's invoice is kept with the partner (saved by itself
    if there is none) and shows the payment. When the payment closes the month, the invoice is
    tied to it and becomes final; a part of the month or a withdrawal before the due date leaves
    it live."""
    start, end = default_period(db, month)
    rows = _month_rows(db, kind, partner_id, month)
    own = next((r for r in rows if (r.period_start, r.period_end) == (start, end)
                and r.payment_reference is None), None)
    if own is None:
        own = save(db, ctx, kind, partner_id, start, end, user_id=user_id)
        rows.append(own)
    if closes:
        own.payment_reference = reference
    for row in rows:
        refresh(db, row)
    return own


def after_payment_undone(db: Session, kind: str, partner_id: int, due_month: date | None,
                         reference: str | None) -> None:
    """Undoing a payment of a month: the month's invoices follow the books again (the one tied to
    the payment is untied), so they show the money as owed once more."""
    if due_month is None:
        return
    for row in _month_rows(db, kind, partner_id, dues.month_key(due_month)):
        if reference and row.payment_reference == reference:
            row.payment_reference = None
        row.data = {**row.data, "final": False}
        refresh(db, row)


def void(db: Session, ctx: AuditContext, row: PartnerInvoice, reason: str) -> PartnerInvoice:
    if row.voided_at is not None:
        raise InvoiceError("already voided")
    row.voided_at, row.void_reason = utcnow(), reason
    audit.record(db, ctx, "void", "partner_invoice", row.id, None,
                 {"number": row.number, "reason": reason})
    return row


def summary(row: PartnerInvoice, data: dict[str, Any] | None = None) -> dict[str, Any]:
    d = data if data is not None else row.data
    return {"id": row.id, "number": row.number, "kind": row.kind, "partner_id": row.partner_id,
            "partner": d["partner"]["name"], "month": d["month"],
            "month_name": d["month_name"], "from": row.period_start, "to": row.period_end,
            "issued_on": row.issued_on, "status": d["status"], "total_usd": d["money"]["total_usd"],
            "net_usd": d["money"]["net_usd"], "voided_at": row.voided_at,
            "void_reason": row.void_reason, "automatic": row.payment_reference is not None,
            "live": live(row), "updated_at": d.get("updated_at")}


def listing(db: Session, kind: str, partner_id: int | None = None) -> list[dict[str, Any]]:
    """Saved invoices, newest period first. With a partner, their live ones are worked out as the
    books are now (in memory: a read writes nothing), so the totals listed are today's."""
    query = select(PartnerInvoice).where(PartnerInvoice.kind == kind)
    if partner_id is not None:
        query = query.where(PartnerInvoice.partner_id == partner_id)
    rows = list(db.scalars(query.order_by(PartnerInvoice.period_start.desc(),
                                          PartnerInvoice.id.desc())))
    if partner_id is None:
        return [audit.to_jsonable(summary(r)) for r in rows]
    return [audit.to_jsonable(summary(r, view(db, r))) for r in rows]

"""Undo the last action (the owner, 2026-11-29), from Settings, with the action password.

The last action is the newest request a person made that changed something: every audit row it
wrote (one press can write several, e.g. a payment spread over projects). It is undone through each
service's own way back, so the books follow as they would after the reverse action entered by hand:
a payment or withdrawal is taken back, an expense, an electricity payment or bill, an invoice or a
coin sale is voided, a void is reversed, a tariff entered is removed (or one removed is put back)
and a setting returns to its value before. Figures are worked out again where the action moved
them. An action with no safe way back (a device edited, a user added...) is named and refused
rather than half undone.

Each undo writes an audit row ("undo", "audit_request", <the request>) in its own request, so the
next undo goes to the action before; an undo is not itself undone. The audit log stays append-only.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.money import to_decimal
from app.core.timeutil import utcnow
from app.models import (
    AppSetting,
    AuditLog,
    ElectricityBill,
    ElectricityPayment,
    ElectricityTariff,
    Expense,
    Partner,
    PartnerInvoice,
    PartnerTransaction,
    Project,
    User,
    WalletSale,
)
from app.services import audit, catalog, distribution, electricity_bill, invoice, wallet_sales
from app.services.audit import AuditContext

# The void reason of an undone record: a code, translated where it is shown.
REASON = "undone"
MARK = ("undo", "audit_request")
# Not changes to undo: signing in and out, a password, a recompute that only rewrites figures.
# A note or picture on an invoice ("annotate") is no money change: undo passes over it.
QUIET = {"login", "logout", "password_change", "recompute", "undo", "unvoid", "annotate"}
LOOK_BACK = 500


class UndoError(ValueError):
    pass


def _key(row: AuditLog) -> str:
    return row.request_id or f"#{row.id}"


def last_action(db: Session) -> dict[str, Any] | None:
    """The newest person's request not undone yet: its audit rows (oldest first), who and when,
    and whether it can be undone. None when there is nothing."""
    rows = list(db.scalars(select(AuditLog).where(AuditLog.user_id.is_not(None))
                           .order_by(AuditLog.id.desc()).limit(LOOK_BACK)))
    undone = {r.entity_id for r in rows if (r.action, r.entity_type) == MARK}
    undo_requests = {_key(r) for r in rows if r.action in ("undo", "unvoid")}
    groups: dict[str, list[AuditLog]] = {}
    for r in rows:
        groups.setdefault(_key(r), []).append(r)
    for key, entries in groups.items():  # newest first, as `rows`
        if key in undone or key in undo_requests:
            continue
        changes = [e for e in entries if e.action not in QUIET]
        if not changes:
            continue
        changes.sort(key=lambda e: e.id)
        user = db.get(User, changes[0].user_id)
        steps = [_step(db, e) for e in changes]
        blocked = [s for s in steps if not s["supported"]]
        return {"key": key, "at": changes[-1].occurred_at,
                "user": user.username if user else None,
                "steps": steps, "supported": not blocked,
                "refused": blocked[0]["what"] if blocked else None}
    return None


def undo_last(db: Session, ctx: AuditContext, key: str) -> dict[str, Any]:
    """Undo the action `key` (it must still be the last one, so two windows can't undo twice)."""
    # The undo's own rows share one request, so they are never taken for the next action.
    ctx = replace(ctx, request_id=ctx.request_id or uuid4().hex)
    last = last_action(db)
    if last is None or last["key"] != key:
        raise UndoError("that is no longer the last action")
    if not last["supported"]:
        raise UndoError(f"this action can't be undone automatically: {last['refused']}")
    rows = list(db.scalars(select(AuditLog).where(
        AuditLog.id.in_([s["id"] for s in last["steps"]])).order_by(AuditLog.id.desc())))
    for row in rows:  # newest first: the reverse order of what was done
        HANDLERS[(row.action, row.entity_type)][1](db, ctx, row)
    audit.record(db, ctx, *MARK, key, None,
                 {"steps": [f"{s['action']}:{s['entity_type']}:{s['entity_id']}"
                            for s in last["steps"]]})
    db.flush()
    return last


# ---------------------------------------------------------------- what each action was


def _money(values: dict[str, Any] | None, *keys: str) -> str | None:
    for k in keys:
        if values and values.get(k) not in (None, ""):
            try:
                return str(to_decimal(values[k]).quantize(Decimal("0.01")))
            except (ArithmeticError, ValueError):
                return None
    return None


def _step(db: Session, row: AuditLog) -> dict[str, Any]:
    values = row.new_values or row.old_values or {}
    detail: dict[str, Any] = {
        "amount_usd": _money(values, "amount_usd", "usd_amount", "usd_per_kwh"),
        "day": values.get("occurred_on") or values.get("incurred_on") or values.get("paid_on")
        or values.get("effective_from") or values.get("period_end"),
        "text": values.get("description") or values.get("notes") or values.get("number"),
    }
    if row.entity_type == "partner_transaction" and row.entity_id:
        tx = db.get(PartnerTransaction, int(row.entity_id))
        if tx is not None:
            partner = db.get(Partner, tx.partner_id)
            detail.update(amount_usd=str(tx.amount_usd.quantize(Decimal("0.01"))),
                          day=tx.occurred_on, who=partner.name if partner else None,
                          text=tx.notes)
    return {"id": row.id, "action": row.action, "entity_type": row.entity_type,
            "entity_id": row.entity_id, "what": f"{row.action} {row.entity_type}",
            "supported": (row.action, row.entity_type) in HANDLERS
            and HANDLERS[(row.action, row.entity_type)][0](db, row),
            "detail": audit.to_jsonable(detail)}


# ---------------------------------------------------------------- the ways back


def _get(db: Session, model: Any, row: AuditLog) -> Any:
    return db.get(model, int(row.entity_id)) if row.entity_id and row.entity_id.isdigit() else None


def _exists(model: Any) -> Callable[[Session, AuditLog], bool]:
    return lambda db, row: _get(db, model, row) is not None


def _unvoid(db: Session, ctx: AuditContext, obj: Any, entity: str) -> None:
    if obj is None or obj.voided_at is None:
        return
    before = {"voided_at": obj.voided_at, "void_reason": obj.void_reason}
    obj.voided_at, obj.void_reason = None, None
    db.flush()
    audit.record(db, ctx, "unvoid", entity, obj.id, before, {"reason": REASON})


def _kind_of(db: Session, tx: PartnerTransaction) -> str | None:
    return db.scalar(select(Project.kind).where(Project.id == tx.project_id)) \
        if tx.project_id else None


def _payment_back(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    tx = _get(db, PartnerTransaction, row)
    if tx is None or tx.voided_at is not None:
        return  # already taken back with another row of the same press
    distribution.undo_transaction(db, ctx, tx, REASON)
    kind = _kind_of(db, tx)
    if kind and tx.due_month is not None:
        invoice.after_payment_undone(db, kind, tx.partner_id, tx.due_month, tx.reference)


def _payment_again(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    tx = _get(db, PartnerTransaction, row)
    _unvoid(db, ctx, tx, "partner_transaction")
    kind = _kind_of(db, tx) if tx else None
    if tx is not None and kind and tx.due_month is not None:
        invoice.after_payment_undone(db, kind, tx.partner_id, tx.due_month, None)


def _expense_back(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    x = _get(db, Expense, row)
    if x is not None and x.voided_at is None:
        catalog.void_expense(db, ctx, x, REASON)
        distribution.refresh_from(db, ctx, x.incurred_on)


def _expense_again(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    x = _get(db, Expense, row)
    _unvoid(db, ctx, x, "expense")
    if x is not None:
        distribution.refresh_from(db, ctx, x.incurred_on)


def _power_paid_back(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    p = _get(db, ElectricityPayment, row)
    if p is not None and p.voided_at is None:
        distribution.undo_electricity_payment(db, ctx, p, REASON)


def _power_paid_again(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    _unvoid(db, ctx, _get(db, ElectricityPayment, row), "electricity_payment")


def _bill_back(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    b = _get(db, ElectricityBill, row)
    if b is not None and b.voided_at is None:
        electricity_bill.void(db, ctx, b, REASON)


def _bill_again_ok(db: Session, row: AuditLog) -> bool:
    b = _get(db, ElectricityBill, row)
    if b is None:
        return False
    clash = db.scalar(select(ElectricityBill.id).where(
        ElectricityBill.project_id == b.project_id, ElectricityBill.voided_at.is_(None),
        ElectricityBill.id != b.id, ElectricityBill.period_start <= b.period_end,
        ElectricityBill.period_end >= b.period_start).limit(1))
    return clash is None


def _bill_again(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    b = _get(db, ElectricityBill, row)
    _unvoid(db, ctx, b, "electricity_bill")
    if b is not None:
        electricity_bill.redistribute(db, b.period_end)


def _invoice_back(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    inv = _get(db, PartnerInvoice, row)
    if inv is not None and inv.voided_at is None:
        invoice.void(db, ctx, inv, REASON)


def _invoice_again(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    _unvoid(db, ctx, _get(db, PartnerInvoice, row), "partner_invoice")


def _tariff_back(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    t = _get(db, ElectricityTariff, row)
    if t is None:
        return
    start = t.effective_from
    audit.record(db, ctx, "delete", "electricity_tariff", t.id, audit.snapshot(t), None)
    db.delete(t)
    db.flush()
    distribution.refresh_from(db, ctx, start, 3660)


def _tariff_again_ok(db: Session, row: AuditLog) -> bool:
    old = row.old_values or {}
    if not old.get("effective_from") or old.get("usd_per_kwh") is None:
        return False
    return db.scalar(select(ElectricityTariff.id).where(
        ElectricityTariff.effective_from == date.fromisoformat(str(old["effective_from"])[:10]),
        ElectricityTariff.kind == old.get("kind", "gpu")).limit(1)) is None


def _tariff_again(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    old = row.old_values or {}
    t = catalog.create_tariff(db, ctx, effective_from=date.fromisoformat(
        str(old["effective_from"])[:10]), usd_per_kwh=old["usd_per_kwh"],
        notes=old.get("notes"), kind=old.get("kind", "gpu"))
    distribution.refresh_from(db, ctx, t.effective_from, 3660)


def _setting_ok(_db: Session, row: AuditLog) -> bool:
    return bool(row.entity_id) and "value" in (row.old_values or {}) and (
        row.old_values["value"] is not None)


def _setting_back(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    value = row.old_values["value"]
    when = utcnow()
    db.add(AppSetting(key=row.entity_id, value=value, effective_from=when, reason=REASON,
                      created_by=ctx.user_id))
    db.flush()
    audit.record(db, ctx, "set_setting", "app_setting", row.entity_id,
                 row.new_values, {"value": value, "effective_from": when})


def _sale_ok(db: Session, row: AuditLog) -> bool:
    sale = _get(db, WalletSale, row)
    last = db.scalar(select(WalletSale.id).where(WalletSale.voided_at.is_(None))
                     .order_by(WalletSale.id.desc()).limit(1))
    return sale is not None and sale.voided_at is None and sale.id == last


def _sale_back(db: Session, ctx: AuditContext, row: AuditLog) -> None:
    wallet_sales.undo(db, ctx, _get(db, WalletSale, row), REASON)


def _always(_db: Session, _row: AuditLog) -> bool:
    return True


# (action, entity) -> (can it be undone now?, undo it)
HANDLERS: dict[tuple[str, str], tuple[Callable[[Session, AuditLog], bool],
                                      Callable[[Session, AuditContext, AuditLog], None]]] = {
    ("create", "partner_transaction"): (_exists(PartnerTransaction), _payment_back),
    ("void", "partner_transaction"): (_exists(PartnerTransaction), _payment_again),
    ("create", "expense"): (_exists(Expense), _expense_back),
    ("void", "expense"): (_exists(Expense), _expense_again),
    ("create", "electricity_payment"): (_exists(ElectricityPayment), _power_paid_back),
    ("void", "electricity_payment"): (_exists(ElectricityPayment), _power_paid_again),
    ("create", "electricity_bill"): (_exists(ElectricityBill), _bill_back),
    ("void", "electricity_bill"): (_bill_again_ok, _bill_again),
    ("create", "partner_invoice"): (_exists(PartnerInvoice), _invoice_back),
    ("void", "partner_invoice"): (_exists(PartnerInvoice), _invoice_again),
    ("create", "electricity_tariff"): (_always, _tariff_back),
    ("delete", "electricity_tariff"): (_tariff_again_ok, _tariff_again),
    ("set_setting", "app_setting"): (_setting_ok, _setting_back),
    ("create", "wallet_sale"): (_sale_ok, _sale_back),
}

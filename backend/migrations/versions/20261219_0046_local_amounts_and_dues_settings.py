"""Round 7 (2026-12-19): local prices kept as entered, install-neutral dues, stored codes.

- `electricity_tariffs.amount` + `currency` (USD | LOCAL): a tariff is kept as it was entered and
  a local one is turned into USD day by day at that day's rate. Every existing tariff was entered
  in USD (`amount` = `usd_per_kwh`, `currency` = USD).
- `expenses.amount` + `currency`: the same for expenses (`amount_usd` stays their USD figure at
  the rate of their day). Every existing expense is USD.
- The removed automatic mining mode leaves no hidden state: every machine is `manual` and wanted
  mining (no page can see or change either any more).
- The monthly platform and withdrawal fee and the first due month were this owner's own values in
  the code ($1.25 a month from 2026-11). A panel that already has partners keeps exactly that as
  stored settings (the fee rules of each side unless already set, and `dues_first_month`); a new
  install has no fee and its dues start with its books.
- Fixed-language text stored in records becomes a code translated where it is shown: the fee's
  note (none: its kind says it), the void reason of an undone record (`undone`) and of a fee
  replaced by a change of the rules (`fee_changed`).

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-19
"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0046'
down_revision: Union[str, Sequence[str], None] = '0045'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EPOCH = "2000-01-01T00:00:00+00:00"
FEE_NOTE = "رسوم المنصة والسحب"
UNDO_REASON = "تراجع عن آخر عملية"
FEE_CHANGED = "الرسوم تغيّرت"
VOIDABLE = ("partner_transactions", "wallet_sales", "electricity_payments", "electricity_bills",
            "partner_invoices", "salad_entries", "expenses")
OWNER_FEES = {"versions": [{"from": "2026-11", "default": {"mode": "fixed", "value": "1.25"},
                            "partners": {}}]}
FIRST_MONTH_KEY = "dues_first_month"
FEES_KEYS = ("partner_fees_gpu", "partner_fees_asic")
NUMERIC = {"electricity_tariffs": sa.Numeric(38, 18), "expenses": sa.Numeric(20, 8)}
USD_COLUMN = {"electricity_tariffs": "usd_per_kwh", "expenses": "amount_usd"}
AMOUNT_CHECK = {"electricity_tariffs": ("amount_nonneg", "amount >= 0"),
                "expenses": ("amount_entered_pos", "amount > 0")}


def upgrade() -> None:
    conn = op.get_bind()
    for table, usd in USD_COLUMN.items():
        op.add_column(table, sa.Column("amount", NUMERIC[table], nullable=True))
        op.add_column(table, sa.Column("currency", sa.String(length=8), nullable=False,
                                       server_default="USD"))
        # Names from the constants above, never from input.
        op.execute(sa.text(f"UPDATE {table} SET amount = {usd}"))  # noqa: S608
        op.alter_column(table, "amount", existing_type=NUMERIC[table], nullable=False)
        name, check = AMOUNT_CHECK[table]
        op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, check)
        op.create_check_constraint(op.f(f"ck_{table}_currency_known"), table,
                                   "currency IN ('USD', 'LOCAL')")

    op.execute(sa.text("UPDATE devices SET mining_mode = 'manual', mining_wanted = true"
                       " WHERE mining_mode <> 'manual' OR NOT mining_wanted"))
    # A machine made with a code that never connected is hidden until it does (enrolment.py).
    op.execute(sa.text(
        "UPDATE devices SET status = 'archived', archived_at = now()"
        " WHERE enroll_code_hash IS NOT NULL AND enrolled_at IS NULL AND archived_at IS NULL"
        " AND agent_token_hash IS NULL"
        " AND NOT EXISTS (SELECT 1 FROM telemetry_readings t WHERE t.device_id = devices.id)"))

    if conn.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM partners)")):
        rows = [{"key": FIRST_MONTH_KEY, "value": json.dumps("2026-11")}]
        for key in FEES_KEYS:
            if not conn.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM app_settings"
                                       " WHERE key = :k)"), {"k": key}):
                rows.append({"key": key, "value": json.dumps(OWNER_FEES)})
        conn.execute(
            sa.text("INSERT INTO app_settings (key, value, effective_from, reason) VALUES "
                    "(:key, CAST(:value AS jsonb), CAST(:eff AS timestamptz),"
                    " 'kept from before 0046')"),
            [r | {"eff": EPOCH} for r in rows])

    conn.execute(sa.text("UPDATE partner_transactions SET notes = NULL"
                         " WHERE kind = 'fee' AND notes = :n"), {"n": FEE_NOTE})
    for table in VOIDABLE:
        conn.execute(sa.text(f"UPDATE {table} SET void_reason = 'undone'"  # noqa: S608
                             " WHERE void_reason = :r"), {"r": UNDO_REASON})
    conn.execute(sa.text("UPDATE partner_transactions SET void_reason = 'fee_changed'"
                         " WHERE void_reason = :r"), {"r": FEE_CHANGED})
    conn.execute(sa.text("UPDATE app_settings SET reason = 'undone' WHERE reason = :r"),
                 {"r": UNDO_REASON})


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("UPDATE app_settings SET reason = :r WHERE reason = 'undone'"),
                 {"r": UNDO_REASON})
    conn.execute(sa.text("UPDATE partner_transactions SET void_reason = :r"
                         " WHERE void_reason = 'fee_changed'"), {"r": FEE_CHANGED})
    for table in VOIDABLE:
        conn.execute(sa.text(f"UPDATE {table} SET void_reason = :r"  # noqa: S608
                             " WHERE void_reason = 'undone'"), {"r": UNDO_REASON})
    conn.execute(sa.text("UPDATE partner_transactions SET notes = :n"
                         " WHERE kind = 'fee' AND notes IS NULL"), {"n": FEE_NOTE})
    conn.execute(sa.text("DELETE FROM app_settings WHERE reason = 'kept from before 0046'"))
    for table in USD_COLUMN:
        # A local price goes back to its USD figure at the rate of its first day.
        op.drop_constraint(op.f(f"ck_{table}_currency_known"), table, type_="check")
        op.drop_constraint(op.f(f"ck_{table}_{AMOUNT_CHECK[table][0]}"), table, type_="check")
        op.drop_column(table, "currency")
        op.drop_column(table, "amount")

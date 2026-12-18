"""Coins follow their price until paid or sold (the owner, 2026-12-15; services/coin_value.py).

A payment that settles coins keeps the prices it was paid at (`month_prices`). What was settled or
sold before this rule stays as it was: existing month closes and pay-everything presses are marked
{"before": true} (their coins stay at book), and existing sales `old_rule` (what they brought above
their book stays on the month they were entered).

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-15
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("partner_transactions",
                  sa.Column("month_prices", postgresql.JSONB(astext_type=sa.Text()),
                            nullable=True))
    op.add_column("wallet_sales",
                  sa.Column("old_rule", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.execute("UPDATE wallet_sales SET old_rule = true")
    op.execute("""
        UPDATE partner_transactions SET month_prices = '{"before": true}'::jsonb
        WHERE voided_at IS NULL
          AND (month_due_usd IS NOT NULL
               OR (due_month IS NULL AND reference LIKE 'settle:%'))
    """)


def downgrade() -> None:
    op.drop_column("wallet_sales", "old_rule")
    op.drop_column("partner_transactions", "month_prices")

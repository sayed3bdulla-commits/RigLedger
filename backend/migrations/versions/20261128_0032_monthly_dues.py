"""Monthly dues (the owner's rules of 2026-11-28): each month is paid on its own.

A month's «تم الدفع» is recorded as partner transactions tied to that month: `due_month` (the
month's 1st) and `month_due_usd` (the month's whole due when it was paid, the same on every row
of the press), so a figure that moves after the month was paid shows as a late adjustment on a
later month rather than reopening it. Both are null on every other payment.

Revision ID: 0032
Revises: 0031
Create Date: 2026-11-28
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0032"
down_revision: Union[str, Sequence[str], None] = "0031"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("partner_transactions", sa.Column("due_month", sa.Date(), nullable=True))
    op.add_column(
        "partner_transactions",
        sa.Column("month_due_usd", sa.Numeric(precision=20, scale=8), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_partner_transactions_due_month_has_due"),
        "partner_transactions",
        "(due_month IS NULL) = (month_due_usd IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_partner_transactions_due_month_has_due"), "partner_transactions", type_="check"
    )
    op.drop_column("partner_transactions", "month_due_usd")
    op.drop_column("partner_transactions", "due_month")

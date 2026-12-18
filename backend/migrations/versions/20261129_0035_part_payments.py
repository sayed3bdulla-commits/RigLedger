"""Part payments of a month (the owner's request of 2026-11-29): a payment can name a month without
closing it (part of the due, or a withdrawal before the due date), so `month_due_usd` is set only on
the payment that closes the month, and only together with `due_month`.

Revision ID: 0035
Revises: 0034
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op

revision: str = '0035'
down_revision: Union[str, Sequence[str], None] = '0034'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint(
        op.f("ck_partner_transactions_due_month_has_due"), "partner_transactions", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_partner_transactions_month_due_has_month"),
        "partner_transactions",
        "month_due_usd IS NULL OR due_month IS NOT NULL",
    )


def downgrade() -> None:
    # A part payment can't be kept under the old rule: it no longer names its month.
    op.execute("UPDATE partner_transactions SET due_month = NULL "
               "WHERE due_month IS NOT NULL AND month_due_usd IS NULL")
    op.drop_constraint(
        op.f("ck_partner_transactions_month_due_has_month"), "partner_transactions", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_partner_transactions_due_month_has_due"),
        "partner_transactions",
        "(due_month IS NULL) = (month_due_usd IS NULL)",
    )

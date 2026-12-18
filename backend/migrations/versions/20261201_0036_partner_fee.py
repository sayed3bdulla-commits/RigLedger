"""The fixed platform and withdrawal fee per partner and month (the owner, 2026-12-01): a new kind
of partner transaction, "fee".

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import op

revision: str = '0036'
down_revision: Union[str, Sequence[str], None] = '0035'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD = "kind IN ('withdrawal', 'distribution_paid', 'settlement', 'adjustment')"
NEW = "kind IN ('withdrawal', 'distribution_paid', 'settlement', 'adjustment', 'fee')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_partner_transactions_withdrawal_kind"), "partner_transactions",
                       type_="check")
    op.create_check_constraint(op.f("ck_partner_transactions_withdrawal_kind"),
                               "partner_transactions", NEW)


def downgrade() -> None:
    op.execute("DELETE FROM partner_transactions WHERE kind = 'fee'")
    op.drop_constraint(op.f("ck_partner_transactions_withdrawal_kind"), "partner_transactions",
                       type_="check")
    op.create_check_constraint(op.f("ck_partner_transactions_withdrawal_kind"),
                               "partner_transactions", OLD)

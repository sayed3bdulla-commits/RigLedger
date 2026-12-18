"""mining the pool hasn't confirmed yet counts in profit, in a column of its own

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-01 17:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0015'
down_revision: Union[str, Sequence[str], None] = '0014'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('daily_device_pnl', sa.Column('mining_revenue_unconfirmed', sa.Numeric(precision=20, scale=8), server_default='0', nullable=False))


def downgrade() -> None:
    op.drop_column('daily_device_pnl', 'mining_revenue_unconfirmed')

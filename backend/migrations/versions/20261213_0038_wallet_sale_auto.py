"""Coins that left the Clore wallet are counted as sold when they leave (the owner, 2026-12-13:
«العملات هذي انباعت من زمان ليش للحين موجودة»), at the market price of that moment, until the owner
enters what they really brought. `auto` marks those entries; `coin` and `units` say what a sale of
coins held outside the wallet (Pearl, BCH) was.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-13
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0038'
down_revision: Union[str, Sequence[str], None] = '0037'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('wallet_sales', sa.Column('auto', sa.Boolean(), server_default=sa.false(),
                                            nullable=False))
    op.add_column('wallet_sales', sa.Column('left_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('wallet_sales', sa.Column('coin', sa.String(length=16), nullable=True))
    op.add_column('wallet_sales', sa.Column('units', sa.Numeric(precision=38, scale=18),
                                            nullable=True))


def downgrade() -> None:
    op.drop_column('wallet_sales', 'units')
    op.drop_column('wallet_sales', 'coin')
    op.drop_column('wallet_sales', 'left_at')
    op.drop_column('wallet_sales', 'auto')

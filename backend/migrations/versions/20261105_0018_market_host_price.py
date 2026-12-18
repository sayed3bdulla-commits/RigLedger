"""what a host gets on the platforms that say: Vast's own price, Nosana's pay

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-05 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0018'
down_revision: Union[str, Sequence[str], None] = '0017'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('market_samples', sa.Column('host_median', sa.Numeric(precision=14, scale=6), nullable=True))


def downgrade() -> None:
    op.drop_column('market_samples', 'host_median')

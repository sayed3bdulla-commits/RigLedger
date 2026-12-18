"""what the GPU rental marketplaces ask for each card, read hourly, and the owner's card prices

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-05 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = '0017'
down_revision: Union[str, Sequence[str], None] = '0016'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PRICE = sa.Numeric(precision=14, scale=6)


def upgrade() -> None:
    op.create_table(
        'market_samples',
        sa.Column('platform', sa.String(length=16), nullable=False),
        sa.Column('card', sa.String(length=32), nullable=False),
        sa.Column('captured_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('offers', sa.Integer(), nullable=False),
        sa.Column('gpus', sa.Integer(), nullable=False),
        sa.Column('rented_gpus', sa.Integer(), nullable=True),
        sa.Column('price_min', PRICE, nullable=True),
        sa.Column('price_p25', PRICE, nullable=True),
        sa.Column('price_median', PRICE, nullable=True),
        sa.Column('price_p75', PRICE, nullable=True),
        sa.Column('price_max', PRICE, nullable=True),
        sa.Column('price_avg', PRICE, nullable=True),
        sa.Column('rented_median', PRICE, nullable=True),
        sa.Column('capped', sa.Boolean(), nullable=False),
        sa.Column('extra', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.CheckConstraint('offers >= 0 AND gpus >= 0', name=op.f('ck_market_samples_counts_nonneg')),
        sa.CheckConstraint('rented_gpus IS NULL OR rented_gpus <= gpus', name=op.f('ck_market_samples_rented_within')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_market_samples')),
        sa.UniqueConstraint('platform', 'card', 'captured_at', name=op.f('uq_market_samples_platform_card_captured_at')),
    )
    op.create_index('ix_market_samples_card_time', 'market_samples', ['card', 'captured_at'])
    op.create_table(
        'market_card_prices',
        sa.Column('card', sa.String(length=32), nullable=False),
        sa.Column('usd', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.CheckConstraint('usd > 0', name=op.f('ck_market_card_prices_usd_positive')),
        sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_market_card_prices_updated_by_users'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('card', name=op.f('pk_market_card_prices')),
    )


def downgrade() -> None:
    op.drop_table('market_card_prices')
    op.drop_index('ix_market_samples_card_time', table_name='market_samples')
    op.drop_table('market_samples')

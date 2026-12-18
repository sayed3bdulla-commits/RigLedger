"""the electricity bill paid for a project, kept and undoable like a partner's payment

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-01 19:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0016'
down_revision: Union[str, Sequence[str], None] = '0015'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'electricity_payments',
        sa.Column('project_id', sa.BigInteger(), nullable=False),
        sa.Column('amount_usd', sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column('paid_on', sa.Date(), nullable=False),
        sa.Column('reference', sa.String(length=128), nullable=True),
        sa.Column('voided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('void_reason', sa.Text(), nullable=True),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('amount_usd > 0', name=op.f('ck_electricity_payments_amount_positive')),
        sa.CheckConstraint('(voided_at IS NULL) = (void_reason IS NULL)', name=op.f('ck_electricity_payments_void_has_reason')),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_electricity_payments_created_by_users'), ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_electricity_payments_project_id_projects'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_electricity_payments')),
    )


def downgrade() -> None:
    op.drop_table('electricity_payments')

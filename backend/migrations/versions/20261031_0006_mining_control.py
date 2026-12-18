"""mining control: each device's stop/start choice, and the password that guards it

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-31 16:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('devices', sa.Column('mining_wanted', sa.Boolean(), server_default=sa.text('true'), nullable=False))
    op.add_column('users', sa.Column('control_password_hash', sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'control_password_hash')
    op.drop_column('devices', 'mining_wanted')

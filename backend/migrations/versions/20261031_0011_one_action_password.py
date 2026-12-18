"""one action password, the owner's: nobody else has one

Revision ID: 0011
Revises: 0010
Create Date: 2026-10-31 23:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0011'
down_revision: Union[str, Sequence[str], None] = '0010'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('users', sa.Column('is_owner', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    # The account the install began with. `python -m app.cli set-owner` moves it if that's wrong.
    op.execute("UPDATE users SET is_owner = true WHERE id = (SELECT min(id) FROM users WHERE role = 'admin')")
    op.execute("UPDATE users SET control_password_hash = NULL WHERE NOT is_owner")
    op.create_index('uq_users_one_owner', 'users', ['is_owner'], unique=True, postgresql_where=sa.text('is_owner'))


def downgrade() -> None:
    op.drop_index('uq_users_one_owner', table_name='users', postgresql_where=sa.text('is_owner'))
    op.drop_column('users', 'is_owner')

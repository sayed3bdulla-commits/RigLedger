"""partner accounts, and sessions that stay signed in

Revision ID: 0009
Revises: 0008
Create Date: 2026-10-31 20:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _roles(*names: str) -> str:
    return "role IN (" + ", ".join(f"'{n}'" for n in names) + ")"


def upgrade() -> None:
    op.drop_constraint(op.f('ck_users_role'), 'users', type_='check')
    op.create_check_constraint(op.f('ck_users_role'), 'users', _roles('admin', 'partner_manager', 'editor', 'viewer', 'partner'))
    op.add_column('user_sessions', sa.Column('remember', sa.Boolean(), server_default=sa.text('false'), nullable=False))


def downgrade() -> None:
    op.drop_column('user_sessions', 'remember')
    # "viewer" sees more than a partner may, so these accounts are switched off rather than widened.
    op.execute("UPDATE users SET role = 'viewer', is_active = false WHERE role = 'partner'")
    op.drop_constraint(op.f('ck_users_role'), 'users', type_='check')
    op.create_check_constraint(op.f('ck_users_role'), 'users', _roles('admin', 'partner_manager', 'editor', 'viewer'))

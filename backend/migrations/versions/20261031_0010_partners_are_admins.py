"""partner accounts are ordinary admins: the limited role is gone

Revision ID: 0010
Revises: 0009
Create Date: 2026-10-31 22:00:00

"""
from typing import Sequence, Union

from alembic import op


revision: str = '0010'
down_revision: Union[str, Sequence[str], None] = '0009'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _roles(*names: str) -> str:
    return "role IN (" + ", ".join(f"'{n}'" for n in names) + ")"


def upgrade() -> None:
    op.execute("UPDATE users SET role = 'admin' WHERE role = 'partner'")
    op.drop_constraint(op.f('ck_users_role'), 'users', type_='check')
    op.create_check_constraint(op.f('ck_users_role'), 'users', _roles('admin', 'partner_manager', 'editor', 'viewer'))


def downgrade() -> None:
    op.drop_constraint(op.f('ck_users_role'), 'users', type_='check')
    op.create_check_constraint(op.f('ck_users_role'), 'users', _roles('admin', 'partner_manager', 'editor', 'viewer', 'partner'))

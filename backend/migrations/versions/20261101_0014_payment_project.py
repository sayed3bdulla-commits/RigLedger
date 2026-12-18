"""a payment to a partner says which project it came from

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-01 15:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0014'
down_revision: Union[str, Sequence[str], None] = '0013'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('partner_transactions', sa.Column('project_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key(op.f('fk_partner_transactions_project_id_projects'), 'partner_transactions', 'projects', ['project_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    op.drop_constraint(op.f('fk_partner_transactions_project_id_projects'), 'partner_transactions', type_='foreignkey')
    op.drop_column('partner_transactions', 'project_id')

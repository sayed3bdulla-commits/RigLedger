"""projects: several partnerships, each with its own money and devices

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-31 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0005'
down_revision: Union[str, Sequence[str], None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'projects',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('archived_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )
    op.add_column('assets', sa.Column('project_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f('fk_assets_project_id_projects'), 'assets', 'projects', ['project_id'], ['id'],
        ondelete='SET NULL',
    )
    # What was already entered becomes the first project, under a name the owner can change.
    op.execute(
        "INSERT INTO projects (name) SELECT 'المشروع الأول' "
        "WHERE EXISTS (SELECT 1 FROM assets WHERE notes = 'managed:project')"
    )
    op.execute(
        "UPDATE assets SET project_id = (SELECT min(id) FROM projects) "
        "WHERE notes = 'managed:project'"
    )


def downgrade() -> None:
    op.drop_constraint(op.f('fk_assets_project_id_projects'), 'assets', type_='foreignkey')
    op.drop_column('assets', 'project_id')
    op.drop_table('projects')

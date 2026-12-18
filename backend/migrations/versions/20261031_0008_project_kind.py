"""project kind: graphics cards and ASIC machines are kept apart

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-31 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0008'
down_revision: Union[str, Sequence[str], None] = '0007'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('projects', sa.Column('kind', sa.String(length=8), server_default='gpu', nullable=False))
    op.execute(
        "UPDATE projects SET kind = 'asic' WHERE id IN ("
        " SELECT a.project_id FROM assets a JOIN devices d ON d.id = a.device_id"
        " WHERE d.device_type = 'asic' AND a.project_id IS NOT NULL)"
    )


def downgrade() -> None:
    op.drop_column('projects', 'kind')

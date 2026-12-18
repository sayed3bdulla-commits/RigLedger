"""Allow a linked Clore rig to mine automatically while it is available.

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0019"
down_revision: Union[str, Sequence[str], None] = "0018"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column("mining_mode", sa.String(length=16), server_default="manual", nullable=False),
    )
    op.create_check_constraint(
        "ck_devices_mining_mode_valid", "devices", "mining_mode IN ('manual', 'automatic')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_devices_mining_mode_valid", "devices", type_="check")
    op.drop_column("devices", "mining_mode")

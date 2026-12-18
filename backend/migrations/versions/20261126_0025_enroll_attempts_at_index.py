"""An index on enroll_attempts(at): each enrol prunes the attempts older than a day by it.

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-26
"""

from typing import Sequence, Union

from alembic import op


revision: str = "0025"
down_revision: Union[str, Sequence[str], None] = "0024"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_enroll_attempts_at", "enroll_attempts", ["at"])


def downgrade() -> None:
    op.drop_index("ix_enroll_attempts_at", table_name="enroll_attempts")

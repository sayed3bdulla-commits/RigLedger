"""Freeze the card assets the panel made before cards routed themselves to projects.

Before this release a card asset with no project simply left its part of the machine's result
with the machine's owners. This release routes new cards to a project by their model; applied to
cards that have been sitting unassigned for a while, that would move partner money on upgrade.
Such cards are marked "managed:project:legacy": they are never routed by themselves, their part
stays with the machine's owners as before, and once the owner gives one a project it is an
ordinary managed card again.

Revision ID: 0026
Revises: 0025
Create Date: 2026-11-26
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0026"
down_revision: Union[str, Sequence[str], None] = "0025"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MANAGED = "managed:project"
MANAGED_LEGACY = "managed:project:legacy"


def upgrade() -> None:
    op.get_bind().execute(sa.text(
        "UPDATE assets SET notes = :legacy"
        " WHERE kind = 'gpu_card' AND notes = :managed"
        " AND project_id IS NULL AND archived_at IS NULL"
    ), {"legacy": MANAGED_LEGACY, "managed": MANAGED})


def downgrade() -> None:
    op.get_bind().execute(sa.text(
        "UPDATE assets SET notes = :managed WHERE notes = :legacy"
    ), {"legacy": MANAGED_LEGACY, "managed": MANAGED})

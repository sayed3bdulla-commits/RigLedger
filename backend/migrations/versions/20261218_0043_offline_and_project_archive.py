"""Round 4 (2026-12-18): the "mark a machine offline after" setting, and archiving or deleting a
project (a card sold, thrown away or broken) without losing its money.

- `machine_offline_minutes` (5, 10, 15, 30 or 60): seeded at 10, the rule Salad machines followed.
- `projects.deleted_at`: deleted for good by the owner; kept, marked, while money is owed on it.
- `projects.keeps_books`: an archived or deleted project whose money stays on the partners page
  and the dues (true for every project archived or deleted from this version on). A project
  archived before it (only once settled) stays out of them, as it was.
- `projects.archive_effects`: what archiving did (cards taken out of the books, machines archived,
  the day), so a restore undoes exactly that.

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-18
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = '0043'
down_revision: Union[str, Sequence[str], None] = '0042'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

KEY = "machine_offline_minutes"


def upgrade() -> None:
    op.execute(sa.text(
        "INSERT INTO app_settings (key, value, effective_from, reason) VALUES "
        "(:key, '10'::jsonb, TIMESTAMPTZ '2000-01-01 00:00:00+00', 'initial default')"
    ).bindparams(key=KEY))
    op.add_column('projects', sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('projects', sa.Column('keeps_books', sa.Boolean(),
                                        server_default=sa.text('false'), nullable=False))
    op.add_column('projects', sa.Column('archive_effects',
                                        postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.create_check_constraint(op.f('ck_projects_deleted_is_archived'), 'projects',
                               'deleted_at IS NULL OR archived_at IS NOT NULL')


def downgrade() -> None:
    op.drop_constraint(op.f('ck_projects_deleted_is_archived'), 'projects', type_='check')
    op.drop_column('projects', 'archive_effects')
    op.drop_column('projects', 'keeps_books')
    op.drop_column('projects', 'deleted_at')
    op.execute(sa.text("DELETE FROM app_settings WHERE key = :key").bindparams(key=KEY))

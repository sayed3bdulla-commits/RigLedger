"""switch off pool accounts whose address can't be an address

Revision ID: 0012
Revises: 0011
Create Date: 2026-10-31 23:30:00

"""
from typing import Sequence, Union

from alembic import op


revision: str = '0012'
down_revision: Union[str, Sequence[str], None] = '0011'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BAD = """
    SELECT a.id FROM integration_accounts a JOIN platforms p ON p.id = a.platform_id
    WHERE p.code = 'kryptex' AND a.config->>'address' !~ '^[A-Za-z0-9:._-]+$'
"""


def upgrade() -> None:
    # An example from the instructions was once typed in as it stood; the pool answers any text with
    # zeros, so it looks like a real, empty account. Its history stays; its links and polling don't.
    op.execute(f"DELETE FROM device_platform_links WHERE integration_account_id IN ({BAD})")  # noqa: S608
    op.execute(f"UPDATE integration_accounts SET is_enabled = false WHERE id IN ({BAD})")  # noqa: S608


def downgrade() -> None:
    pass

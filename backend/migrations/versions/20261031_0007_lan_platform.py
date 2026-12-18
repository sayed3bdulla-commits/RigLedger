"""lan platform: machines read directly on the local network

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-31 17:00:00

"""
from typing import Sequence, Union

from alembic import op


revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO platforms (code, name, kind, is_builtin) "
        "VALUES ('lan', 'Local network', 'mining', true)"
    )


def downgrade() -> None:
    op.execute("DELETE FROM platforms WHERE code = 'lan'")

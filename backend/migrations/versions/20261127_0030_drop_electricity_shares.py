"""Electricity back to the equal split on every day (the owner, 2026-11-27).

Migration 0027 made a project's electricity follow its partners' set percents, else ownership,
from the day it ran. With each partner's own price per kWh (0028, 0029) the owner took that back:
electricity comes off every partner of an asset equally again, on every day. This drops the
percents table and the rule's first day. The sync's recompute of the last days rewrites the days
that had the other split.

Revision ID: 0030
Revises: 0029
Create Date: 2026-11-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0030"
down_revision: Union[str, Sequence[str], None] = "0029"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ELECTRICITY_RULE_KEY = "electricity_split_from"


def upgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM app_settings WHERE key = :key"),
                          {"key": ELECTRICITY_RULE_KEY})
    op.drop_table("electricity_shares")


def downgrade() -> None:
    # The table comes back empty and the rule stays off: the equal split, as after the upgrade.
    op.create_table(
        "electricity_shares",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("partner_id", sa.BigInteger(), nullable=False),
        sa.Column("percent", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "percent >= 0 AND percent <= 100", name=op.f("ck_electricity_shares_percent_range")
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"],
            name=op.f("fk_electricity_shares_project_id_projects"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["partner_id"], ["partners.id"],
            name=op.f("fk_electricity_shares_partner_id_partners"), ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"],
            name=op.f("fk_electricity_shares_created_by_users"), ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_electricity_shares")),
        sa.UniqueConstraint(
            "project_id", "partner_id", "effective_from",
            name=op.f("uq_electricity_shares_project_id_partner_id_effective_from"),
        ),
    )

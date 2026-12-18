"""Each project's electricity split between its partners, from the day this release is installed.

Until now a project's electricity came off every partner equally, whatever each had put in. From
the business day this migration runs, the owner sets each partner's percent of a project's
electricity (versioned, `electricity_shares`); a project with none set pays it by ownership. The
day is stored as the setting ELECTRICITY_RULE_KEY so that recomputing an older day keeps the
equal split it had: nothing before it changes.

Revision ID: 0027
Revises: 0026
Create Date: 2026-11-26
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0027"
down_revision: Union[str, Sequence[str], None] = "0026"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ELECTRICITY_RULE_KEY = "electricity_split_from"


def upgrade() -> None:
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
    # Today's business day, by the panel's own day rule (timezone and the hour a day starts).
    op.get_bind().execute(sa.text("""
        INSERT INTO app_settings (key, value, effective_from, reason)
        SELECT :key, to_jsonb(to_char(
                   ((now() AT TIME ZONE tz) - make_interval(hours => hour))::date, 'YYYY-MM-DD')),
               TIMESTAMPTZ '2000-01-01 00:00:00+00',
               'Electricity split per partner starts on this business day'
        FROM (SELECT
            COALESCE((SELECT value #>> '{}' FROM app_settings
                      WHERE key = 'timezone' AND effective_from <= now()
                      ORDER BY effective_from DESC LIMIT 1), 'UTC') AS tz,
            COALESCE((SELECT (value #>> '{}')::int FROM app_settings
                      WHERE key = 'accounting_day_start_hour' AND effective_from <= now()
                      ORDER BY effective_from DESC LIMIT 1), 0) AS hour) AS rule
    """), {"key": ELECTRICITY_RULE_KEY})


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM app_settings WHERE key = :key"),
                          {"key": ELECTRICITY_RULE_KEY})
    op.drop_table("electricity_shares")

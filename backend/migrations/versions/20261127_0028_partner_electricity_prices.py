"""Each partner's own electricity price per kWh, from the day it is set (the owner's rule of
2026-11-27).

A partner with a price pays their part of the kWh at it, in every project they are in; the gap to
the real tariff is charged to nobody. Rows are versioned by `effective_from`, one per partner and
day; a row with no amount means "back to the panel's tariff" from that day. Their part at the real
tariff is kept on each realized allocation the price replaced (`electricity_tariff_usd`), so the
partner card can show the difference without recomputing the past.

Revision ID: 0028
Revises: 0027
Create Date: 2026-11-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0028"
down_revision: Union[str, Sequence[str], None] = "0027"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "partner_electricity_prices",
        sa.Column("partner_id", sa.BigInteger(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=8), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "amount IS NULL OR amount >= 0",
            name=op.f("ck_partner_electricity_prices_amount_nonneg"),
        ),
        sa.CheckConstraint(
            "currency IN ('USD', 'BHD')",
            name=op.f("ck_partner_electricity_prices_currency_known"),
        ),
        sa.ForeignKeyConstraint(
            ["partner_id"], ["partners.id"],
            name=op.f("fk_partner_electricity_prices_partner_id_partners"), ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"],
            name=op.f("fk_partner_electricity_prices_created_by_users"), ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_partner_electricity_prices")),
        sa.UniqueConstraint(
            "partner_id", "effective_from",
            name=op.f("uq_partner_electricity_prices_partner_id_effective_from"),
        ),
    )
    op.add_column(
        "partner_allocations",
        sa.Column("electricity_tariff_usd", sa.Numeric(precision=20, scale=8), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("partner_allocations", "electricity_tariff_usd")
    op.drop_table("partner_electricity_prices")

"""The real electricity bill per project (the owner's rules of 2026-11-27).

The owner enters a project's real bill for a period, in USD or BHD (turned into USD at the stored
rate at the end of the period's last day). The gap to the panel's figure for the period is split
across the partners ticked on the bill by their share of the project (renormalised among them):
charged when the bill is higher, credited when it is lower, on the period's last day. Each
partner's part lands on their realized allocation of the project's pool asset that day, in
`electricity_bill_usd` (already inside `electricity_usd` and `net_usd`).

Revision ID: 0031
Revises: 0030
Create Date: 2026-11-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0031"
down_revision: Union[str, Sequence[str], None] = "0030"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "electricity_bills",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount_usd", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("void_reason", sa.Text(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_electricity_bills_amount_positive")),
        sa.CheckConstraint(
            "amount_usd > 0", name=op.f("ck_electricity_bills_amount_usd_positive")
        ),
        sa.CheckConstraint(
            "currency IN ('USD', 'BHD')", name=op.f("ck_electricity_bills_currency_known")
        ),
        sa.CheckConstraint(
            "period_end >= period_start", name=op.f("ck_electricity_bills_period_order")
        ),
        sa.CheckConstraint(
            "(voided_at IS NULL) = (void_reason IS NULL)",
            name=op.f("ck_electricity_bills_void_has_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"],
            name=op.f("fk_electricity_bills_project_id_projects"), ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"],
            name=op.f("fk_electricity_bills_created_by_users"), ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_electricity_bills")),
    )
    op.create_index(
        "ix_electricity_bills_project_period", "electricity_bills", ["project_id", "period_end"]
    )
    op.create_table(
        "electricity_bill_partners",
        sa.Column("bill_id", sa.BigInteger(), nullable=False),
        sa.Column("partner_id", sa.BigInteger(), nullable=False),
        sa.Column("percent", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.CheckConstraint(
            "percent >= 0 AND percent <= 100",
            name=op.f("ck_electricity_bill_partners_percent_range"),
        ),
        sa.ForeignKeyConstraint(
            ["bill_id"], ["electricity_bills.id"],
            name=op.f("fk_electricity_bill_partners_bill_id_electricity_bills"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["partner_id"], ["partners.id"],
            name=op.f("fk_electricity_bill_partners_partner_id_partners"), ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_electricity_bill_partners")),
        sa.UniqueConstraint(
            "bill_id", "partner_id",
            name=op.f("uq_electricity_bill_partners_bill_id_partner_id"),
        ),
    )
    op.add_column(
        "partner_allocations",
        sa.Column(
            "electricity_bill_usd", sa.Numeric(precision=20, scale=8), server_default="0",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("partner_allocations", "electricity_bill_usd")
    op.drop_table("electricity_bill_partners")
    op.drop_index("ix_electricity_bills_project_period", table_name="electricity_bills")
    op.drop_table("electricity_bills")

"""What the owner got for money taken out of Clore, and whose it was.

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-22
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0023"
down_revision: Union[str, Sequence[str], None] = "0022"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "wallet_sales",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("sold_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(20, 8), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("usd_amount", sa.Numeric(20, 8), nullable=False),
        sa.Column("market_usd", sa.Numeric(20, 8), nullable=False),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("void_reason", sa.Text(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("amount > 0 AND usd_amount > 0", name="ck_wallet_sales_amount_positive"),
        sa.CheckConstraint(
            "(voided_at IS NULL) = (void_reason IS NULL)", name="ck_wallet_sales_void_has_reason"
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_wallet_sales_created_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_wallet_sales"),
    )
    op.create_table(
        "wallet_sale_parts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("sale_id", sa.BigInteger(), nullable=False),
        sa.Column("partner_id", sa.BigInteger(), nullable=True),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column("currency", sa.String(length=16), nullable=False),
        sa.Column("units", sa.Numeric(38, 18), nullable=False),
        sa.Column("book_usd", sa.Numeric(20, 8), nullable=False),
        sa.Column("proceeds_usd", sa.Numeric(20, 8), nullable=False),
        sa.ForeignKeyConstraint(
            ["sale_id"], ["wallet_sales.id"], name="fk_wallet_sale_parts_sale_id_wallet_sales",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["partner_id"], ["partners.id"], name="fk_wallet_sale_parts_partner_id_partners",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name="fk_wallet_sale_parts_project_id_projects",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_wallet_sale_parts"),
    )
    op.create_index("ix_wallet_sale_parts_sale_id", "wallet_sale_parts", ["sale_id"])


def downgrade() -> None:
    op.drop_table("wallet_sale_parts")
    op.drop_table("wallet_sales")

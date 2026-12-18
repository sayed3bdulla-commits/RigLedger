"""A partner's own electricity price per project, or for all their projects (the owner's request
of 2026-11-27, replacing one price per partner).

`project_id` NULL means "all their projects". For a partner, a project and a day, the price in
force is their latest row on or before that day among the project's rows and the "all" rows,
ordered by (effective_from, id): the last one set wins. A project row with `use_tariff` puts that
project on the panel's tariff; one with no amount and no `use_tariff` follows the "all" price.
One row per partner, scope and day; NULLs
are not distinct in that key, so "all" rows are unique too (PostgreSQL 15+).

Revision ID: 0029
Revises: 0028
Create Date: 2026-11-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0029"
down_revision: Union[str, Sequence[str], None] = "0028"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "partner_electricity_prices", sa.Column("project_id", sa.BigInteger(), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_partner_electricity_prices_project_id_projects"),
        "partner_electricity_prices", "projects", ["project_id"], ["id"], ondelete="CASCADE",
    )
    op.add_column(
        "partner_electricity_prices",
        sa.Column("use_tariff", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_partner_electricity_prices_tariff_on_project_only"),
        "partner_electricity_prices",
        "NOT use_tariff OR (amount IS NULL AND project_id IS NOT NULL)",
    )
    op.drop_constraint(
        "uq_partner_electricity_prices_partner_id_effective_from",
        "partner_electricity_prices", type_="unique",
    )
    op.create_unique_constraint(
        op.f("uq_partner_electricity_prices_scope_day"),
        "partner_electricity_prices", ["partner_id", "project_id", "effective_from"],
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    # Back to one price per partner: their per-project rows can't be kept.
    op.execute("DELETE FROM partner_electricity_prices WHERE project_id IS NOT NULL")
    op.drop_constraint(
        "uq_partner_electricity_prices_scope_day",
        "partner_electricity_prices", type_="unique",
    )
    op.create_unique_constraint(
        op.f("uq_partner_electricity_prices_partner_id_effective_from"),
        "partner_electricity_prices", ["partner_id", "effective_from"],
    )
    op.drop_constraint(
        op.f("ck_partner_electricity_prices_tariff_on_project_only"), "partner_electricity_prices",
        type_="check",
    )
    op.drop_column("partner_electricity_prices", "use_tariff")
    op.drop_constraint(
        "fk_partner_electricity_prices_project_id_projects", "partner_electricity_prices",
        type_="foreignkey",
    )
    op.drop_column("partner_electricity_prices", "project_id")

"""each section has its own electricity price; graphics cards at 16 fils

Revision ID: 0013
Revises: 0012
Create Date: 2026-10-31 23:50:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0013'
down_revision: Union[str, Sequence[str], None] = '0012'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('electricity_tariffs', sa.Column('kind', sa.String(length=8), server_default='gpu', nullable=False))
    op.drop_constraint(op.f('uq_electricity_tariffs_effective_from'), 'electricity_tariffs', type_='unique')
    op.create_unique_constraint(op.f('uq_electricity_tariffs_kind_effective_from'), 'electricity_tariffs', ['kind', 'effective_from'])
    # What was one price stays the ASIC machines' price. The owner gave the graphics cards' as
    # 0.016 BHD/kWh; the peg is the one the panel already used for the existing row.
    op.execute(
        "INSERT INTO electricity_tariffs (kind, effective_from, usd_per_kwh, notes, created_by) "
        "SELECT 'asic', effective_from, usd_per_kwh, notes, created_by FROM electricity_tariffs"
    )
    op.execute(
        "UPDATE electricity_tariffs SET usd_per_kwh = 0.04255319, notes = '0.016 BHD/kWh' "
        "WHERE kind = 'gpu' AND effective_from = "
        "(SELECT max(effective_from) FROM electricity_tariffs WHERE kind = 'gpu')"
    )


def downgrade() -> None:
    op.execute("DELETE FROM electricity_tariffs WHERE kind = 'asic'")
    op.drop_constraint(op.f('uq_electricity_tariffs_kind_effective_from'), 'electricity_tariffs', type_='unique')
    op.create_unique_constraint(op.f('uq_electricity_tariffs_effective_from'), 'electricity_tariffs', ['effective_from'])
    op.drop_column('electricity_tariffs', 'kind')

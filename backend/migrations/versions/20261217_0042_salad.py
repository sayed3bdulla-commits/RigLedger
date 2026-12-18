"""Salad compute rental (salad.md, 2026-12-17): the `salad` platform, the owner's lifetime-earnings
entries, and the panel's own history of Salad's public demand monitor (read at most once an hour,
kept 400 days). The panel never signs in to Salad.

Going back: take a backup first (the entries are deleted for good). The downgrade deletes the Salad
records, but the computed days (`daily_device_pnl`, `partner_allocations`) keep their money until
they are recomputed, and the sync recomputes the last week only. So after a downgrade recompute
every day it names in its log (POST /api/accounting/recompute, from that day to today), or restore
the backup taken before the upgrade.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-17
"""
import logging
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = '0042'
down_revision: Union[str, Sequence[str], None] = '0041'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

RATE = sa.Numeric(precision=38, scale=18)


def upgrade() -> None:
    op.execute(
        "INSERT INTO platforms (code, name, kind, website, is_builtin) "
        "VALUES ('salad', 'Salad', 'rental', 'https://salad.com', true)"
    )
    op.create_table('salad_entries',
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('device_id', sa.BigInteger(), nullable=True),
    sa.Column('lifetime_usd', sa.Numeric(precision=20, scale=8), nullable=False),
    sa.Column('start_day', sa.Date(), nullable=True),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('voided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('void_reason', sa.Text(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('lifetime_usd >= 0', name=op.f('ck_salad_entries_lifetime_nonneg')),
    sa.CheckConstraint('(voided_at IS NULL) = (void_reason IS NULL)', name=op.f('ck_salad_entries_void_has_reason')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_salad_entries_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['device_id'], ['devices.id'], name=op.f('fk_salad_entries_device_id_devices'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_salad_entries'))
    )
    op.create_index('ix_salad_entries_device_at', 'salad_entries', ['device_id', 'at'], unique=False)
    op.create_table('salad_demand_samples',
    sa.Column('taken_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('name', sa.String(length=128), nullable=False),
    sa.Column('display_name', sa.String(length=128), nullable=True),
    sa.Column('tier', sa.String(length=16), nullable=True),
    sa.Column('tier_name', sa.String(length=32), nullable=True),
    sa.Column('utilization_pct', sa.Numeric(precision=12, scale=4), nullable=True),
    sa.Column('avg_rate', RATE, nullable=True),
    sa.Column('top25_rate', RATE, nullable=True),
    sa.Column('min_rate', RATE, nullable=True),
    sa.Column('max_rate', RATE, nullable=True),
    sa.Column('ram_gb', sa.SmallInteger(), nullable=True),
    sa.Column('variant_names', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_salad_demand_samples')),
    sa.UniqueConstraint('taken_at', 'name', name=op.f('uq_salad_demand_samples_taken_at_name'))
    )
    op.create_index('ix_salad_demand_samples_name_taken', 'salad_demand_samples', ['name', 'taken_at'], unique=False)


def downgrade() -> None:
    first, last, total = op.get_bind().execute(sa.text(
        "SELECT min(period_start), max(period_end), sum(usd_net_amount) FROM revenue_records r "
        "JOIN platforms p ON p.id = r.platform_id WHERE p.code = 'salad'")).one()
    if first is not None:
        log.warning("Salad records of %s USD deleted: the computed days still hold them. Recompute "
                    "from %s to %s (POST /api/accounting/recompute) or restore the backup.",
                    total, first.date(), last.date())
    op.drop_index('ix_salad_demand_samples_name_taken', table_name='salad_demand_samples')
    op.drop_table('salad_demand_samples')
    op.drop_index('ix_salad_entries_device_at', table_name='salad_entries')
    op.drop_table('salad_entries')
    # What the entries brought goes with them; the Salad account's links go with the account.
    op.execute("DELETE FROM revenue_records WHERE platform_id IN "
               "(SELECT id FROM platforms WHERE code = 'salad')")
    op.execute("DELETE FROM integration_accounts WHERE platform_id IN "
               "(SELECT id FROM platforms WHERE code = 'salad')")
    op.execute("DELETE FROM platforms WHERE code = 'salad'")

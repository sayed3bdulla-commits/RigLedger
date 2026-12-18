"""The owner's note and pictures on a partner's invoice for a month (the owner, 2026-12-15: «زر ارفاق
صورة وملاحظة… ليش مثلا العائد قل»). Pictures are kept small: WebP of at most 1600 px a side and a
thumbnail; Settings can delete them all at once.

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-15
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0040'
down_revision: Union[str, Sequence[str], None] = '0039'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('invoice_notes',
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('partner_id', sa.BigInteger(), nullable=False),
    sa.Column('month', sa.String(length=7), nullable=False),
    sa.Column('text', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_by', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind IN ('gpu', 'asic')", name=op.f('ck_invoice_notes_kind_known')),
    sa.ForeignKeyConstraint(['partner_id'], ['partners.id'], name=op.f('fk_invoice_notes_partner_id_partners'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_invoice_notes_updated_by_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_invoice_notes')),
    sa.UniqueConstraint('kind', 'partner_id', 'month', name=op.f('uq_invoice_notes_kind_partner_id_month'))
    )
    op.create_table('invoice_note_images',
    sa.Column('note_id', sa.BigInteger(), nullable=False),
    sa.Column('width', sa.Integer(), nullable=False),
    sa.Column('height', sa.Integer(), nullable=False),
    sa.Column('image', sa.LargeBinary(), nullable=False),
    sa.Column('thumb', sa.LargeBinary(), nullable=False),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_invoice_note_images_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['note_id'], ['invoice_notes.id'], name=op.f('fk_invoice_note_images_note_id_invoice_notes'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_invoice_note_images'))
    )
    op.create_index(op.f('ix_invoice_note_images_note_id'), 'invoice_note_images', ['note_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_invoice_note_images_note_id'), table_name='invoice_note_images')
    op.drop_table('invoice_note_images')
    op.drop_table('invoice_notes')

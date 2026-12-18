"""One name for each card, everywhere (the owner, 2026-12-13: «اعادة تسمية كل الكروت ليكونون ب الاسم
ذاته ومايصير فيه تعارضات ابدا»): "RTX 3090 MSI SUPRIM X 1x". The card's maker (`brand`, read from its
PCI subsystem when the agent sends it) and its edition, which the owner types. A machine with no
card rows keeps them on itself. `assets.card_id` says which card a machine's own asset was before
its cards were tracked, so the same card is one row, not two.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-13
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0039'
down_revision: Union[str, Sequence[str], None] = '0038'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('device_gpus', sa.Column('brand', sa.String(length=32), nullable=True))
    op.add_column('device_gpus', sa.Column('edition', sa.String(length=48), nullable=True))
    op.add_column('devices', sa.Column('edition', sa.String(length=48), nullable=True))
    op.add_column('assets', sa.Column('card_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key('fk_assets_card_id_device_gpus', 'assets', 'device_gpus',
                          ['card_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    op.drop_constraint('fk_assets_card_id_device_gpus', 'assets', type_='foreignkey')
    op.drop_column('assets', 'card_id')
    op.drop_column('devices', 'edition')
    op.drop_column('device_gpus', 'edition')
    op.drop_column('device_gpus', 'brand')

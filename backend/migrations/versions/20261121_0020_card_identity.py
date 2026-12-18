"""Know each graphics card by the identity the driver gives it, not by its slot number.

nvidia-smi's index is the card's place in the PCI order, so it shifts when a card is added or
removed. The UUID stays with the card. Cards seen before this change keep counting as seen now,
so none is taken out of the books by the first reading after the upgrade.

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-21
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0020"
down_revision: Union[str, Sequence[str], None] = "0019"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("device_gpus", sa.Column("uuid", sa.String(length=64), nullable=True))
    op.add_column("device_gpus", sa.Column("pci_bus_id", sa.String(length=32), nullable=True))
    op.add_column(
        "device_gpus", sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index("ix_device_gpus_uuid", "device_gpus", ["uuid"])
    # One card is in one place at a time: a moved or returned card gets a new row.
    op.create_index(
        "uq_device_gpus_uuid_installed",
        "device_gpus",
        ["uuid"],
        unique=True,
        postgresql_where=sa.text("uuid IS NOT NULL AND removed_on IS NULL"),
    )
    op.execute("UPDATE device_gpus SET last_seen_at = now() WHERE removed_on IS NULL")


def downgrade() -> None:
    op.drop_index("uq_device_gpus_uuid_installed", table_name="device_gpus")
    op.drop_index("ix_device_gpus_uuid", table_name="device_gpus")
    op.drop_column("device_gpus", "last_seen_at")
    op.drop_column("device_gpus", "pci_bus_id")
    op.drop_column("device_gpus", "uuid")

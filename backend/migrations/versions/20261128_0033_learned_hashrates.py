"""The hashrate a mining estimate is valued at when the owner entered none (the owner's rules of
2026-11-28): the machine's own learned hashrate, else the card model's reference.

- `learned_hashrates`: per machine and algorithm, the time-weighted average of what it really ran
  at over its last running day, with when it was last read. Kept while the card is idle or
  stopped, so its next mining day is valued at it.
- One reference hashrate, seeded with its published source and the date it was read: the RTX 3080
  (10 GB, the catalogue model Kryptex's page is for) on PearlHash/PRL, 105 TH/s at 240 W.

Revision ID: 0033
Revises: 0032
Create Date: 2026-11-28
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0033"
down_revision: Union[str, Sequence[str], None] = "0032"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

REFERENCE_SOURCE = (
    "https://pool.kryptex.com/de/device/gpu/nvidia/nvidia-geforce-rtx-3080 "
    "(Kryptex pool device page, 105.00 TH/s at 240 W)"
)


def upgrade() -> None:
    op.create_table(
        "learned_hashrates",
        sa.Column("device_id", sa.BigInteger(), nullable=False),
        sa.Column("algorithm", sa.String(length=32), nullable=False),
        sa.Column("coin", sa.String(length=32), nullable=True),
        sa.Column("hashrate_hs", sa.Numeric(precision=38, scale=12), nullable=False),
        sa.Column("running_hours", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("hashrate_hs > 0", name=op.f("ck_learned_hashrates_hashrate_pos")),
        sa.ForeignKeyConstraint(
            ["device_id"], ["devices.id"],
            name=op.f("fk_learned_hashrates_device_id_devices"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_learned_hashrates")),
        sa.UniqueConstraint(
            "device_id", "algorithm", name=op.f("uq_learned_hashrates_device_id_algorithm"),
        ),
    )
    op.execute(
        sa.text(
            "INSERT INTO reference_hashrates (gpu_model_id, algorithm, coin, hashrate, unit,"
            " power_w, settings_note, source, source_date)"
            " SELECT id, 'PearlHash', 'PRL', 105, 'TH/s', 240, NULL, :source, DATE '2026-11-28'"
            " FROM gpu_models WHERE manufacturer = 'NVIDIA' AND model_name = 'RTX 3080'"
            " AND vram_gb = 10 AND is_builtin ORDER BY id LIMIT 1"
        ).bindparams(source=REFERENCE_SOURCE)
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM reference_hashrates WHERE source = :source"
            " AND source_date = DATE '2026-11-28'"
        ).bindparams(source=REFERENCE_SOURCE)
    )
    op.drop_table("learned_hashrates")

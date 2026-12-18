"""One-step machine enrolment: a hashed one-hour code on the device, what the agent runs on and
which miner it controls, and the enrol attempts that limit guessing per client address.

Revision ID: 0024
Revises: 0023
Create Date: 2026-11-25
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0024"
down_revision: Union[str, Sequence[str], None] = "0023"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("enroll_code_hash", sa.String(length=64), nullable=True))
    op.add_column(
        "devices", sa.Column("enroll_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("devices", sa.Column("agent_os", sa.String(length=16), nullable=True))
    op.add_column("devices", sa.Column("miner_kind", sa.String(length=16), nullable=True))
    op.add_column("devices", sa.Column("miner_start", sa.Text(), nullable=True))
    op.create_unique_constraint(
        "uq_devices_enroll_code_hash", "devices", ["enroll_code_hash"]
    )
    op.create_table(
        "enroll_attempts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("ip", sa.String(length=64), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_enroll_attempts"),
    )
    op.create_index("ix_enroll_attempts_ip_at", "enroll_attempts", ["ip", "at"])


def downgrade() -> None:
    op.drop_index("ix_enroll_attempts_ip_at", table_name="enroll_attempts")
    op.drop_table("enroll_attempts")
    op.drop_constraint("uq_devices_enroll_code_hash", "devices", type_="unique")
    op.drop_column("devices", "miner_start")
    op.drop_column("devices", "miner_kind")
    op.drop_column("devices", "agent_os")
    op.drop_column("devices", "enroll_expires_at")
    op.drop_column("devices", "enroll_code_hash")

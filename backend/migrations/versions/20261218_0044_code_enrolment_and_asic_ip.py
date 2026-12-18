"""Round 5 (2026-12-18): a GPU machine is added with one code, an ASIC with its IP, and the
hashrate estimate is gone.

- `devices.enroll_expires_at` goes: a code now works until it is used or replaced. Codes that had
  already run out are cleared first, so none comes back to life.
- `devices.enrolled_at`: when the machine's current agent token was issued from a code, so the
  panel can say "waiting for the machine" until its first reading after it.
- `devices.name_from_host`: the owner gave no name; the machine's host name replaces the
  placeholder when it enrols.
- `devices.lan_kind` (cgminer | iceriver): how an ASIC at `devices.internal_ip` is read. Both are
  filled from the machines already read from machines.list (their LAN account's ip and kind).
- `learned_hashrates` is dropped (only the hashrate estimate read it), and so is the one seeded
  reference hashrate (a single card on a single coin, only there for that estimate).

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-18
"""
import ipaddress
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0044'
down_revision: Union[str, Sequence[str], None] = '0043'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

KINDS = ("cgminer", "iceriver")
REFERENCE_SOURCE = (
    "https://pool.kryptex.com/de/device/gpu/nvidia/nvidia-geforce-rtx-3080 "
    "(Kryptex pool device page, 105.00 TH/s at 240 W)"
)


def _lan_machines(bind) -> list[tuple[int, str, str | None]]:
    """(device id, ip, kind) of every ASIC linked to a LAN account that has a usable IPv4."""
    rows = bind.execute(sa.text(
        "SELECT DISTINCT ON (l.device_id) l.device_id, a.config->>'ip', a.config->>'kind'"
        " FROM device_platform_links l"
        " JOIN integration_accounts a ON a.id = l.integration_account_id"
        " JOIN platforms p ON p.id = a.platform_id"
        " JOIN devices d ON d.id = l.device_id"
        " WHERE p.code = 'lan' AND d.device_type = 'asic'"
        " ORDER BY l.device_id, l.active_from DESC, l.id DESC"
    )).all()
    out = []
    for device_id, ip, kind in rows:
        try:
            found = ipaddress.IPv4Address((ip or "").strip())
        except ValueError:
            continue
        out.append((device_id, str(found), kind if kind in KINDS else None))
    return out


def upgrade() -> None:
    op.execute(
        "UPDATE devices SET enroll_code_hash = NULL WHERE enroll_code_hash IS NOT NULL"
        " AND (enroll_expires_at IS NULL OR enroll_expires_at <= now())"
    )
    op.drop_column('devices', 'enroll_expires_at')
    op.add_column('devices', sa.Column('enrolled_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('devices', sa.Column('name_from_host', sa.Boolean(),
                                       server_default=sa.text('false'), nullable=False))
    op.add_column('devices', sa.Column('lan_kind', sa.String(length=16), nullable=True))
    bind = op.get_bind()
    for device_id, ip, kind in _lan_machines(bind):
        bind.execute(sa.text(
            "UPDATE devices SET internal_ip = CAST(:ip AS inet), lan_kind = :kind WHERE id = :id"
        ).bindparams(ip=ip, kind=kind, id=device_id))
    op.drop_table('learned_hashrates')
    op.execute(sa.text(
        "DELETE FROM reference_hashrates WHERE source = :source"
        " AND source_date = DATE '2026-11-28'"
    ).bindparams(source=REFERENCE_SOURCE))


def downgrade() -> None:
    op.execute(sa.text(
        "INSERT INTO reference_hashrates (gpu_model_id, algorithm, coin, hashrate, unit,"
        " power_w, settings_note, source, source_date)"
        " SELECT id, 'PearlHash', 'PRL', 105, 'TH/s', 240, NULL, :source, DATE '2026-11-28'"
        " FROM gpu_models WHERE manufacturer = 'NVIDIA' AND model_name = 'RTX 3080'"
        " AND vram_gb = 10 AND is_builtin ORDER BY id LIMIT 1"
    ).bindparams(source=REFERENCE_SOURCE))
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
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.CheckConstraint("hashrate_hs > 0", name=op.f("ck_learned_hashrates_hashrate_pos")),
        sa.ForeignKeyConstraint(["device_id"], ["devices.id"],
                                name=op.f("fk_learned_hashrates_device_id_devices"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_learned_hashrates")),
        sa.UniqueConstraint("device_id", "algorithm",
                            name=op.f("uq_learned_hashrates_device_id_algorithm")),
    )
    # The ASIC's IP stays in internal_ip, where the owner may have typed it before.
    op.drop_column('devices', 'lan_kind')
    op.drop_column('devices', 'name_from_host')
    op.drop_column('devices', 'enrolled_at')
    # A code made after the upgrade had no end; going back gives it the old hour from now.
    op.add_column('devices', sa.Column('enroll_expires_at', sa.DateTime(timezone=True),
                                       nullable=True))
    op.execute("UPDATE devices SET enroll_expires_at = now() + interval '1 hour'"
               " WHERE enroll_code_hash IS NOT NULL")

"""seed reference data: platforms, NVIDIA RTX 3060-5090 catalog, default settings

Data is embedded here (not imported from app code) so this migration stays reproducible
even if application modules change later.

GPU specs are NVIDIA reference values (Founders Edition / reference board power, i.e.
"Total Graphics Power"). Partner cards often ship with different power limits and clocks.
They were compiled from NVIDIA's published specifications on 2026-10-29 and are editable
in the catalog. No hashrates are seeded: they depend on algorithm, coin and tuning and
must be entered with their own source and date.

Revision ID: 0002
Revises: 0001
"""

import json
import os
from collections.abc import Sequence
from datetime import date
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SPEC_SOURCE = (
    "NVIDIA published reference specifications (reference/Founders Edition total graphics "
    "power). Partner cards vary - verify against the card vendor."
)
SPEC_AS_OF = date(2026, 10, 29)

# (series, model_name, architecture, vram_gb, memory_type, reference_power_w, release_year)
NVIDIA_RTX = [
    ("GeForce RTX 30", "RTX 3060", "Ampere", 8, "GDDR6", 170, 2022),
    ("GeForce RTX 30", "RTX 3060", "Ampere", 12, "GDDR6", 170, 2021),
    ("GeForce RTX 30", "RTX 3060 Ti", "Ampere", 8, "GDDR6", 200, 2020),
    ("GeForce RTX 30", "RTX 3070", "Ampere", 8, "GDDR6", 220, 2020),
    ("GeForce RTX 30", "RTX 3070 Ti", "Ampere", 8, "GDDR6X", 290, 2021),
    ("GeForce RTX 30", "RTX 3080", "Ampere", 10, "GDDR6X", 320, 2020),
    ("GeForce RTX 30", "RTX 3080", "Ampere", 12, "GDDR6X", 350, 2022),
    ("GeForce RTX 30", "RTX 3080 Ti", "Ampere", 12, "GDDR6X", 350, 2021),
    ("GeForce RTX 30", "RTX 3090", "Ampere", 24, "GDDR6X", 350, 2020),
    ("GeForce RTX 30", "RTX 3090 Ti", "Ampere", 24, "GDDR6X", 450, 2022),
    ("GeForce RTX 40", "RTX 4060", "Ada Lovelace", 8, "GDDR6", 115, 2023),
    ("GeForce RTX 40", "RTX 4060 Ti", "Ada Lovelace", 8, "GDDR6", 160, 2023),
    ("GeForce RTX 40", "RTX 4060 Ti", "Ada Lovelace", 16, "GDDR6", 165, 2023),
    ("GeForce RTX 40", "RTX 4070", "Ada Lovelace", 12, "GDDR6X", 200, 2023),
    ("GeForce RTX 40", "RTX 4070 SUPER", "Ada Lovelace", 12, "GDDR6X", 220, 2024),
    ("GeForce RTX 40", "RTX 4070 Ti", "Ada Lovelace", 12, "GDDR6X", 285, 2023),
    ("GeForce RTX 40", "RTX 4070 Ti SUPER", "Ada Lovelace", 16, "GDDR6X", 285, 2024),
    ("GeForce RTX 40", "RTX 4080", "Ada Lovelace", 16, "GDDR6X", 320, 2022),
    ("GeForce RTX 40", "RTX 4080 SUPER", "Ada Lovelace", 16, "GDDR6X", 320, 2024),
    ("GeForce RTX 40", "RTX 4090", "Ada Lovelace", 24, "GDDR6X", 450, 2022),
    ("GeForce RTX 50", "RTX 5060", "Blackwell", 8, "GDDR7", 145, 2025),
    ("GeForce RTX 50", "RTX 5060 Ti", "Blackwell", 8, "GDDR7", 180, 2025),
    ("GeForce RTX 50", "RTX 5060 Ti", "Blackwell", 16, "GDDR7", 180, 2025),
    ("GeForce RTX 50", "RTX 5070", "Blackwell", 12, "GDDR7", 250, 2025),
    ("GeForce RTX 50", "RTX 5070 Ti", "Blackwell", 16, "GDDR7", 300, 2025),
    ("GeForce RTX 50", "RTX 5080", "Blackwell", 16, "GDDR7", 360, 2025),
    ("GeForce RTX 50", "RTX 5090", "Blackwell", 32, "GDDR7", 575, 2025),
]

PLATFORMS = [
    ("clore", "Clore.ai", "rental", "https://clore.ai"),
    ("kryptex", "Kryptex Pool", "mining", "https://pool.kryptex.com"),
    ("manual", "Manual entry / import", "other", None),
]

# Defaults apply from the beginning of history; later changes add new versions.
SETTINGS_EPOCH = "2000-01-01T00:00:00+00:00"
DEFAULT_SETTINGS = {
    "timezone": "UTC",  # replaced by DEFAULT_TIMEZONE when it is set (the installers write it)
    "accounting_day_start_hour": 0,
    "base_currency": "USD",
    "display_currency": "USD",
    "rounding_policy": "half_up",
    "display_decimals": 2,
    "sync_interval_minutes": 60,
    # How a negative daily result is handled: "allocate" (partners share the loss by
    # ownership) or "carry_forward" (offset against the asset's future profit).
    "loss_policy": "allocate",
    "raw_snapshot_retention_days": 365,
    "audit_log_retention_days": None,  # keep forever
}

# Bahraini dinar peg: 0.376 BHD per USD -> 1 BHD = 1/0.376 USD. Editable FX row.
BHD_USD = "2.659574468085106382978723404"


def first_timezone() -> str:
    """A new install's accounting timezone: DEFAULT_TIMEZONE (the installers write it), else
    UTC. Settings can change it later; a typo stops the install instead of being stored."""
    tz = os.environ.get("DEFAULT_TIMEZONE", "").strip() or str(DEFAULT_SETTINGS["timezone"])
    ZoneInfo(tz)
    return tz


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "INSERT INTO platforms (code, name, kind, website, is_builtin)"
            " VALUES (:code, :name, :kind, :website, true)"
        ),
        [dict(zip(("code", "name", "kind", "website"), p, strict=True)) for p in PLATFORMS],
    )
    conn.execute(
        sa.text(
            "INSERT INTO gpu_models (manufacturer, series, model_name, architecture, vram_gb,"
            " memory_type, reference_power_w, release_year, spec_source, spec_as_of, is_builtin)"
            " VALUES ('NVIDIA', :series, :model_name, :architecture, :vram_gb, :memory_type,"
            " :reference_power_w, :release_year, :spec_source, :spec_as_of, true)"
        ),
        [
            {
                "series": s, "model_name": m, "architecture": a, "vram_gb": v,
                "memory_type": mt, "reference_power_w": w, "release_year": y,
                "spec_source": SPEC_SOURCE, "spec_as_of": SPEC_AS_OF,
            }
            for s, m, a, v, mt, w, y in NVIDIA_RTX
        ],
    )
    conn.execute(
        sa.text(
            "INSERT INTO app_settings (key, value, effective_from, reason)"
            " VALUES (:key, CAST(:value AS jsonb), CAST(:eff AS timestamptz), 'initial default')"
        ),
        [
            {"key": k, "value": json.dumps(v), "eff": SETTINGS_EPOCH}
            for k, v in {**DEFAULT_SETTINGS, "timezone": first_timezone()}.items()
        ],
    )
    conn.execute(
        sa.text(
            "INSERT INTO fx_rates (base, quote, rate, as_of, source)"
            " VALUES ('BHD', 'USD', :rate, CAST(:as_of AS timestamptz), 'manual:peg_0.376')"
        ),
        {"rate": BHD_USD, "as_of": SETTINGS_EPOCH},
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text("DELETE FROM fx_rates WHERE source = 'manual:peg_0.376' AND as_of = :as_of"),
        {"as_of": SETTINGS_EPOCH},
    )
    conn.execute(
        sa.text("DELETE FROM app_settings WHERE reason = 'initial default' AND key = ANY(:keys)"),
        {"keys": list(DEFAULT_SETTINGS)},
    )
    conn.execute(sa.text("DELETE FROM gpu_models WHERE is_builtin"))
    conn.execute(sa.text("DELETE FROM platforms WHERE is_builtin"))

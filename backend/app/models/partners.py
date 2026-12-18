"""Partners, ownable assets, contributions and effective-dated ownership shares.

Ownership is always per *asset*. A device, a single GPU card, or a shared capital pool
is an asset; a partner's share of one asset never leaks into another (GPU.md §3).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import (
    AssetKind,
    CreatedAtMixin,
    IdMixin,
    OwnershipMethod,
    Percent,
    TimestampMixin,
    UsdAmount,
    str_enum,
)


class Partner(IdMixin, TimestampMixin, Base):
    __tablename__ = "partners"

    code: Mapped[str] = mapped_column(String(32), unique=True)  # e.g. "P1"
    name: Mapped[str] = mapped_column(String(128))
    notes: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class Project(IdMixin, TimestampMixin, Base):
    """One partnership: who paid what, and the devices or cards that money bought."""

    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint("deleted_at IS NULL OR archived_at IS NOT NULL",
                        name="deleted_is_archived"),
    )

    name: Mapped[str] = mapped_column(String(128))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    kind: Mapped[str] = mapped_column(String(8), server_default="gpu")  # gpu or asic
    # Deleted for good by the owner (services/project.py, `delete_project`): marked wherever money
    # is still owed on it, gone from every list once nothing is.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Archived or deleted with its money kept on the partners page and the dues (every project
    # archived from migration 0043 on); one archived before it stays out of them, as it was.
    keeps_books: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # What archiving did, so a restore undoes exactly that: {"day", "cards", "devices"}.
    archive_effects: Mapped[dict | None] = mapped_column(JSONB)


class Asset(IdMixin, TimestampMixin, Base):
    __tablename__ = "assets"
    __table_args__ = (
        CheckConstraint(
            "(kind = 'device' AND device_id IS NOT NULL AND device_gpu_id IS NULL)"
            " OR (kind = 'gpu_card' AND device_gpu_id IS NOT NULL)"
            " OR (kind = 'shared_pool' AND device_id IS NULL AND device_gpu_id IS NULL)",
            name="kind_matches_target",
        ),
    )

    kind: Mapped[AssetKind] = mapped_column(str_enum(AssetKind, "asset_kind"))
    name: Mapped[str] = mapped_column(String(128))
    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="RESTRICT"), unique=True
    )
    device_gpu_id: Mapped[int | None] = mapped_column(
        ForeignKey("device_gpus.id", ondelete="RESTRICT"), unique=True
    )
    ownership_method: Mapped[OwnershipMethod] = mapped_column(
        str_enum(OwnershipMethod, "ownership_method")
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    # A machine's own asset from before its cards were tracked: the card it was, so that card is
    # one row and one name, not two (services/card_names.py links them).
    card_id: Mapped[int | None] = mapped_column(
        ForeignKey("device_gpus.id", ondelete="SET NULL", name="fk_assets_card_id_device_gpus"))


class Contribution(IdMixin, CreatedAtMixin, Base):
    """Money a partner put into an asset. Append-only: corrections are new rows that
    reference the corrected row, never edits."""

    __tablename__ = "contributions"
    __table_args__ = (
        CheckConstraint("amount_usd <> 0", name="amount_nonzero"),
        CheckConstraint(
            "amount_usd > 0 OR corrects_id IS NOT NULL", name="negative_only_as_correction"
        ),
    )

    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id", ondelete="RESTRICT"))
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    amount_usd: Mapped[Decimal] = mapped_column(UsdAmount)
    contributed_on: Mapped[date] = mapped_column(Date)
    description: Mapped[str | None] = mapped_column(Text)
    corrects_id: Mapped[int | None] = mapped_column(ForeignKey("contributions.id"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class OwnershipShare(IdMixin, CreatedAtMixin, Base):
    """Partner's percentage of an asset from `effective_from` (inclusive) until the next
    version for that asset. Shares of one asset/effective date must sum to 100 — checked
    by the accounting service when a version is written."""

    __tablename__ = "ownership_shares"
    __table_args__ = (
        UniqueConstraint("asset_id", "partner_id", "effective_from"),
        CheckConstraint("percent >= 0 AND percent <= 100", name="percent_range"),
    )

    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id", ondelete="RESTRICT"))
    percent: Mapped[Decimal] = mapped_column(Percent)
    effective_from: Mapped[date] = mapped_column(Date)
    method: Mapped[OwnershipMethod] = mapped_column(str_enum(OwnershipMethod, "ownership_method"))
    reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class PartnerElectricityPrice(IdMixin, CreatedAtMixin, Base):
    """A partner's own electricity price per kWh from `effective_from` (inclusive), for one project
    (`project_id`) or for all their projects (`project_id` None). For a project and a day, their
    latest row among that project's and the "all" ones, by (effective_from, id), is in force: the
    last one set wins. With no `amount`: an "all" row means the panel's tariff; a project row means
    the tariff when `use_tariff`, else no own price for the project, so the "all" price applies.
    One row per partner, scope and day: setting it again that day replaces it."""

    __tablename__ = "partner_electricity_prices"
    __table_args__ = (
        UniqueConstraint("partner_id", "project_id", "effective_from",
                         name="uq_partner_electricity_prices_scope_day",
                         postgresql_nulls_not_distinct=True),
        CheckConstraint("amount IS NULL OR amount >= 0", name="amount_nonneg"),
        CheckConstraint("currency IN ('USD', 'BHD')", name="currency_known"),
        CheckConstraint("NOT use_tariff OR (amount IS NULL AND project_id IS NOT NULL)",
                        name="tariff_on_project_only"),
    )

    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id", ondelete="RESTRICT"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    effective_from: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    currency: Mapped[str] = mapped_column(String(3))
    use_tariff: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

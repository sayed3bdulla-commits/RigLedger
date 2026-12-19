"""Rentals, revenue records, payouts and FX rates.

Idempotency: every imported row carries `(platform_id, source_record_id)` with a UNIQUE
constraint. Re-running an import can only upsert, never duplicate.

Facts vs estimates: `revenue_records.nature` separates actual from estimate. Mining
credited earnings (`platform_reported`) and wallet payouts (`wallet_payout`) are the same
money at two stages — the accounting engine recognises only the method configured in
`device_rates.mining_recognition`; payouts are also kept in `payouts` for reconciliation.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import (
    CoinAmount,
    CreatedAtMixin,
    IdMixin,
    PricePeriodDb,
    Rate,
    RentalEvidence,
    RentalStatus,
    RentalType,
    RevenueNature,
    RevenueSource,
    RevenueStream,
    TimestampMixin,
    UsdAmount,
    str_enum,
)


class Rental(IdMixin, TimestampMixin, Base):
    """One rental contract as a half-open interval [started_at, ended_at)."""

    __tablename__ = "rentals"
    __table_args__ = (
        UniqueConstraint("platform_id", "source_record_id"),
        CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name="interval_ordered"),
        CheckConstraint("price IS NULL OR price >= 0", name="price_nonneg"),
        CheckConstraint("(price IS NULL) = (price_period IS NULL)", name="price_has_period"),
        CheckConstraint("gpu_count IS NULL OR gpu_count > 0", name="gpu_count_pos"),
        CheckConstraint(
            "(status = 'active') = (ended_at IS NULL)", name="active_iff_open"
        ),
        Index("ix_rentals_device_started", "device_id", "started_at"),
    )

    platform_id: Mapped[int] = mapped_column(ForeignKey("platforms.id", ondelete="RESTRICT"))
    integration_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("integration_accounts.id", ondelete="SET NULL")
    )
    source_record_id: Mapped[str] = mapped_column(String(255))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"))
    external_server_id: Mapped[str | None] = mapped_column(String(255))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expected_end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rental_type: Mapped[RentalType] = mapped_column(
        str_enum(RentalType, "rental_type"), server_default=RentalType.UNKNOWN.value
    )
    status: Mapped[RentalStatus] = mapped_column(str_enum(RentalStatus, "rental_status"))
    evidence: Mapped[RentalEvidence] = mapped_column(str_enum(RentalEvidence, "rental_evidence"))
    currency: Mapped[str | None] = mapped_column(String(32))
    price: Mapped[Decimal | None] = mapped_column(Rate)
    price_period: Mapped[PricePeriodDb | None] = mapped_column(
        str_enum(PricePeriodDb, "price_period")
    )
    gpu_count: Mapped[int | None] = mapped_column(SmallInteger)
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)


class FxRate(IdMixin, CreatedAtMixin, Base):
    """Price of 1 unit of `base` in `quote` at `as_of`, from `source`."""

    __tablename__ = "fx_rates"
    __table_args__ = (
        UniqueConstraint("base", "quote", "as_of", "source"),
        CheckConstraint("rate > 0", name="rate_pos"),
        CheckConstraint("base <> quote", name="distinct_pair"),
        Index("ix_fx_rates_pair_time", "base", "quote", "as_of"),
    )

    base: Mapped[str] = mapped_column(String(32))  # BTC, CLORE, LOCAL (the local currency)
    quote: Mapped[str] = mapped_column(String(32))  # USD
    rate: Mapped[Decimal] = mapped_column(Rate)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(64))  # "manual", "kryptex.price_chart", ...
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class Payout(IdMixin, CreatedAtMixin, Base):
    """Money actually sent by a platform to our wallet."""

    __tablename__ = "payouts"
    __table_args__ = (
        UniqueConstraint("platform_id", "source_record_id"),
        CheckConstraint("amount > 0", name="amount_pos"),
        CheckConstraint("fee_amount >= 0", name="fee_nonneg"),
    )

    platform_id: Mapped[int] = mapped_column(ForeignKey("platforms.id", ondelete="RESTRICT"))
    integration_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("integration_accounts.id", ondelete="SET NULL")
    )
    source_record_id: Mapped[str] = mapped_column(String(255))  # txid when available
    coin: Mapped[str] = mapped_column(String(32))
    amount: Mapped[Decimal] = mapped_column(CoinAmount)
    fee_amount: Mapped[Decimal] = mapped_column(CoinAmount, server_default="0")
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    txid: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str | None] = mapped_column(String(32))  # as reported by the platform
    fx_rate_id: Mapped[int | None] = mapped_column(ForeignKey("fx_rates.id"))
    usd_amount: Mapped[Decimal | None] = mapped_column(UsdAmount)


class RevenueRecord(IdMixin, CreatedAtMixin, Base):
    """A revenue amount for a device over [period_start, period_end).

    net_amount = gross_amount - fee_amount (enforced). Amounts are in `currency`; the USD
    value is stored with the FX rate used, so later FX changes never silently rewrite it.
    """

    __tablename__ = "revenue_records"
    __table_args__ = (
        UniqueConstraint("platform_id", "source_record_id"),
        CheckConstraint("period_end >= period_start", name="period_ordered"),
        CheckConstraint("fee_amount >= 0", name="fee_nonneg"),
        CheckConstraint("net_amount = gross_amount - fee_amount", name="net_is_gross_minus_fee"),
        CheckConstraint(
            "gross_amount >= 0 OR source = 'manual_adjustment'",
            name="negative_only_manual",
        ),
        CheckConstraint(
            "nature = 'estimate' OR source NOT IN"
            " ('hashrate_estimate', 'rental_snapshot_estimate')",
            name="estimate_sources_are_estimates",
        ),
        CheckConstraint(
            "(usd_net_amount IS NULL) OR (currency = 'USD') OR (fx_rate_id IS NOT NULL)",
            name="usd_value_has_rate",
        ),
        Index("ix_revenue_records_device_period", "device_id", "period_start"),
    )

    platform_id: Mapped[int] = mapped_column(ForeignKey("platforms.id", ondelete="RESTRICT"))
    integration_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("integration_accounts.id", ondelete="SET NULL")
    )
    source_record_id: Mapped[str] = mapped_column(String(255))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"))
    rental_id: Mapped[int | None] = mapped_column(ForeignKey("rentals.id", ondelete="SET NULL"))
    stream: Mapped[RevenueStream] = mapped_column(str_enum(RevenueStream, "revenue_stream"))
    nature: Mapped[RevenueNature] = mapped_column(str_enum(RevenueNature, "revenue_nature"))
    source: Mapped[RevenueSource] = mapped_column(str_enum(RevenueSource, "revenue_source"))
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    currency: Mapped[str] = mapped_column(String(32))
    gross_amount: Mapped[Decimal] = mapped_column(CoinAmount)
    fee_amount: Mapped[Decimal] = mapped_column(CoinAmount, server_default="0")
    net_amount: Mapped[Decimal] = mapped_column(CoinAmount)
    fx_rate_id: Mapped[int | None] = mapped_column(ForeignKey("fx_rates.id"))
    usd_net_amount: Mapped[Decimal | None] = mapped_column(UsdAmount)
    payout_id: Mapped[int | None] = mapped_column(ForeignKey("payouts.id", ondelete="SET NULL"))
    # When an estimate is replaced by actual data, the estimate points at its successor.
    superseded_by_id: Mapped[int | None] = mapped_column(ForeignKey("revenue_records.id"))
    raw_snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("platform_snapshots.id", ondelete="SET NULL")
    )
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

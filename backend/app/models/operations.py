"""Electricity tariffs, hardware telemetry and expenses."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import (
    CreatedAtMixin,
    ExpenseAllocation,
    ExpenseCategory,
    Hashrate,
    IdMixin,
    Rate,
    TelemetrySource,
    UsdAmount,
    str_enum,
)


def _same_as(column: str) -> Any:
    """A row written without the amount as entered was entered in USD: it is the USD figure."""
    def default(context: Any) -> Any:
        return context.get_current_parameters()[column]
    return default


class ElectricityTariff(IdMixin, CreatedAtMixin, Base):
    """The price of a kWh from `effective_from` until the next row, as entered: `amount` in
    `currency` (USD or the local currency). A local price is turned into USD day by day at that
    day's rate (`services/settings.tariff_on`); `usd_per_kwh` keeps it in USD at the rate of its
    first day, for reference only."""

    __tablename__ = "electricity_tariffs"
    __table_args__ = (
        CheckConstraint("usd_per_kwh >= 0", name="tariff_nonneg"),
        CheckConstraint("amount >= 0", name="amount_nonneg"),
        CheckConstraint("currency IN ('USD', 'LOCAL')", name="currency_known"),
        UniqueConstraint("kind", "effective_from"),
    )

    kind: Mapped[str] = mapped_column(String(8), server_default="gpu", default="gpu")  # or asic
    effective_from: Mapped[date] = mapped_column(Date)
    usd_per_kwh: Mapped[Decimal] = mapped_column(Rate)
    amount: Mapped[Decimal] = mapped_column(Rate, default=_same_as("usd_per_kwh"))
    currency: Mapped[str] = mapped_column(String(8), server_default="USD", default="USD")
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class TelemetryReading(Base):
    """One sample from the monitoring agent (nvidia-smi) or a platform.

    `gpu_index` = -1 means a whole-device reading (e.g. wall power)."""

    __tablename__ = "telemetry_readings"
    __table_args__ = (
        UniqueConstraint("device_id", "gpu_index", "measured_at", "source"),
        Index("ix_telemetry_device_time", "device_id", "measured_at"),
        CheckConstraint("power_w IS NULL OR power_w >= 0", name="power_nonneg"),
        CheckConstraint(
            "fan_percent IS NULL OR (fan_percent >= 0 AND fan_percent <= 100)", name="fan_range"
        ),
        CheckConstraint(
            "utilization_percent IS NULL OR (utilization_percent >= 0"
            " AND utilization_percent <= 100)",
            name="util_range",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    gpu_index: Mapped[int] = mapped_column(SmallInteger, server_default="-1")
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[TelemetrySource] = mapped_column(str_enum(TelemetrySource, "telemetry_source"))
    gpu_temp_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    memory_temp_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    host_temp_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    fan_rpm: Mapped[int | None] = mapped_column(Integer)
    fan_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    utilization_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    power_w: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    memory_used_mb: Mapped[int | None] = mapped_column(Integer)
    memory_total_mb: Mapped[int | None] = mapped_column(Integer)
    hashrate: Mapped[Decimal | None] = mapped_column(Hashrate)
    hashrate_unit: Mapped[str | None] = mapped_column(String(16))
    uptime_seconds: Mapped[int | None] = mapped_column(BigInteger)
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class Expense(IdMixin, CreatedAtMixin, Base):
    """Operating expense. Voided rather than deleted, so history stays auditable."""

    __tablename__ = "expenses"
    __table_args__ = (
        CheckConstraint("amount_usd > 0", name="amount_pos"),
        CheckConstraint("amount > 0", name="amount_entered_pos"),
        CheckConstraint("currency IN ('USD', 'LOCAL')", name="currency_known"),
        CheckConstraint(
            "(allocation <> 'device_only') OR device_id IS NOT NULL", name="device_only_has_device"
        ),
        CheckConstraint(
            "(allocation <> 'shared_pool') OR asset_id IS NOT NULL", name="shared_pool_has_asset"
        ),
        CheckConstraint("(voided_at IS NULL) = (void_reason IS NULL)", name="void_has_reason"),
        Index("ix_expenses_incurred", "incurred_on"),
    )

    incurred_on: Mapped[date] = mapped_column(Date)
    category: Mapped[ExpenseCategory] = mapped_column(str_enum(ExpenseCategory, "expense_category"))
    description: Mapped[str] = mapped_column(Text)
    # As entered: `amount` in `currency` (USD or the local currency); `amount_usd` is it in USD
    # at the local rate at the end of `incurred_on`, fixed when entered.
    amount: Mapped[Decimal] = mapped_column(UsdAmount, default=_same_as("amount_usd"))
    currency: Mapped[str] = mapped_column(String(8), server_default="USD", default="USD")
    amount_usd: Mapped[Decimal] = mapped_column(UsdAmount)
    allocation: Mapped[ExpenseAllocation] = mapped_column(
        str_enum(ExpenseAllocation, "expense_allocation")
    )
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"))
    asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    # For CUSTOM allocation: {"device_weights": {"<device_id>": "0.5", ...}}
    allocation_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    reference: Mapped[str | None] = mapped_column(String(128))  # invoice no.
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

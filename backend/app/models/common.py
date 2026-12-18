"""Shared column types, enums and mixins for all models.

Conventions
- Primary keys: BIGINT identity.
- Timestamps: `timestamptz`, always UTC. Accounting days: `date` in the business TZ.
- Money: USD amounts NUMERIC(20,8); coin amounts / rates NUMERIC(38,18); percentages
  NUMERIC(9,6). Never float.
- Enums are VARCHAR + CHECK (not native PG enums) so adding a value is a simple migration.
"""

from __future__ import annotations

import enum
from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, DateTime, Enum, Identity, Numeric, func
from sqlalchemy.orm import Mapped, mapped_column

UsdAmount = Numeric(20, 8)
CoinAmount = Numeric(38, 18)
Rate = Numeric(38, 18)
Percent = Numeric(9, 6)
Hashrate = Numeric(38, 12)


def str_enum(enum_cls: type[enum.Enum], name: str) -> Enum:
    """VARCHAR-backed enum with a named CHECK constraint, storing the enum *values*."""
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        validate_strings=True,
        values_callable=lambda e: [m.value for m in e],
    )


class IdMixin:
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)


class CreatedAtMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class TimestampMixin(CreatedAtMixin):
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


# ---------------------------------------------------------------- domain enums


class Role(enum.StrEnum):
    ADMIN = "admin"  # everything incl. users and settings
    PARTNER_MANAGER = "partner_manager"  # partners, contributions, ownership, withdrawals
    EDITOR = "editor"  # devices, expenses, manual revenue entries
    VIEWER = "viewer"  # read-only


class AssetKind(enum.StrEnum):
    DEVICE = "device"  # a whole rig / ASIC
    GPU_CARD = "gpu_card"  # one card inside a rig
    SHARED_POOL = "shared_pool"  # common capital not tied to one machine


class OwnershipMethod(enum.StrEnum):
    FIXED_PERCENT = "fixed_percent"  # percentages agreed by the partners
    CONTRIBUTION = "contribution"  # derived from actual contributions to the asset


class DeviceType(enum.StrEnum):
    GPU_RIG = "gpu_rig"
    ASIC = "asic"


class DeviceStatus(enum.StrEnum):
    ACTIVE = "active"
    MAINTENANCE = "maintenance"
    OFFLINE = "offline"
    ARCHIVED = "archived"


class OperatingState(enum.StrEnum):
    """State observed on a platform at a point in time (GPU.md §2)."""

    AVAILABLE = "available"
    LISTED = "listed"
    RENTED = "rented"
    RUNNING = "running"  # mining / background job
    STOPPED = "stopped"
    UNKNOWN = "unknown"


class PlatformKind(enum.StrEnum):
    RENTAL = "rental"
    MINING = "mining"
    OTHER = "other"


class PlatformRole(enum.StrEnum):
    RENTAL = "rental"
    MINING = "mining"


class PricePeriodDb(enum.StrEnum):
    HOUR = "hour"
    DAY = "day"


class RevenueStream(enum.StrEnum):
    RENTAL = "rental"
    MINING = "mining"


class RevenueNature(enum.StrEnum):
    ACTUAL = "actual"  # money the platform reports as earned/paid
    ESTIMATE = "estimate"  # derived by us; never distributable


class RevenueSource(enum.StrEnum):
    PLATFORM_REPORTED = "platform_reported"  # pool-credited earnings / platform earnings
    WALLET_PAYOUT = "wallet_payout"  # confirmed payout to wallet
    HASHRATE_ESTIMATE = "hashrate_estimate"
    RENTAL_SNAPSHOT_ESTIMATE = "rental_snapshot_estimate"
    CSV_IMPORT = "csv_import"
    MANUAL_ADJUSTMENT = "manual_adjustment"


class MiningRecognition(enum.StrEnum):
    """Which single source is recognised as mining revenue for a device (GPU.md §5)."""

    PLATFORM_REPORTED = "platform_reported"
    WALLET_PAYOUT = "wallet_payout"
    HASHRATE_ESTIMATE = "hashrate_estimate"
    MANUAL = "manual"


class RentalType(enum.StrEnum):
    ON_DEMAND = "on_demand"
    SPOT = "spot"
    FIXED_USD = "fixed_usd"
    UNKNOWN = "unknown"


class RentalStatus(enum.StrEnum):
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class RentalEvidence(enum.StrEnum):
    PLATFORM_RECORD = "platform_record"  # platform gave start/end explicitly
    OBSERVED = "observed"  # reconstructed from our hourly snapshots
    MANUAL = "manual"


class TelemetrySource(enum.StrEnum):
    AGENT = "agent"  # nvidia-smi agent on the rig
    PLATFORM = "platform"
    MANUAL = "manual"


class ExpenseCategory(enum.StrEnum):
    COOLING = "cooling"
    MAINTENANCE = "maintenance"
    INTERNET = "internet"
    RENT = "rent"
    HARDWARE = "hardware"
    PLATFORM_FEE = "platform_fee"
    OTHER = "other"


class ExpenseAllocation(enum.StrEnum):
    DEVICE_ONLY = "device_only"  # belongs to `device_id`
    EQUAL_PER_DEVICE = "equal_per_device"  # split across active devices
    BY_DEVICE_COST = "by_device_cost"  # weighted by device total cost
    SHARED_POOL = "shared_pool"  # charged to a shared-pool asset's owners
    CUSTOM = "custom"  # explicit weights in allocation_detail


class WithdrawalKind(enum.StrEnum):
    WITHDRAWAL = "withdrawal"  # partner took money out
    DISTRIBUTION_PAID = "distribution_paid"  # profit actually paid to partner
    SETTLEMENT = "settlement"
    ADJUSTMENT = "adjustment"
    # The fixed platform and withdrawal fee kept from a partner's month (the owner, 2026-12-01):
    # it names its month, comes off that month's due and is never a payment to the partner.
    FEE = "fee"


class DistributionNature(enum.StrEnum):
    REALIZED = "realized"  # from actual, recognised revenue: distributable
    ESTIMATED = "estimated"  # projection only


class MaintenanceKind(enum.StrEnum):
    FAILURE = "failure"
    MAINTENANCE = "maintenance"
    CLEANING = "cleaning"
    REPAIR = "repair"
    UPGRADE = "upgrade"


class AlertKind(enum.StrEnum):
    TEMPERATURE_HIGH = "temperature_high"
    HASHRATE_LOW = "hashrate_low"
    DEVICE_OFFLINE = "device_offline"
    MINING_STOPPED = "mining_stopped"
    SYNC_FAILED = "sync_failed"


class AlertSeverity(enum.StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class SyncStatus(enum.StrEnum):
    RUNNING = "running"
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"


class IntegrationStatus(enum.StrEnum):
    NOT_CONFIGURED = "not_configured"
    OK = "ok"
    DEGRADED = "degraded"
    ERROR = "error"


class BackupStatus(enum.StrEnum):
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"


ZERO = Decimal(0)

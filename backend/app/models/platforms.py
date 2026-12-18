"""Platforms, configured integration accounts, device↔platform links, sync runs and
raw/structured snapshots used to trace every number back to its source."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import (
    CreatedAtMixin,
    IdMixin,
    IntegrationStatus,
    OperatingState,
    PlatformKind,
    PlatformRole,
    Rate,
    SyncStatus,
    TimestampMixin,
    str_enum,
)


class Platform(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "platforms"

    code: Mapped[str] = mapped_column(String(32), unique=True)  # clore, kryptex, manual
    name: Mapped[str] = mapped_column(String(64))
    kind: Mapped[PlatformKind] = mapped_column(str_enum(PlatformKind, "platform_kind"))
    website: Mapped[str | None] = mapped_column(String(255))
    is_builtin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class IntegrationAccount(IdMixin, TimestampMixin, Base):
    """One configured connection, e.g. a Clore API key or a Kryptex coin+address.

    `config` holds non-secret settings (coin, address). Secrets (API keys) are either in
    environment variables or stored encrypted in `credentials_encrypted` (Phase 6); never
    returned by the API."""

    __tablename__ = "integration_accounts"
    __table_args__ = (UniqueConstraint("platform_id", "label"),)

    platform_id: Mapped[int] = mapped_column(ForeignKey("platforms.id", ondelete="RESTRICT"))
    label: Mapped[str] = mapped_column(String(128))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    credentials_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    is_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    status: Mapped[IntegrationStatus] = mapped_column(
        str_enum(IntegrationStatus, "integration_status"),
        server_default=IntegrationStatus.NOT_CONFIGURED.value,
    )
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)


class DevicePlatformLink(IdMixin, CreatedAtMixin, Base):
    """Which external object (Clore server, Kryptex worker) is which device, and when."""

    __tablename__ = "device_platform_links"
    __table_args__ = (
        UniqueConstraint("integration_account_id", "external_id", "active_from"),
        CheckConstraint("active_to IS NULL OR active_to >= active_from", name="dates_ordered"),
    )

    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    integration_account_id: Mapped[int] = mapped_column(
        ForeignKey("integration_accounts.id", ondelete="CASCADE")
    )
    role: Mapped[PlatformRole] = mapped_column(str_enum(PlatformRole, "platform_role"))
    external_id: Mapped[str] = mapped_column(String(255))  # Clore server name/id, worker name
    active_from: Mapped[date] = mapped_column(Date)
    active_to: Mapped[date | None] = mapped_column(Date)


class SyncRun(IdMixin, Base):
    __tablename__ = "sync_runs"
    __table_args__ = (
        Index("ix_sync_runs_account_started", "integration_account_id", "started_at"),
    )

    integration_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("integration_accounts.id", ondelete="SET NULL")
    )
    job: Mapped[str] = mapped_column(String(64))  # e.g. "clore.servers", "kryptex.payouts"
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[SyncStatus] = mapped_column(
        str_enum(SyncStatus, "sync_status"), server_default=SyncStatus.RUNNING.value
    )
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    records_fetched: Mapped[int] = mapped_column(Integer, server_default="0")
    records_inserted: Mapped[int] = mapped_column(Integer, server_default="0")
    records_updated: Mapped[int] = mapped_column(Integer, server_default="0")
    records_skipped: Mapped[int] = mapped_column(Integer, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class PlatformSnapshot(Base):
    """Raw API payload as received, so any derived figure can be audited later."""

    __tablename__ = "platform_snapshots"
    __table_args__ = (
        Index("ix_platform_snapshots_account_time", "integration_account_id", "captured_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    sync_run_id: Mapped[int | None] = mapped_column(ForeignKey("sync_runs.id", ondelete="SET NULL"))
    integration_account_id: Mapped[int] = mapped_column(
        ForeignKey("integration_accounts.id", ondelete="CASCADE")
    )
    endpoint: Mapped[str] = mapped_column(String(255))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    http_status: Mapped[int | None] = mapped_column(SmallInteger)
    payload: Mapped[Any] = mapped_column(JSONB)


class DeviceStatusSnapshot(Base):
    """Normalised state of an external server/worker at a capture time (hourly).

    Rental intervals are reconstructed from these when the platform gives no history."""

    __tablename__ = "device_status_snapshots"
    __table_args__ = (
        UniqueConstraint("integration_account_id", "external_id", "captured_at"),
        Index("ix_device_status_snapshots_device_time", "device_id", "captured_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    integration_account_id: Mapped[int] = mapped_column(
        ForeignKey("integration_accounts.id", ondelete="CASCADE")
    )
    external_id: Mapped[str] = mapped_column(String(255))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[OperatingState] = mapped_column(str_enum(OperatingState, "operating_state"))
    online: Mapped[bool | None] = mapped_column(Boolean)
    rented_gpus: Mapped[int | None] = mapped_column(SmallInteger)
    total_gpus: Mapped[int | None] = mapped_column(SmallInteger)
    rental_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # e.g. {"CLORE-Blockchain": "120.5", "bitcoin": "0.0001"} — as reported, per day.
    price_per_day: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    hashrate: Mapped[Decimal | None] = mapped_column(Rate)
    hashrate_unit: Mapped[str | None] = mapped_column(String(16))
    raw_snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("platform_snapshots.id", ondelete="SET NULL")
    )

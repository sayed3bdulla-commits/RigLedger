"""Hardware: GPU catalog, devices, cards, effective-dated device rates, maintenance,
and reference hashrates (with source + date; never presented as guaranteed)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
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
    text,
)
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import (
    CreatedAtMixin,
    DeviceStatus,
    DeviceType,
    Hashrate,
    IdMixin,
    MaintenanceKind,
    MiningRecognition,
    Percent,
    PricePeriodDb,
    Rate,
    TimestampMixin,
    UsdAmount,
    str_enum,
)


class GpuModel(IdMixin, TimestampMixin, Base):
    """Catalog of card models. Specs are reference values (vendor cards vary) and editable."""

    __tablename__ = "gpu_models"
    __table_args__ = (
        UniqueConstraint("manufacturer", "model_name", "vram_gb"),
        CheckConstraint("vram_gb > 0", name="vram_positive"),
        CheckConstraint("reference_power_w IS NULL OR reference_power_w > 0", name="power_pos"),
    )

    manufacturer: Mapped[str] = mapped_column(String(32))  # NVIDIA, AMD...
    series: Mapped[str | None] = mapped_column(String(64))  # "GeForce RTX 40"
    model_name: Mapped[str] = mapped_column(String(64))  # "RTX 4090"
    architecture: Mapped[str | None] = mapped_column(String(32))
    vram_gb: Mapped[int] = mapped_column(SmallInteger)
    memory_type: Mapped[str | None] = mapped_column(String(16))
    reference_power_w: Mapped[int | None] = mapped_column(Integer)
    release_year: Mapped[int | None] = mapped_column(SmallInteger)
    spec_source: Mapped[str | None] = mapped_column(Text)
    spec_as_of: Mapped[date | None] = mapped_column(Date)
    is_builtin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    notes: Mapped[str | None] = mapped_column(Text)


class Device(IdMixin, TimestampMixin, Base):
    __tablename__ = "devices"
    __table_args__ = (
        CheckConstraint("other_components_cost_usd >= 0", name="other_cost_nonneg"),
        CheckConstraint("assembly_cost_usd >= 0", name="assembly_cost_nonneg"),
        CheckConstraint("shipping_customs_cost_usd >= 0", name="shipping_cost_nonneg"),
        CheckConstraint("mining_mode IN ('manual', 'automatic')", name="mining_mode_valid"),
        CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)", name="archived_consistent"
        ),
    )

    name: Mapped[str] = mapped_column(String(128), unique=True)
    device_type: Mapped[DeviceType] = mapped_column(str_enum(DeviceType, "device_type"))
    manufacturer: Mapped[str | None] = mapped_column(String(64))  # for ASICs / prebuilt rigs
    model: Mapped[str | None] = mapped_column(String(128))
    # A graphics machine with no card rows (before cards were tracked) keeps its card here: model
    # in `model`, maker in `manufacturer`, and this edition.
    edition: Mapped[str | None] = mapped_column(String(48))
    status: Mapped[DeviceStatus] = mapped_column(
        str_enum(DeviceStatus, "device_status"), server_default=DeviceStatus.ACTIVE.value
    )
    # Card purchase prices live on device_gpus; these are the rest of the build.
    other_components_cost_usd: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    assembly_cost_usd: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    shipping_customs_cost_usd: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    internal_ip: Mapped[str | None] = mapped_column(INET)
    purchased_on: Mapped[date | None] = mapped_column(Date)
    commissioned_on: Mapped[date | None] = mapped_column(Date)  # start of operation
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Per-device token hash for the optional telemetry agent (Phase 6).
    agent_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    # The owner's choice on the panel; the machine's agent carries it out.
    mining_wanted: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # Automatic mode follows confirmed Clore rental state for linked rental servers.
    mining_mode: Mapped[str] = mapped_column(
        String(16), server_default=text("'manual'"), nullable=False
    )
    notes: Mapped[str | None] = mapped_column(Text)
    # Code enrolment (services/enrolment.py): the code's SHA-256, cleared once it is swapped for
    # the agent token or replaced by a new code. The plain code is shown once and never stored.
    enroll_code_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    # When the current agent token came from a code: "waiting" until a reading arrives after it.
    enrolled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The owner gave no name: the machine's host name replaces the placeholder when it enrols.
    name_from_host: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # An ASIC read on the local network at `internal_ip`: cgminer | iceriver (None: not known yet,
    # both are tried). Set when it is added by its IP (services/asic.py).
    lan_kind: Mapped[str | None] = mapped_column(String(16))
    # Machines enrolled before round 5: what the agent runs on (linux|hiveos|windows) and the
    # miner it pauses and resumes (srbminer|kryptex|none), with its start command. Codes made now
    # set none of them; an agent installed then keeps its own copy.
    agent_os: Mapped[str | None] = mapped_column(String(16))
    miner_kind: Mapped[str | None] = mapped_column(String(16))
    miner_start: Mapped[str | None] = mapped_column(Text)
    # A card split off into its own machine (the owner, 2026-12-09): the computer it sits in, whose
    # agent reports it and whose Clore server rents it with the rest (services/card_machines.py).
    host_device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="SET NULL"), index=True)
    # Its part of a rental of the whole computer, against the others of the computer: set from
    # each card's market price when it is split off.
    rental_weight: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))


class EnrollAttempt(IdMixin, Base):
    """Each try at `POST /api/agent/enroll`, so failures can be limited per client address."""

    __tablename__ = "enroll_attempts"
    # (ip, at) counts one address's recent failures; (at) finds the day-old rows to prune.
    __table_args__ = (
        Index("ix_enroll_attempts_ip_at", "ip", "at"),
        Index("ix_enroll_attempts_at", "at"),
    )

    ip: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ok: Mapped[bool] = mapped_column(Boolean)


class DeviceGpu(IdMixin, CreatedAtMixin, Base):
    """A physical card installed in a device."""

    __tablename__ = "device_gpus"
    __table_args__ = (
        CheckConstraint("purchase_price_usd >= 0", name="price_nonneg"),
        CheckConstraint("removed_on IS NULL OR installed_on IS NULL OR removed_on >= installed_on",
                        name="removed_after_installed"),
        Index("uq_device_gpus_uuid_installed", "uuid", unique=True,
              postgresql_where=text("uuid IS NOT NULL AND removed_on IS NULL")),
    )

    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"))
    gpu_model_id: Mapped[int | None] = mapped_column(ForeignKey("gpu_models.id"))
    slot: Mapped[int | None] = mapped_column(SmallInteger)
    serial_number: Mapped[str | None] = mapped_column(String(64), unique=True)
    purchase_price_usd: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    installed_on: Mapped[date | None] = mapped_column(Date)
    removed_on: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    # What the driver calls this card (nvidia-smi's GPU-... UUID): it stays with the card whichever
    # slot or machine it is in. The slot number shifts when a card is added or taken out.
    uuid: Mapped[str | None] = mapped_column(String(64), index=True)
    pci_bus_id: Mapped[str | None] = mapped_column(String(32))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Its maker, from the PCI subsystem the agent reads (or typed), and its edition ("SUPRIM X"),
    # which the owner types: the card's name is built from them (services/card_names.py).
    brand: Mapped[str | None] = mapped_column(String(32))
    edition: Mapped[str | None] = mapped_column(String(48))


class DeviceRate(IdMixin, CreatedAtMixin, Base):
    """Effective-dated operating parameters of a device. A day is computed with the row
    whose `effective_from` is the latest one <= that day, so history never changes when
    a price, fee or power figure is edited later (GPU.md §16)."""

    __tablename__ = "device_rates"
    __table_args__ = (
        UniqueConstraint("device_id", "effective_from"),
        CheckConstraint("rental_price IS NULL OR rental_price >= 0", name="rental_price_nonneg"),
        CheckConstraint("rental_fee_percent >= 0 AND rental_fee_percent <= 100",
                        name="rental_fee_range"),
        CheckConstraint("mining_fee_percent >= 0 AND mining_fee_percent <= 100",
                        name="mining_fee_range"),
        CheckConstraint(
            "COALESCE(power_w_mining, 0) >= 0 AND COALESCE(power_w_rental, 0) >= 0"
            " AND COALESCE(power_w_idle, 0) >= 0",
            name="power_nonneg",
        ),
        CheckConstraint("target_hashrate IS NULL OR target_hashrate > 0", name="target_pos"),
        CheckConstraint(
            "(target_hashrate IS NULL) = (target_hashrate_unit IS NULL)", name="target_has_unit"
        ),
    )

    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    effective_from: Mapped[date] = mapped_column(Date)

    # Rental settings
    rental_price: Mapped[Decimal | None] = mapped_column(Rate)
    rental_price_currency: Mapped[str | None] = mapped_column(String(16))
    rental_price_period: Mapped[PricePeriodDb | None] = mapped_column(
        str_enum(PricePeriodDb, "price_period")
    )
    rental_fee_percent: Mapped[Decimal] = mapped_column(Percent, server_default="0")

    # Mining settings
    mining_coin: Mapped[str | None] = mapped_column(String(32))
    mining_algorithm: Mapped[str | None] = mapped_column(String(32))
    target_hashrate: Mapped[Decimal | None] = mapped_column(Hashrate)
    target_hashrate_unit: Mapped[str | None] = mapped_column(String(16))
    mining_fee_percent: Mapped[Decimal] = mapped_column(Percent, server_default="0")
    mining_recognition: Mapped[MiningRecognition] = mapped_column(
        str_enum(MiningRecognition, "mining_recognition"),
        server_default=MiningRecognition.PLATFORM_REPORTED.value,
    )
    # Estimated USD per hour used only by the estimate calculator (labelled estimate).
    mining_estimate_usd_per_hour: Mapped[Decimal | None] = mapped_column(Rate)

    # Power (watts) per mode; actual readings from telemetry take precedence.
    power_w_mining: Mapped[int | None] = mapped_column(Integer)
    power_w_rental: Mapped[int | None] = mapped_column(Integer)
    power_w_idle: Mapped[int | None] = mapped_column(Integer)
    # True if platform revenue for this device is already net of electricity (no 2nd deduction).
    revenue_net_of_electricity: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))

    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class MaintenanceLog(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "maintenance_logs"
    __table_args__ = (
        CheckConstraint("downtime_hours IS NULL OR downtime_hours >= 0", name="downtime_nonneg"),
    )

    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kind: Mapped[MaintenanceKind] = mapped_column(str_enum(MaintenanceKind, "maintenance_kind"))
    description: Mapped[str] = mapped_column(Text)
    downtime_hours: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    # Costs are recorded as expenses; this links to the expense row if any.
    expense_id: Mapped[int | None] = mapped_column(ForeignKey("expenses.id", ondelete="SET NULL"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ReferenceHashrate(IdMixin, CreatedAtMixin, Base):
    """Reference hashrate by algorithm/coin/settings, always with its source and date.
    Entered by the user, or seeded by a migration only with a published source (the page it was
    read from) and the date it was read: a typical figure for the model, never a guarantee. The
    mining estimate uses it for a card that has neither an entered nor a measured hashrate."""

    __tablename__ = "reference_hashrates"
    __table_args__ = (
        CheckConstraint("hashrate > 0", name="hashrate_pos"),
        CheckConstraint("power_w IS NULL OR power_w > 0", name="power_pos"),
    )

    gpu_model_id: Mapped[int | None] = mapped_column(ForeignKey("gpu_models.id"))
    algorithm: Mapped[str] = mapped_column(String(32))
    coin: Mapped[str | None] = mapped_column(String(32))
    hashrate: Mapped[Decimal] = mapped_column(Hashrate)
    unit: Mapped[str] = mapped_column(String(16))
    power_w: Mapped[int | None] = mapped_column(Integer)
    settings_note: Mapped[str | None] = mapped_column(Text)  # OC profile, miner software...
    source: Mapped[str] = mapped_column(Text)
    source_date: Mapped[date] = mapped_column(Date)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

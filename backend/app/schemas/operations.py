"""Schemas for devices, catalog, tariffs, expenses, FX and settings (Phase 5a)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.common import (
    DeviceStatus,
    DeviceType,
    ExpenseAllocation,
    ExpenseCategory,
    MaintenanceKind,
    MiningRecognition,
    PricePeriodDb,
)
from app.schemas.types import Dec

Money = Dec  # validated per field below


def usd(default=Decimal(0)):  # noqa: ANN001, ANN201
    """Non-negative USD amount at the column's precision (NUMERIC(20,8))."""
    return Field(default=default, ge=0, max_digits=20, decimal_places=8)
Name = Field(min_length=1, max_length=128)


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- devices


class CardOut(ORM):
    id: int
    gpu_model_id: int | None
    slot: int | None
    serial_number: str | None
    purchase_price_usd: Dec
    installed_on: date | None
    removed_on: date | None
    notes: str | None
    brand: str | None = None
    edition: str | None = None
    # Its one name on every page, and its model (services/card_names.py).
    name: str | None = None
    model: str | None = None


class ReasonIn(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class RateIn(BaseModel):
    effective_from: date
    rental_price: Money | None = Field(default=None, ge=0, max_digits=38, decimal_places=18)
    rental_price_currency: str | None = Field(default=None, max_length=16)
    rental_price_period: PricePeriodDb | None = None
    rental_fee_percent: Money = Field(default=Decimal(0), ge=0, le=100)
    mining_coin: str | None = Field(default=None, max_length=32)
    mining_algorithm: str | None = Field(default=None, max_length=32)
    target_hashrate: Money | None = Field(default=None, gt=0)
    target_hashrate_unit: str | None = Field(default=None, max_length=16)
    mining_fee_percent: Money = Field(default=Decimal(0), ge=0, le=100)
    mining_recognition: MiningRecognition = MiningRecognition.PLATFORM_REPORTED
    mining_estimate_usd_per_hour: Money | None = Field(default=None, ge=0)
    power_w_mining: int | None = Field(default=None, ge=0, le=100_000)
    power_w_rental: int | None = Field(default=None, ge=0, le=100_000)
    power_w_idle: int | None = Field(default=None, ge=0, le=100_000)
    revenue_net_of_electricity: bool = False
    notes: str | None = Field(default=None, max_length=2000)


class RateOut(ORM):
    id: int
    effective_from: date
    rental_price: Dec | None
    rental_price_currency: str | None
    rental_price_period: PricePeriodDb | None
    rental_fee_percent: Dec
    mining_coin: str | None
    mining_algorithm: str | None
    target_hashrate: Dec | None
    target_hashrate_unit: str | None
    mining_fee_percent: Dec
    mining_recognition: MiningRecognition
    mining_estimate_usd_per_hour: Dec | None
    power_w_mining: int | None
    power_w_rental: int | None
    power_w_idle: int | None
    revenue_net_of_electricity: bool
    notes: str | None
    created_at: datetime


class MaintenanceOut(ORM):
    id: int
    occurred_at: datetime
    kind: MaintenanceKind
    description: str
    downtime_hours: Dec | None
    created_at: datetime


class DeviceOut(ORM):
    id: int
    name: str
    device_type: DeviceType
    manufacturer: str | None
    model: str | None
    status: DeviceStatus
    other_components_cost_usd: Dec
    assembly_cost_usd: Dec
    shipping_customs_cost_usd: Dec
    internal_ip: str | None
    purchased_on: date | None
    commissioned_on: date | None
    archived_at: datetime | None
    mining_mode: Literal["manual", "automatic"] = "manual"
    notes: str | None
    total_cost_usd: Dec = Decimal(0)
    cards: list[CardOut] = []
    current_rate: RateOut | None = None
    # "waiting" from an enrolment code until the machine's first reading, then "done".
    enrolment: Literal["waiting", "done"] | None = None
    # Whether the machine holds an agent token (a new install command is only for one without).
    agent_configured: bool = False
    # A card split off into its own machine: the computer whose agent reports it.
    host_device_id: int | None = None
    edition: str | None = None

    @field_validator("internal_ip", mode="before")
    @classmethod
    def _ip_to_str(cls, v: Any) -> str | None:
        return None if v is None else str(v)


# ---------------------------------------------------------------- operations


# A price or amount as entered: in USD or in the install's local currency ("BHD" from an older
# client is the local currency).
EnteredCurrency = Literal["USD", "LOCAL", "BHD"]


def _local(v: str) -> str:
    return "LOCAL" if v == "BHD" else v


class TariffIn(BaseModel):
    """The price per kWh as entered: `amount` in `currency`. An older client sends only
    `usd_per_kwh` (a USD price)."""
    effective_from: date
    kind: Literal["gpu", "asic"] = "gpu"
    amount: Money | None = Field(default=None, ge=0, le=100_000)
    currency: EnteredCurrency = "USD"
    usd_per_kwh: Money | None = Field(default=None, ge=0, le=100)
    notes: str | None = Field(default=None, max_length=2000)

    _currency = field_validator("currency")(_local)


class TariffChangeIn(BaseModel):
    """A price entered wrong, put right where it stands: everything from its date follows."""
    amount: Money | None = Field(default=None, ge=0, le=100_000)
    currency: EnteredCurrency | None = None  # None: the tariff's own
    usd_per_kwh: Money | None = Field(default=None, ge=0, le=100)
    notes: str | None = Field(default=None, max_length=2000)

    _currency = field_validator("currency")(lambda v: None if v is None else _local(v))


class TariffOut(ORM):
    id: int
    kind: str
    effective_from: date
    amount: Dec
    currency: str
    usd_per_kwh: Dec  # at the rate of its first day (a local price moves with the rate)
    notes: str | None
    created_at: datetime


class ExpenseIn(BaseModel):
    incurred_on: date
    category: ExpenseCategory
    description: str = Field(min_length=1, max_length=2000)
    # As entered: `amount` in `currency`; an older client sends only `amount_usd`.
    amount: Money | None = Field(default=None, gt=0, max_digits=20, decimal_places=8)
    currency: EnteredCurrency = "USD"
    amount_usd: Money | None = Field(default=None, gt=0, max_digits=20, decimal_places=8)
    allocation: ExpenseAllocation
    device_id: int | None = None
    asset_id: int | None = None
    allocation_detail: dict[str, Any] | None = None
    reference: str | None = Field(default=None, max_length=128)

    _currency = field_validator("currency")(_local)


class ExpenseOut(ORM):
    id: int
    incurred_on: date
    category: ExpenseCategory
    description: str
    amount: Dec
    currency: str
    amount_usd: Dec
    allocation: ExpenseAllocation
    device_id: int | None
    asset_id: int | None
    allocation_detail: dict[str, Any] | None
    reference: str | None
    voided_at: datetime | None
    void_reason: str | None
    created_at: datetime


class FxRateIn(BaseModel):
    base: str = Field(min_length=2, max_length=32)
    quote: str = Field(default="USD", min_length=2, max_length=32)
    rate: Money = Field(gt=0)
    as_of: datetime


class FxRateOut(ORM):
    id: int
    base: str
    quote: str
    rate: Dec
    as_of: datetime
    source: str


class SettingIn(BaseModel):
    value: Any
    reason: str | None = Field(default=None, max_length=2000)
    effective_from: datetime | None = None


class SettingVersionOut(ORM):
    key: str
    value: Any
    effective_from: datetime
    reason: str | None
    created_at: datetime

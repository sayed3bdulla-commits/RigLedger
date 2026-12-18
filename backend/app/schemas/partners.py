"""Request/response models for partners & accounting. Money is Decimal end to end and
serialised as a JSON string, so no float rounding happens on the way to the browser."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.common import AssetKind, OwnershipMethod, WithdrawalKind
from app.schemas.types import Dec


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PartnerIn(BaseModel):
    code: str = Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")
    name: str = Field(min_length=1, max_length=128)
    notes: str | None = Field(default=None, max_length=2000)


class PartnerUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=128)
    notes: str | None = Field(default=None, max_length=2000)
    is_active: bool | None = None


class PartnerOut(ORM):
    id: int
    code: str
    name: str
    notes: str | None
    is_active: bool


class AssetIn(BaseModel):
    kind: AssetKind
    name: str = Field(min_length=1, max_length=128)
    ownership_method: OwnershipMethod
    device_id: int | None = None
    device_gpu_id: int | None = None
    notes: str | None = Field(default=None, max_length=2000)


class ShareOut(ORM):
    partner_id: int
    percent: Dec


class AssetOut(ORM):
    id: int
    kind: AssetKind
    name: str
    ownership_method: OwnershipMethod
    device_id: int | None
    device_gpu_id: int | None
    archived_at: datetime | None
    current_shares: list[ShareOut] = []
    current_since: date | None = None


class ContributionIn(BaseModel):
    partner_id: int
    asset_id: int
    amount_usd: Dec = Field(max_digits=20, decimal_places=8)
    contributed_on: date
    description: str | None = Field(default=None, max_length=2000)
    corrects_id: int | None = None


class ContributionOut(ORM):
    id: int
    partner_id: int
    asset_id: int
    amount_usd: Dec
    contributed_on: date
    description: str | None
    corrects_id: int | None
    created_at: datetime


class OwnershipIn(BaseModel):
    effective_from: date
    method: OwnershipMethod
    # Required for fixed_percent; ignored for contribution (computed from contributions).
    shares: dict[int, Dec] | None = None
    reason: str | None = Field(default=None, max_length=2000)


class OwnershipVersionOut(BaseModel):
    effective_from: date
    method: OwnershipMethod
    reason: str | None
    shares: list[ShareOut]


class ContributionPreviewOut(BaseModel):
    as_of: date
    totals: dict[int, Dec]
    percentages: dict[int, Dec]  # exact, before storage rounding


class TransactionIn(BaseModel):
    partner_id: int
    project_id: int | None = None
    kind: WithdrawalKind
    amount_usd: Dec = Field(max_digits=20, decimal_places=8)
    occurred_on: date
    reference: str | None = Field(default=None, max_length=128)
    notes: str | None = Field(default=None, max_length=2000)


class SettleIn(BaseModel):
    kind: Literal["gpu", "asic"]
    occurred_on: date
    amount_usd: Dec | None = Field(default=None, gt=0, max_digits=20, decimal_places=8)


class ElectricityPaymentIn(BaseModel):
    project_id: int
    paid_on: date
    amount_usd: Dec | None = Field(default=None, gt=0, max_digits=20, decimal_places=8)
    reference: str | None = Field(default=None, max_length=128)


class VoidIn(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class TransactionOut(ORM):
    id: int
    partner_id: int
    project_id: int | None
    kind: WithdrawalKind
    amount_usd: Dec
    occurred_on: date
    reference: str | None
    notes: str | None
    voided_at: datetime | None
    void_reason: str | None
    due_month: date | None = None  # a month's «تم الدفع»: the month paid


class BalanceOut(BaseModel):
    partner_id: int
    code: str
    name: str
    is_active: bool
    contributed_usd: Dec
    revenue_usd: Dec
    fees_usd: Dec
    electricity_usd: Dec
    expenses_usd: Dec
    net_realized_usd: Dec
    net_estimated_usd: Dec
    paid_out_usd: Dec
    price_diff_usd: Dec
    balance_usd: Dec


class RecomputeIn(BaseModel):
    start: date = Field(alias="from")
    end: date = Field(alias="to")


class RecomputeOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    start: date = Field(serialization_alias="from")
    end: date = Field(serialization_alias="to")
    days: int
    device_days: int
    unallocated: list[dict[str, Any]]
    flags: dict[str, int]


class DailyPnlOut(ORM):
    device_id: int
    day: date
    rental_hours: Dec
    mining_hours: Dec
    downtime_hours: Dec
    rental_revenue_actual: Dec
    rental_revenue_estimate: Dec
    mining_recognition: str
    mining_revenue_actual: Dec
    mining_revenue_estimate: Dec
    mining_revenue_unconfirmed: Dec
    mining_payouts_received: Dec
    fees: Dec
    fees_estimate: Dec
    energy_kwh_measured: Dec
    energy_kwh_estimated: Dec
    electricity_cost: Dec
    electricity_already_netted: bool
    other_expenses: Dec
    net_profit_actual: Dec
    net_profit_estimate: Dec
    is_final: bool
    inputs: dict[str, Any]
    computed_at: datetime


class AllocationOut(ORM):
    day: date
    asset_id: int
    partner_id: int
    nature: str
    percent: Dec
    revenue_usd: Dec
    fees_usd: Dec
    electricity_usd: Dec
    expenses_usd: Dec
    net_usd: Dec


class DeviceBriefOut(ORM):
    id: int
    name: str
    device_type: str
    status: str

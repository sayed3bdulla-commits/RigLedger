"""Request/response models for partners & accounting. Money is Decimal end to end and
serialised as a JSON string, so no float rounding happens on the way to the browser."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.common import AssetKind, OwnershipMethod, WithdrawalKind
from app.schemas.types import Dec


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PartnerOut(ORM):
    id: int
    code: str
    name: str
    notes: str | None
    is_active: bool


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

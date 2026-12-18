"""Salad (salad.md): the owner's lifetime-earnings entries and the public demand monitor's history.

A Salad machine itself is a `DevicePlatformLink` (role rental) on the Salad integration account;
the money its entries bring is ordinary `revenue_records` (services/salad.py)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import CreatedAtMixin, IdMixin, Rate, UsdAmount


class SaladEntry(IdMixin, CreatedAtMixin, Base):
    """Salad's «إجمالي الأرباح» (lifetime earnings, USD) as the owner read it at `at`, for the whole
    account (`device_id` empty) or for one Salad machine. What was earned between two entries of
    the same scope is the difference. Voided with a reason, never deleted."""

    __tablename__ = "salad_entries"
    __table_args__ = (
        CheckConstraint("lifetime_usd >= 0", name="lifetime_nonneg"),
        CheckConstraint("(voided_at IS NULL) = (void_reason IS NULL)", name="void_has_reason"),
        Index("ix_salad_entries_device_at", "device_id", "at"),
    )

    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"))
    lifetime_usd: Mapped[Decimal] = mapped_column(UsdAmount)
    # Only on the first entry of its scope: the whole figure is spread from this day.
    start_day: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(Text)


class SaladDemandSample(IdMixin, Base):
    """One GPU class of one reading of Salad's public demand monitor, as it was sent
    (utilization may pass 100; rates are USD an hour). Kept 400 days."""

    __tablename__ = "salad_demand_samples"
    __table_args__ = (
        UniqueConstraint("taken_at", "name"),
        Index("ix_salad_demand_samples_name_taken", "name", "taken_at"),
    )

    taken_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    name: Mapped[str] = mapped_column(String(128))
    display_name: Mapped[str | None] = mapped_column(String(128))
    tier: Mapped[str | None] = mapped_column(String(16))
    tier_name: Mapped[str | None] = mapped_column(String(32))
    utilization_pct: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    avg_rate: Mapped[Decimal | None] = mapped_column(Rate)
    top25_rate: Mapped[Decimal | None] = mapped_column(Rate)
    min_rate: Mapped[Decimal | None] = mapped_column(Rate)
    max_rate: Mapped[Decimal | None] = mapped_column(Rate)
    ram_gb: Mapped[int | None] = mapped_column(SmallInteger)
    variant_names: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))

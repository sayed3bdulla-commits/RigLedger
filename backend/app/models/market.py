"""What the GPU rental marketplaces asked for each card, read hourly (services/market.py)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import IdMixin

HourPrice = Numeric(14, 6)  # USD per card per hour


class MarketSample(IdMixin, Base):
    """One card on one marketplace at one reading: how many offers, how many rented, and the
    spread of prices per card-hour. `rented_gpus` is empty where the platform doesn't say."""

    __tablename__ = "market_samples"
    __table_args__ = (
        UniqueConstraint("platform", "card", "captured_at"),
        CheckConstraint("offers >= 0 AND gpus >= 0", name="counts_nonneg"),
        CheckConstraint("rented_gpus IS NULL OR rented_gpus <= gpus", name="rented_within"),
        Index("ix_market_samples_card_time", "card", "captured_at"),
    )

    platform: Mapped[str] = mapped_column(String(16))
    card: Mapped[str] = mapped_column(String(32))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    offers: Mapped[int] = mapped_column(Integer)
    gpus: Mapped[int] = mapped_column(Integer)
    rented_gpus: Mapped[int | None] = mapped_column(Integer)
    price_min: Mapped[Decimal | None] = mapped_column(HourPrice)
    price_p25: Mapped[Decimal | None] = mapped_column(HourPrice)
    price_median: Mapped[Decimal | None] = mapped_column(HourPrice)
    price_p75: Mapped[Decimal | None] = mapped_column(HourPrice)
    price_max: Mapped[Decimal | None] = mapped_column(HourPrice)
    price_avg: Mapped[Decimal | None] = mapped_column(HourPrice)
    rented_median: Mapped[Decimal | None] = mapped_column(HourPrice)
    host_median: Mapped[Decimal | None] = mapped_column(HourPrice)  # what the host gets, if said
    capped: Mapped[bool] = mapped_column(Boolean, default=False)  # the platform sent its maximum
    extra: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class MarketCardPrice(Base):
    """What the owner says a card costs to buy, in place of NVIDIA's launch price."""

    __tablename__ = "market_card_prices"
    __table_args__ = (CheckConstraint("usd > 0", name="usd_positive"),)

    card: Mapped[str] = mapped_column(String(32), primary_key=True)
    usd: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

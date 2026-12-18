"""Computed accounting results and partner money movements.

`daily_device_pnl` and `partner_allocations` are *derived* tables written by the
accounting engine (Phase 4). Each row keeps the inputs it was computed from (`inputs`)
so any day can be drilled into and re-explained (GPU.md §10).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import (
    CoinAmount,
    CreatedAtMixin,
    DistributionNature,
    IdMixin,
    MiningRecognition,
    Percent,
    UsdAmount,
    WithdrawalKind,
    str_enum,
)

Hours = Numeric(10, 4)
Kwh = Numeric(14, 4)


class DailyDevicePnl(IdMixin, Base):
    """Per device, per accounting day. All money in USD.

    Revenue columns are GROSS (before platform fees) and split by nature. The owner counts mining
    the pool has credited but not confirmed yet, since it arrives anyway; it keeps its own column so
    it can be marked, and shrinks as the confirmed reward for the same day comes in:
      mining_revenue_unconfirmed = mining_revenue_estimate - mining_revenue_actual, at least 0
      net_profit_actual   = rental_revenue_actual + mining_revenue_actual
                            + mining_revenue_unconfirmed
                            - fees - electricity_cost - other_expenses
      net_profit_estimate = rental_revenue_estimate + mining_revenue_estimate
                            - fees_estimate - electricity_cost - other_expenses
    Electricity and expenses are real costs and are deducted in both.
    """

    __tablename__ = "daily_device_pnl"
    __table_args__ = (
        UniqueConstraint("device_id", "day"),
        CheckConstraint(
            "rental_hours >= 0 AND mining_hours >= 0 AND downtime_hours >= 0", name="hours_nonneg"
        ),
        CheckConstraint("rental_hours + mining_hours + downtime_hours <= 25.0001",
                        name="hours_fit_in_day"),  # 25 h on DST-change days
        CheckConstraint("energy_kwh_measured >= 0 AND energy_kwh_estimated >= 0",
                        name="energy_nonneg"),
        Index("ix_daily_device_pnl_day", "day"),
    )

    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"))
    day: Mapped[date] = mapped_column(Date)

    rental_hours: Mapped[Decimal] = mapped_column(Hours, server_default="0")
    mining_hours: Mapped[Decimal] = mapped_column(Hours, server_default="0")
    downtime_hours: Mapped[Decimal] = mapped_column(Hours, server_default="0")

    rental_revenue_actual: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    rental_revenue_estimate: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    mining_recognition: Mapped[MiningRecognition] = mapped_column(
        str_enum(MiningRecognition, "mining_recognition")
    )
    mining_revenue_actual: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    mining_revenue_estimate: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    mining_revenue_unconfirmed: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    # Shown for reconciliation; NOT added to revenue unless recognition = wallet_payout.
    mining_payouts_received: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")

    fees: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    fees_estimate: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    energy_kwh_measured: Mapped[Decimal] = mapped_column(Kwh, server_default="0")
    energy_kwh_estimated: Mapped[Decimal] = mapped_column(Kwh, server_default="0")
    electricity_cost: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    electricity_already_netted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    other_expenses: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")

    net_profit_actual: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    net_profit_estimate: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")

    is_final: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # What the day's income is worth now (services/coin_value.py): its coins at today's price, or
    # what they were sold for. The stored columns keep the book, the dollars on arrival; the
    # screens show these.
    @property
    def coin_delta(self) -> Any:
        from app.services import coin_value  # services import the models

        return coin_value.row_delta(self)

    @property
    def rental_value(self) -> Decimal:
        return self.rental_revenue_actual + self.coin_delta.rental

    @property
    def mining_value(self) -> Decimal:
        return self.mining_revenue_actual + self.coin_delta.mining

    @property
    def net_value(self) -> Decimal:
        return self.net_profit_actual + self.coin_delta.total

    @property
    def net_estimate_value(self) -> Decimal:
        return self.net_profit_estimate + self.coin_delta.total

    @property
    def mining_estimate_hashrate(self) -> Decimal:
        """The part of `mining_revenue_unconfirmed` estimated from a hashrate on a day booked
        before round 5 (accounting._kept_estimate), from the day's inputs; 0 when there is none."""
        entry = (self.inputs or {}).get("mining_estimate_from_hashrate") or {}
        usd = entry.get("usd")
        return Decimal(usd) if usd else Decimal(0)


class PartnerAllocation(IdMixin, Base):
    """A partner's share of one asset's result for one day."""

    __tablename__ = "partner_allocations"
    __table_args__ = (
        UniqueConstraint("day", "asset_id", "partner_id", "nature"),
        CheckConstraint("percent >= 0 AND percent <= 100", name="percent_range"),
        Index("ix_partner_allocations_partner_day", "partner_id", "day"),
    )

    day: Mapped[date] = mapped_column(Date)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id", ondelete="RESTRICT"))
    ownership_share_id: Mapped[int | None] = mapped_column(ForeignKey("ownership_shares.id"))
    nature: Mapped[DistributionNature] = mapped_column(
        str_enum(DistributionNature, "distribution_nature")
    )
    percent: Mapped[Decimal] = mapped_column(Percent)
    revenue_usd: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    fees_usd: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    electricity_usd: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    expenses_usd: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    net_usd: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    # Their part of the electricity at the panel's tariff, kept only on a realized row where their
    # own price (partner_electricity_prices) replaced it: the card's "difference from the tariff".
    electricity_tariff_usd: Mapped[Decimal | None] = mapped_column(UsdAmount)
    # Their part of a real electricity bill's gap (`ElectricityBill`), on the realized row of the
    # project's pool asset on the bill's last day. Already inside `electricity_usd` and `net_usd`.
    electricity_bill_usd: Mapped[Decimal] = mapped_column(UsdAmount, server_default="0")
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PartnerTransaction(IdMixin, CreatedAtMixin, Base):
    """Withdrawals, paid distributions, settlements, adjustments. Voided, never deleted.

    Sign convention: positive = money paid out to the partner (reduces balance owed);
    adjustments may be negative (increase balance owed)."""

    __tablename__ = "partner_transactions"
    __table_args__ = (
        CheckConstraint("amount_usd <> 0", name="amount_nonzero"),
        CheckConstraint("amount_usd > 0 OR kind = 'adjustment'", name="negative_only_adjustment"),
        CheckConstraint("(voided_at IS NULL) = (void_reason IS NULL)", name="void_has_reason"),
        Index("ix_partner_transactions_partner_date", "partner_id", "occurred_on"),
        CheckConstraint("month_due_usd IS NULL OR due_month IS NOT NULL",
                        name="month_due_has_month"),
    )

    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id", ondelete="RESTRICT"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    kind: Mapped[WithdrawalKind] = mapped_column(str_enum(WithdrawalKind, "withdrawal_kind"))
    amount_usd: Mapped[Decimal] = mapped_column(UsdAmount)
    occurred_on: Mapped[date] = mapped_column(Date)
    reference: Mapped[str | None] = mapped_column(String(128))
    notes: Mapped[str | None] = mapped_column(Text)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # A payment of a month (app/services/dues.py): the month (its 1st). `month_due_usd` only on
    # the press that closes the month: its whole due when it was paid, the same on every row of
    # the press. A part of the due, or a withdrawal before the due date, names the month without
    # it. Both None for any other payment.
    due_month: Mapped[date | None] = mapped_column(Date)
    month_due_usd: Mapped[Decimal | None] = mapped_column(UsdAmount)
    # On a press that settles coins (a month's «تم الدفع», or «تم الدفع» for everything owed): the
    # coin prices it was paid at and the last coin sale counted, {"prices": {coin: price},
    # "sale": id}, so what it paid keeps its coins' worth of that moment (services/coin_value.py).
    # {"before": true} on such a press made before 2026-12-15; None on any other payment.
    month_prices: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class WalletSale(IdMixin, CreatedAtMixin, Base):
    """What the owner got for money taken out of the Clore wallet. Voided, never deleted."""

    __tablename__ = "wallet_sales"
    __table_args__ = (
        CheckConstraint("amount > 0 AND usd_amount > 0", name="amount_positive"),
        CheckConstraint("(voided_at IS NULL) = (void_reason IS NULL)", name="void_has_reason"),
    )

    sold_on: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(UsdAmount)  # as entered, in `currency`
    currency: Mapped[str] = mapped_column(String(8))
    usd_amount: Mapped[Decimal] = mapped_column(UsdAmount)
    market_usd: Mapped[Decimal] = mapped_column(UsdAmount)  # at the prices of that moment
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Counted by the panel when the coins left the wallet, at the market price of `left_at`, until
    # the owner enters what they really brought (wallet_sales.auto_record / set_amount).
    auto: Mapped[bool] = mapped_column(Boolean, server_default=false(), default=False)
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A sale of one coin by number (coins held outside the wallet: Pearl, BCH).
    coin: Mapped[str | None] = mapped_column(String(16))
    units: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    # Entered before coins followed their price (2026-12-15): its coins count at their book and
    # what it brought above that stays on the month it was entered (services/coin_value.py).
    old_rule: Mapped[bool] = mapped_column(Boolean, server_default=false(), default=False)


class WalletSalePart(IdMixin, Base):
    """One partner's part of a sale in one coin, fixed when it was entered. No partner: a part
    nobody owned."""

    __tablename__ = "wallet_sale_parts"

    sale_id: Mapped[int] = mapped_column(
        ForeignKey("wallet_sales.id", ondelete="CASCADE"), index=True
    )
    partner_id: Mapped[int | None] = mapped_column(ForeignKey("partners.id", ondelete="RESTRICT"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    currency: Mapped[str] = mapped_column(String(16))
    units: Mapped[Decimal] = mapped_column(CoinAmount)
    book_usd: Mapped[Decimal] = mapped_column(UsdAmount)
    proceeds_usd: Mapped[Decimal] = mapped_column(UsdAmount)


class ElectricityPayment(IdMixin, CreatedAtMixin, Base):
    """A project's electricity bill being paid. The cost is already taken off profit day by day, so
    this only says how much of it is settled. Voided, never deleted."""

    __tablename__ = "electricity_payments"
    __table_args__ = (
        CheckConstraint("amount_usd > 0", name="amount_positive"),
        CheckConstraint("(voided_at IS NULL) = (void_reason IS NULL)", name="void_has_reason"),
    )

    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    amount_usd: Mapped[Decimal] = mapped_column(UsdAmount)
    paid_on: Mapped[date] = mapped_column(Date)
    reference: Mapped[str | None] = mapped_column(String(128))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ElectricityBill(IdMixin, CreatedAtMixin, Base):
    """A project's real electricity bill for a period (the owner's rule of 2026-11-27). The gap
    between it and the panel's figure for the period is charged (or, when lower, credited) to the
    partners it names, by their share of the project, on the period's last day. Two bills of one
    project never overlap. Voided, never deleted."""

    __tablename__ = "electricity_bills"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("amount_usd > 0", name="amount_usd_positive"),
        CheckConstraint("currency IN ('USD', 'BHD')", name="currency_known"),
        CheckConstraint("period_end >= period_start", name="period_order"),
        CheckConstraint("(voided_at IS NULL) = (void_reason IS NULL)", name="void_has_reason"),
        Index("ix_electricity_bills_project_period", "project_id", "period_end"),
    )

    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(UsdAmount)  # as entered, in `currency`
    currency: Mapped[str] = mapped_column(String(3))
    # In USD at the stored BHD rate at the end of the period's last day, fixed when entered.
    amount_usd: Mapped[Decimal] = mapped_column(UsdAmount)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ElectricityBillPartner(IdMixin, Base):
    """A partner a bill's gap is split across, with their share of the project when it was
    entered; the gap goes by these shares renormalised among the bill's partners."""

    __tablename__ = "electricity_bill_partners"
    __table_args__ = (
        UniqueConstraint("bill_id", "partner_id"),
        CheckConstraint("percent >= 0 AND percent <= 100", name="percent_range"),
    )

    bill_id: Mapped[int] = mapped_column(ForeignKey("electricity_bills.id", ondelete="CASCADE"))
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id", ondelete="RESTRICT"))
    percent: Mapped[Decimal] = mapped_column(Percent)


class PartnerInvoice(IdMixin, CreatedAtMixin, Base):
    """A partner's invoice as it was issued (the owner's request of 2026-11-28): `data` keeps every
    figure shown, so the invoice never changes afterwards and is never lost. The period is
    [period_start, period_end) — from a 1st to the next 1st by default. One is saved by itself when
    a month is paid (`payment_reference`: that press); undoing that payment voids it. Voided, never
    deleted."""

    __tablename__ = "partner_invoices"
    __table_args__ = (
        CheckConstraint("period_end > period_start", name="period_order"),
        CheckConstraint("kind IN ('gpu', 'asic')", name="kind_known"),
        CheckConstraint("(voided_at IS NULL) = (void_reason IS NULL)", name="void_has_reason"),
        UniqueConstraint("number"),
        Index("ix_partner_invoices_partner_period", "partner_id", "period_start"),
    )

    kind: Mapped[str] = mapped_column(String(8))
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id", ondelete="RESTRICT"))
    number: Mapped[str] = mapped_column(String(40))
    month: Mapped[str | None] = mapped_column(String(7))  # the due month it covers, "YYYY-MM"
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)  # the day after the last one counted
    issued_on: Mapped[date] = mapped_column(Date)
    payment_reference: Mapped[str | None] = mapped_column(String(128))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class InvoiceNote(IdMixin, CreatedAtMixin, Base):
    """The owner's note on a partner's invoice for a month, with pictures (the owner, 2026-12-15:
    «زر ارفاق صورة وملاحظة… ليش مثلا العائد قل»): why the figures are what they are. One per side,
    partner and month; shown on that month's invoice, saved or not, and in its PDF."""

    __tablename__ = "invoice_notes"
    __table_args__ = (
        CheckConstraint("kind IN ('gpu', 'asic')", name="kind_known"),
        UniqueConstraint("kind", "partner_id", "month"),
    )

    kind: Mapped[str] = mapped_column(String(8))
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id", ondelete="RESTRICT"))
    month: Mapped[str] = mapped_column(String(7))  # "YYYY-MM", as the invoice's data says
    text: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=func.now())
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class InvoiceNoteImage(IdMixin, CreatedAtMixin, Base):
    """A picture on an invoice note, kept small: WebP of at most 1600 px a side, with a thumbnail
    for the page. Deleted with its note, or all at once from Settings."""

    __tablename__ = "invoice_note_images"

    note_id: Mapped[int] = mapped_column(ForeignKey("invoice_notes.id", ondelete="CASCADE"),
                                         index=True)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    image: Mapped[bytes] = mapped_column(LargeBinary)
    thumb: Mapped[bytes] = mapped_column(LargeBinary)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

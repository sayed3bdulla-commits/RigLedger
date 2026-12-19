"""Daily per-device P&L: what each machine earned, spent on power and expenses, each day.

For one accounting day and device:
- Rental hours: union of the device's rental intervals clipped to the day (overlapping or
  re-reported rentals are counted once; open rentals only up to "now").
- Mining / downtime hours: observed from hourly status snapshots (state running /
  stopped or offline). Nothing observed -> 0 hours plus a flag, never a guess.
- Revenue: every non-superseded revenue record overlapping the day is pro-rated by the
  overlap and valued in USD (stored USD value, or the FX rate in force at period end).
  Actual and estimate are kept in separate columns. Mining revenue is recognised from ONE
  source only (device_rates.mining_recognition); other actual mining records are listed
  in `inputs.not_recognized` for reconciliation. Wallet payouts are shown separately.
- Electricity: measured from telemetry where samples exist; for observed rental/mining
  time not covered by samples, rated watts x hours (labelled estimated). Not deducted when
  the device's platform revenue is already net of electricity.
- Estimated mining from a hashrate: none any more (round 5, the owner: "it never works"). A day
  that was booked with one before keeps it as it was (inputs.mining_estimate_from_hashrate, its
  dollars in mining_revenue_estimate); it can only shrink, when hours turn out rented, or be
  replaced by the pool's real reward for the day. Its hours overlap mining_hours and are never
  added to them; its working hours outside RUNNING are taken out of downtime.
- Salad (services/salad.py): on a Salad machine's days its busy hours (its own readings) are rental
  hours; Salad's records count on that machine only, never shared by `rental_share`.
- Expenses: that day's expenses allocated by their rule (device_only / equal_per_device /
  by_device_cost / custom). shared_pool expenses go to the pool asset (distribution.py). A machine
  named by an expense on a day it isn't in service (archived, not commissioned yet) still pays it:
  it gets that day's row; the side-wide splits count only the machines in service.
The result is upserted on (device_id, day), so recomputing is idempotent.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.energy import electricity_cost, energy_kwh
from app.core.money import ZERO, allocate, divide, fixed
from app.core.timeutil import (
    accounting_day_bounds,
    accounting_day_of,
    clip_intervals,
    ensure_aware,
    hours_between,
    merge_intervals,
    subtract_intervals,
    utcnow,
)
from app.models import (
    AppSetting,
    DailyDevicePnl,
    Device,
    DeviceStatusSnapshot,
    Expense,
    FxRate,
    Rental,
    RevenueRecord,
    TelemetryReading,
)
from app.models.common import (
    DeviceType,
    ExpenseAllocation,
    MiningRecognition,
    OperatingState,
    RentalStatus,
    RevenueNature,
    RevenueSource,
    RevenueStream,
)
from app.services import busy
from app.services import devices as devices_service
from app.services import settings as cfg_service
from app.services.settings import AccountingConfig

STORE_QUANTUM = Decimal("0.00000001")  # NUMERIC(20,8)
# Where a day booked before round 5 keeps its mining estimated from a hashrate (_kept_estimate).
HASHRATE_ESTIMATE_KEY = "mining_estimate_from_hashrate"
SNAPSHOT_MAX_GAP = timedelta(hours=2)  # a snapshot speaks for at most this long
SNAPSHOT_DEFAULT_SPAN = timedelta(hours=1)  # span of the last/isolated snapshot
TELEMETRY_MAX_GAP = timedelta(minutes=10)  # a longer gap means the agent was not reporting
TELEMETRY_DEFAULT_SPAN = timedelta(minutes=1)  # isolated sample (agent default interval)
TYPICAL_WATTS_WINDOW = timedelta(days=30)

RECOGNISED_MINING_SOURCE = {
    MiningRecognition.PLATFORM_REPORTED: {
        # What was entered by hand stays income when a machine later gets a pool to read. The form
        # closes for a machine with a pool, so the two can't cover the same days.
        RevenueSource.PLATFORM_REPORTED, RevenueSource.CSV_IMPORT, RevenueSource.MANUAL_ADJUSTMENT,
    },
    MiningRecognition.WALLET_PAYOUT: {RevenueSource.WALLET_PAYOUT},
    MiningRecognition.HASHRATE_ESTIMATE: set(),  # nothing actual; estimates only
    MiningRecognition.MANUAL: {RevenueSource.MANUAL_ADJUSTMENT},
}
# Salad's records (services/salad.py) are its machine's own: its readings earned them, so they are
# never shared with a computer's split-off machines by `rental_share`.
SALAD_ACTUAL = "salad:"
SALAD_ESTIMATE = "salad-est:"


def _q(value: Decimal) -> Decimal:
    return value.quantize(STORE_QUANTUM, rounding=ROUND_HALF_EVEN)


def business_day(db: Session, at: datetime) -> date:
    """The accounting day `at` falls in: the owner's calendar, not UTC's."""
    config = cfg_service.accounting_config(db, at)
    return accounting_day_of(at, config.timezone, config.day_start_hour)


def day_reader(db: Session) -> Callable[[datetime], date]:
    """`business_day` for many moments: reads the timezone and day-start versions once, so a
    long list of wallet credits costs two queries instead of four each."""
    versions = {
        key: [(r.effective_from, r.value) for r in db.scalars(
            select(AppSetting).where(AppSetting.key == key).order_by(AppSetting.effective_from))]
        for key in ("timezone", "accounting_day_start_hour")
    }

    def value_at(key: str, at: datetime) -> Any:
        found = [v for since, v in versions[key] if since <= at]
        if not found:
            raise KeyError(f"setting {key!r} has no value at {at.isoformat()}")
        return found[-1]

    def day_of(at: datetime) -> date:
        at = ensure_aware(at)
        return accounting_day_of(at, value_at("timezone", at),
                                 int(value_at("accounting_day_start_hour", at)))

    return day_of


def business_today(db: Session) -> date:
    return business_day(db, utcnow())


def _hours(intervals: list[tuple[datetime, datetime]]) -> Decimal:
    return sum((hours_between(s, e) for s, e in merge_intervals(intervals)), ZERO)


def intersect_intervals(a: list[tuple[datetime, datetime]], b: list[tuple[datetime, datetime]]
                        ) -> list[tuple[datetime, datetime]]:
    """The time in both `a` and `b`."""
    return subtract_intervals(merge_intervals(a), subtract_intervals(merge_intervals(a), b))


@dataclass
class DayContext:
    day: date
    start: datetime
    end: datetime
    now: datetime
    config: AccountingConfig
    expense_shares: dict[int, Decimal] = field(default_factory=dict)  # device_id -> USD
    expense_trace: dict[int, list[dict[str, Any]]] = field(default_factory=dict)


# ---------------------------------------------------------------- devices & expenses


def devices_active_on(db: Session, day: date, start: datetime) -> list[Device]:
    """Devices in service on `day`: commissioned (or undated) and not archived before it."""
    return list(db.scalars(
        select(Device).where(
            or_(Device.commissioned_on.is_(None), Device.commissioned_on <= day),
            or_(Device.archived_at.is_(None), Device.archived_at > start),
        ).order_by(Device.id)
    ))


def device_total_cost(db: Session, device: Device) -> Decimal:
    return devices_service.total_cost(db, device)  # installed cards + rest of the build


def allocate_expenses(db: Session, day: date, devices: list[Device]
                      ) -> tuple[dict[int, Decimal], dict[int, list[dict[str, Any]]]]:
    shares: dict[int, Decimal] = defaultdict(lambda: ZERO)
    trace: dict[int, list[dict[str, Any]]] = defaultdict(list)
    expenses = db.scalars(select(Expense).where(
        Expense.incurred_on == day, Expense.voided_at.is_(None),
        Expense.allocation != ExpenseAllocation.SHARED_POOL)).all()
    for exp in expenses:
        # A bill split between devices stays on its own side of the panel.
        wanted = (
            DeviceType.ASIC
            if (exp.allocation_detail or {}).get("kind") == "asic"
            else DeviceType.GPU_RIG
        )
        same_side = [d for d in devices if d.device_type is wanted]
        if exp.allocation is ExpenseAllocation.DEVICE_ONLY:
            weights = {exp.device_id: Decimal(1)}
        elif exp.allocation is ExpenseAllocation.EQUAL_PER_DEVICE:
            weights = {d.id: Decimal(1) for d in same_side}
        elif exp.allocation is ExpenseAllocation.BY_DEVICE_COST:
            weights = {d.id: device_total_cost(db, d) for d in same_side}
        else:  # CUSTOM
            raw = (exp.allocation_detail or {}).get("device_weights", {})
            weights = {int(k): Decimal(str(v)) for k, v in raw.items()}
        weights = {k: v for k, v in weights.items() if v > 0}
        if exp.allocation in (ExpenseAllocation.DEVICE_ONLY, ExpenseAllocation.CUSTOM):
            # A machine named here may be out of service that day: it still pays its part
            # (compute_day gives it the day's row). Only one that no longer exists is left out.
            known = set(db.scalars(select(Device.id).where(Device.id.in_(list(weights) or [-1]))))
            weights = {k: v for k, v in weights.items() if k in known}
        if not weights:
            continue  # nothing to charge (e.g. no active devices); visible in reports later
        parts = allocate(_q(exp.amount_usd), weights, quantum=STORE_QUANTUM)
        for device_id, amount in parts.items():
            shares[device_id] += amount
            trace[device_id].append({"expense_id": exp.id, "rule": exp.allocation.value,
                                     "usd": fixed(amount)})
    return dict(shares), dict(trace)


# ---------------------------------------------------------------- observations


def _snapshot_intervals(snaps: list[DeviceStatusSnapshot], start: datetime, end: datetime
                        ) -> dict[str, list[tuple[datetime, datetime]]]:
    """Each snapshot covers until the next one from the same account (if within SNAPSHOT_MAX_GAP)
    or for SNAPSHOT_DEFAULT_SPAN. Accounts are read at different rates, so a pool's hourly word on
    mining isn't cut short by Clore's next reading. Returns intervals per observed state, clipped
    to the day."""
    out: dict[str, list[tuple[datetime, datetime]]] = defaultdict(list)
    by_account: dict[int | None, list[DeviceStatusSnapshot]] = defaultdict(list)
    for snap in snaps:
        by_account[snap.integration_account_id].append(snap)
    for series in by_account.values():
        for i, snap in enumerate(series):
            nxt = series[i + 1].captured_at if i + 1 < len(series) else None
            span_end = nxt if nxt and nxt - snap.captured_at <= SNAPSHOT_MAX_GAP else (
                snap.captured_at + SNAPSHOT_DEFAULT_SPAN)
            state = "offline" if snap.online is False else snap.state.value
            out[state].append((snap.captured_at, span_end))
    return {k: clip_intervals(v, start, end) for k, v in out.items()}


def _telemetry_energy(readings: list[TelemetryReading], start: datetime, end: datetime
                      ) -> tuple[Decimal, list[tuple[datetime, datetime]], str | None]:
    """kWh measured and the intervals the samples cover. Each sample holds until the next
    one (gaps over TELEMETRY_MAX_GAP are treated as missing data), and the last sample for
    one sampling interval. Whole-device readings
    (gpu_index -1) are preferred; otherwise per-GPU readings are summed (GPU only)."""
    whole = [r for r in readings if r.gpu_index == -1 and r.power_w is not None]
    scope = "device" if whole else "gpu_only"
    chosen = whole or [r for r in readings if r.power_w is not None]
    if not chosen:
        return ZERO, [], None
    by_gpu: dict[int, list[TelemetryReading]] = defaultdict(list)
    for r in chosen:
        by_gpu[r.gpu_index].append(r)
    total, covered = ZERO, []
    for series in by_gpu.values():
        series.sort(key=lambda r: r.measured_at)
        span = TELEMETRY_DEFAULT_SPAN
        for i, r in enumerate(series):
            nxt = series[i + 1].measured_at if i + 1 < len(series) else None
            if nxt and nxt - r.measured_at <= TELEMETRY_MAX_GAP:
                span = nxt - r.measured_at  # remembered as this series' sampling interval
                seg_end = nxt
            else:
                seg_end = r.measured_at + span  # last sample: one sampling interval
            for s, e in clip_intervals([(r.measured_at, seg_end)], start, end):
                total += energy_kwh(r.power_w, hours_between(s, e))
                covered.append((s, e))
    return total, merge_intervals(covered), scope


def _typical_watts(db: Session, device: Device, until: datetime) -> Decimal | None:
    """What this machine has really drawn lately, for working hours with no reading: the cards'
    average plus the rest of the machine. The result counts as estimated energy, never measured."""
    per_card = db.scalars(select(func.avg(TelemetryReading.power_w)).where(
        TelemetryReading.device_id == device.id,
        TelemetryReading.measured_at >= until - TYPICAL_WATTS_WINDOW,
        TelemetryReading.power_w.is_not(None),
    ).group_by(TelemetryReading.gpu_index)).all()
    if not per_card:
        return None
    # The computer's own draw is counted once, on the host, as on the measured path: a card split
    # off into its own machine adds none.
    if device.device_type is DeviceType.ASIC or device.host_device_id is not None:
        return sum(per_card, ZERO)
    try:
        overhead = Decimal(str(cfg_service.setting_at(db, "system_overhead_watts", until)))
    except KeyError:
        overhead = ZERO
    return sum(per_card, ZERO) + overhead


def _busy_intervals(readings: list[TelemetryReading], start: datetime, end: datetime,
                    watts_threshold: Decimal) -> list[tuple[datetime, datetime]]:
    """When the agent saw any card working (busy.is_busy). Each sample holds until
    the next one of its card (gaps over TELEMETRY_MAX_GAP are missing data) and the last one for
    one sampling interval, as `_telemetry_energy` counts them."""
    by_gpu: dict[int, list[TelemetryReading]] = defaultdict(list)
    for r in readings:
        by_gpu[r.gpu_index].append(r)
    out: list[tuple[datetime, datetime]] = []
    for series in by_gpu.values():
        series.sort(key=lambda r: r.measured_at)
        span = TELEMETRY_DEFAULT_SPAN
        for i, r in enumerate(series):
            nxt = series[i + 1].measured_at if i + 1 < len(series) else None
            if nxt and nxt - r.measured_at <= TELEMETRY_MAX_GAP:
                span = nxt - r.measured_at
                seg_end = nxt
            else:
                seg_end = r.measured_at + span
            if busy.is_busy(r, watts_threshold):
                out.append((r.measured_at, seg_end))
    return merge_intervals(clip_intervals(out, start, end))


def _kept_estimate(ctx: DayContext, rate: Any, recognition: MiningRecognition,
                   readings: list[TelemetryReading], running: list[tuple[datetime, datetime]],
                   rented: list[tuple[datetime, datetime]], horizon: datetime, pool_said: bool,
                   previous: dict[str, Any] | None
                   ) -> tuple[Decimal, list[tuple[datetime, datetime]], dict[str, Any] | None]:
    """(USD, the hours counted, the inputs entry) of a day booked with an estimate from a
    hashrate before round 5. No day gains one now; one that had it keeps its dollars, lowered
    when its hours turn out rented (at its own dollars an hour: no hour earns twice), and the
    pool's real reward for the day replaces it. The hours are those a platform reported it
    RUNNING (`running`, already outside rentals) or the agent showed it working, outside
    `rented`."""
    if previous is None or recognition is MiningRecognition.WALLET_PAYOUT:
        return ZERO, [], None
    seen = _busy_intervals(readings, ctx.start, horizon, busy.busy_threshold_watts(rate))
    counted = subtract_intervals(merge_intervals(seen + running), rented)
    hours = _hours(counted)
    if hours == 0:
        return ZERO, [], None
    if pool_said:  # the pool's own figure for the day wins
        return ZERO, counted, {**previous, "hours": fixed(hours), "replaced_by_pool": True,
                               "usd": fixed(ZERO)}
    if previous.get("replaced_by_pool"):
        return ZERO, counted, previous
    old_usd = _q(Decimal(previous.get("usd") or 0))
    old_hours = Decimal(previous.get("hours") or 0)
    if hours >= old_hours or old_hours == 0:
        return old_usd, counted, previous
    lowered = {**previous, "hours": fixed(hours),
               "running_hours": fixed(_hours(intersect_intervals(counted, running))),
               "usd": fixed(min(old_usd, _q(old_usd * hours / old_hours))),
               "recounted_lower": True}
    return Decimal(lowered["usd"]), counted, lowered


# ---------------------------------------------------------------- the day computation


def compute_device_day(db: Session, device: Device, ctx: DayContext) -> DailyDevicePnl:
    start, end = ctx.start, ctx.end
    horizon = min(end, ctx.now)  # never count time that has not happened yet
    rate = cfg_service.device_rate_on(db, device.id, ctx.day)
    recognition = rate.mining_recognition if rate else MiningRecognition.PLATFORM_REPORTED
    flags: list[str] = [] if rate else ["no_device_rate"]
    inputs: dict[str, Any] = {"device_rate_id": rate.id if rate else None,
                              "mining_recognition": recognition.value}
    # A card split off into its own machine (services/card_machines.py): a rental of the whole
    # computer is its host's, shared by weight between the computer's machines.
    from app.services import card_machines  # imports this module

    host = card_machines.host_of(db, device)
    share = card_machines.rental_share(db, device, ctx.day)
    if share != 1:
        inputs["rental_share"] = fixed(share)
    # Its host's rentals only on days it holds a card: a machine split off later has no part of
    # the computer's rentals before its card went in.
    rental_devices = [device.id] + ([host.id] if host.id != device.id and share > 0 else [])

    # Rental time
    rentals = db.scalars(select(Rental).where(
        Rental.device_id.in_(rental_devices), Rental.status != RentalStatus.CANCELLED,
        Rental.started_at < end, or_(Rental.ended_at.is_(None), Rental.ended_at > start),
    )).all()
    rental_iv = merge_intervals(clip_intervals(
        [(r.started_at, r.ended_at or horizon) for r in rentals], start, horizon))
    inputs["rentals"] = [r.id for r in rentals]
    readings = db.scalars(select(TelemetryReading).where(
        TelemetryReading.device_id == device.id,
        TelemetryReading.measured_at >= start - TELEMETRY_MAX_GAP,
        TelemetryReading.measured_at < end,
    )).all()
    # A Salad machine is rented by the hour while it works (salad.md): its busy hours on its Salad
    # days are rental hours, not mining or downtime.
    from app.services import salad  # imports this module

    salad_iv = salad.busy_on(db, device.id, ctx.day, readings, start, horizon, rate)
    if salad_iv:
        inputs["salad_busy_hours"] = fixed(_hours(salad_iv))
        rental_iv = merge_intervals(rental_iv + salad_iv)
    rental_hours = _hours(rental_iv)

    # Observed mining / downtime from snapshots (rental time takes precedence)
    snaps = db.scalars(select(DeviceStatusSnapshot).where(
        DeviceStatusSnapshot.device_id == device.id,
        DeviceStatusSnapshot.captured_at >= start - SNAPSHOT_MAX_GAP,
        DeviceStatusSnapshot.captured_at < end,
    ).order_by(DeviceStatusSnapshot.captured_at)).all()
    observed = _snapshot_intervals(snaps, start, horizon)
    if host.id != device.id and share > 0:  # rented with the whole computer, as its host says
        host_snaps = db.scalars(select(DeviceStatusSnapshot).where(
            DeviceStatusSnapshot.device_id == host.id,
            DeviceStatusSnapshot.captured_at >= start - SNAPSHOT_MAX_GAP,
            DeviceStatusSnapshot.captured_at < end,
        ).order_by(DeviceStatusSnapshot.captured_at)).all()
        rented_host = _snapshot_intervals(host_snaps, start, horizon).get(
            OperatingState.RENTED.value, [])
        if rented_host:
            observed[OperatingState.RENTED.value] = merge_intervals(
                observed.get(OperatingState.RENTED.value, []) + rented_host)
    mining_iv = subtract_intervals(observed.get(OperatingState.RUNNING.value, []), rental_iv)
    down_iv = subtract_intervals(
        observed.get("offline", []) + observed.get(OperatingState.STOPPED.value, []),
        rental_iv + mining_iv)
    mining_hours, downtime_hours = _hours(mining_iv), _hours(down_iv)
    if not snaps:
        flags.append("no_status_observations")

    # Revenue
    sums = defaultdict(lambda: ZERO)
    recognised_sources = RECOGNISED_MINING_SOURCE[recognition]
    used, not_recognised, missing_fx = [], [], []
    records = db.scalars(select(RevenueRecord).where(
        RevenueRecord.device_id.in_(rental_devices), RevenueRecord.superseded_by_id.is_(None),
        RevenueRecord.period_start < end,
        or_(RevenueRecord.period_end > start,
            (RevenueRecord.period_end == RevenueRecord.period_start)
            & (RevenueRecord.period_start >= start)),
    )).all()
    for rec in records:
        own_only = (rec.source_record_id or "").startswith((SALAD_ACTUAL, SALAD_ESTIMATE))
        if rec.device_id != device.id and (own_only or rec.stream is not RevenueStream.RENTAL):
            continue  # the host's own mining (or Salad money) isn't this machine's
        total_h = hours_between(rec.period_start, rec.period_end)
        if total_h == 0:
            fraction = Decimal(1)
        else:
            overlap = clip_intervals([(rec.period_start, rec.period_end)], start, end)
            fraction = divide(_hours(overlap), total_h)
        if rec.stream is RevenueStream.RENTAL and not own_only:
            fraction *= share  # its part of a rental of the whole computer
        if fraction == 0:
            continue
        fx = (db.get(FxRate, rec.fx_rate_id)
              if rec.usd_net_amount is not None and not rec.net_amount and rec.fx_rate_id
              else None)
        if rec.usd_net_amount is not None and rec.net_amount:
            usd_rate = divide(rec.usd_net_amount, rec.net_amount)
        elif fx is not None:
            usd_rate = fx.rate  # net 0 (the fee took it all) says nothing of the rate: its own does
        else:
            conv = cfg_service.to_usd(db, Decimal(1), rec.currency, rec.period_end)
            if conv is None:
                missing_fx.append(rec.id)
                continue
            usd_rate = conv[0]
        gross, fee = rec.gross_amount * usd_rate * fraction, rec.fee_amount * usd_rate * fraction
        entry = {"id": rec.id, "source": rec.source.value, "fraction": fixed(fraction),
                 "gross_usd": fixed(_q(gross)), "fee_usd": fixed(_q(fee))}
        if rec.source_record_id and rec.source_record_id.startswith("clore-wallet-opening:"):
            entry["opening"] = True
        estimate = rec.nature is RevenueNature.ESTIMATE
        if rec.stream is RevenueStream.RENTAL:
            key = "rental_estimate" if estimate else "rental_actual"
        elif estimate:
            key = "mining_estimate"
        elif rec.source in recognised_sources:
            key = "mining_actual"
        else:
            if rec.source is RevenueSource.WALLET_PAYOUT:
                sums["payouts"] += gross - fee
            not_recognised.append(entry)
            continue
        if rec.stream is RevenueStream.MINING and rec.source is RevenueSource.WALLET_PAYOUT:
            sums["payouts"] += gross - fee
        sums[key] += gross
        sums["fees_estimate" if estimate else "fees"] += fee
        used.append({**entry, "counted_as": key})
    inputs.update(revenue=used, not_recognized=not_recognised)
    if missing_fx:
        flags.append("missing_fx_rate")
        inputs["missing_fx_records"] = missing_fx

    # Electricity
    kwh_measured, covered, scope = _telemetry_energy(readings, start, horizon)
    # Sensors on a graphics card see the card only; an ASIC reports what the whole machine draws.
    # The computer's own draw is counted once, on the host.
    if (scope == "gpu_only" and device.device_type is not DeviceType.ASIC
            and device.host_device_id is None):
        try:
            overhead = Decimal(str(cfg_service.setting_at(db, "system_overhead_watts", horizon)))
        except KeyError:
            overhead = ZERO
        kwh_measured += energy_kwh(overhead, _hours(covered))
    est_rental_h = _hours(subtract_intervals(rental_iv, covered))
    est_mining_h = _hours(subtract_intervals(mining_iv, covered))
    kwh_estimated = ZERO
    typical = _typical_watts(db, device, horizon) if est_rental_h + est_mining_h > 0 else None
    for hours, rated, label in ((est_rental_h, rate.power_w_rental if rate else None, "rental"),
                                (est_mining_h, rate.power_w_mining if rate else None, "mining")):
        if hours > 0:
            watts = rated if rated is not None else typical
            if watts is None:
                flags.append(f"no_rated_power_{label}")
            else:
                kwh_estimated += energy_kwh(Decimal(watts), hours)
    side = "asic" if device.device_type is DeviceType.ASIC else "gpu"
    tariff = cfg_service.tariff_on(db, ctx.day, side)
    netted = bool(rate and rate.revenue_net_of_electricity)
    if tariff is None:
        cost = ZERO
        if kwh_measured + kwh_estimated > 0:
            flags.append("missing_tariff")
    else:
        total_kwh = kwh_measured + kwh_estimated
        cost = ZERO if netted else electricity_cost(total_kwh, tariff.usd_per_kwh)
    # A day booked before round 5 with mining estimated from a hashrate keeps it as it was.
    rented_seen = observed.get(OperatingState.RENTED.value, [])
    row = db.scalars(select(DailyDevicePnl).where(
        DailyDevicePnl.device_id == device.id, DailyDevicePnl.day == ctx.day)).first()
    previous = (row.inputs or {}).get(HASHRATE_ESTIMATE_KEY) if row is not None else None
    est_usd, est_iv, est_entry = _kept_estimate(
        ctx, rate, recognition, readings, subtract_intervals(mining_iv, rented_seen),
        rental_iv + rented_seen, horizon, sums["mining_actual"] > 0 or sums["mining_estimate"] > 0,
        previous)
    if est_entry is not None:
        inputs[HASHRATE_ESTIMATE_KEY] = est_entry
        sums["mining_estimate"] += est_usd
        if not est_entry.get("replaced_by_pool"):
            # A machine at work isn't down, whatever a stopped pool worker says.
            downtime_hours = _hours(subtract_intervals(down_iv, est_iv))

    # The day's real work, for the days-worked counter (services/partner_period.py): rented (a
    # rental, or the platform saying so) or mining (seen running, or busy while valued by its
    # hashrate). Time the machine is seen doing neither, or not seen at all, adds nothing.
    rent_work = merge_intervals(rental_iv + rented_seen)
    mine_work = subtract_intervals(merge_intervals(mining_iv + est_iv), rent_work)
    inputs["work_hours"] = {"rental": fixed(_hours(rent_work)), "mining": fixed(_hours(mine_work))}

    inputs["electricity"] = {"measured_hours": fixed(_hours(covered)),
                             "tariff_id": tariff.id if tariff else None,
                             "measured_scope": scope, "netted_at_source": netted,
                             "estimated_hours": {"rental": fixed(est_rental_h),
                                                 "mining": fixed(est_mining_h)}}

    expenses = ctx.expense_shares.get(device.id, ZERO)
    inputs["expenses"] = ctx.expense_trace.get(device.id, [])
    inputs["flags"] = flags

    values = dict(
        rental_hours=rental_hours, mining_hours=mining_hours, downtime_hours=downtime_hours,
        rental_revenue_actual=_q(sums["rental_actual"]),
        rental_revenue_estimate=_q(sums["rental_estimate"]),
        mining_recognition=recognition,
        mining_revenue_actual=_q(sums["mining_actual"]),
        mining_revenue_estimate=_q(sums["mining_estimate"]),
        mining_payouts_received=_q(sums["payouts"]),
        fees=_q(sums["fees"]), fees_estimate=_q(sums["fees_estimate"]),
        energy_kwh_measured=kwh_measured.quantize(Decimal("0.0001")),
        energy_kwh_estimated=kwh_estimated.quantize(Decimal("0.0001")),
        electricity_cost=_q(cost), electricity_already_netted=netted,
        other_expenses=_q(expenses),
    )
    # The same money reaches a day twice: as the pool balance grows, then as the confirmed reward.
    # Only what the reward hasn't covered yet is added. Payouts come in lumps on other days, so a
    # machine counted by its payouts can't be compared day by day and adds nothing here.
    values["mining_revenue_unconfirmed"] = (
        ZERO
        if recognition is MiningRecognition.WALLET_PAYOUT
        else max(values["mining_revenue_estimate"] - values["mining_revenue_actual"], ZERO)
    )
    values["net_profit_actual"] = (values["rental_revenue_actual"] + values["mining_revenue_actual"]
                                   + values["mining_revenue_unconfirmed"]
                                   - values["fees"] - values["electricity_cost"]
                                   - values["other_expenses"])
    values["net_profit_estimate"] = (values["rental_revenue_estimate"]
                                     + values["mining_revenue_estimate"]
                                     - values["fees_estimate"] - values["electricity_cost"]
                                     - values["other_expenses"])
    for key in ("rental_hours", "mining_hours", "downtime_hours"):
        values[key] = values[key].quantize(Decimal("0.0001"))

    if row is None:
        row = DailyDevicePnl(device_id=device.id, day=ctx.day)
        db.add(row)
    for key, value in values.items():
        setattr(row, key, value)
    row.inputs = inputs
    row.is_final = end <= ctx.now - timedelta(days=2)  # late platform data can still arrive
    row.computed_at = ctx.now
    return row


def make_day_context(db: Session, day: date, now: datetime | None = None) -> DayContext:
    now = now or utcnow()
    probe = datetime.combine(day, datetime.min.time()).replace(tzinfo=now.tzinfo)
    config = cfg_service.accounting_config(db, probe)
    start, end = accounting_day_bounds(day, config.timezone, config.day_start_hour)
    # The day after the timezone or day start changed starts where the last day under the old
    # setting ended, so no hours are lost or counted twice.
    try:
        before = cfg_service.accounting_config(db, probe - timedelta(days=1))
    except KeyError:  # the first day of the books
        before = config
    if (before.timezone, before.day_start_hour) != (config.timezone, config.day_start_hour):
        prev_end = accounting_day_bounds(day - timedelta(days=1), before.timezone,
                                         before.day_start_hour)[1]
        if prev_end < end:
            start = prev_end
    return DayContext(day=day, start=start, end=end, now=now, config=config)


def compute_day(db: Session, day: date, now: datetime | None = None,
                ctx: DayContext | None = None) -> list[DailyDevicePnl]:
    ctx = ctx or make_day_context(db, day, now)
    devices = devices_active_on(db, day, ctx.start)
    ctx.expense_shares, ctx.expense_trace = allocate_expenses(db, day, devices)
    # An expense named on a machine that isn't in service that day (archived, or not commissioned
    # yet) is still that machine's: it gets the day's row, so its owners pay it, as their invoice
    # lists it. It takes no part of the side-wide splits, which count the machines in service. A
    # row it already has that day is recomputed too, so a voided expense comes off it.
    active = {d.id for d in devices}
    had = set(db.scalars(select(DailyDevicePnl.device_id).where(DailyDevicePnl.day == day)))
    extra = sorted((set(ctx.expense_shares) | had) - active)
    if extra:
        devices = devices + list(db.scalars(select(Device).where(Device.id.in_(extra))
                                            .order_by(Device.id)))
    rows = [compute_device_day(db, d, ctx) for d in devices]
    db.flush()
    return rows

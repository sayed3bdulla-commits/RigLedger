"""Time handling: everything is stored in UTC; accounting days live in the business TZ.

An *accounting day* D runs from D at `day_start_hour` local time to D+1 at the same
local time. Rentals and running periods are half-open intervals [start, end); revenue
and energy are attributed to days by the exact overlap, never by "whole days".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from app.core.money import ZERO

SECONDS_PER_HOUR = Decimal(3600)


def utcnow() -> datetime:
    return datetime.now(UTC)


def ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("naive datetime not allowed; attach a timezone")
    return dt.astimezone(UTC)


def from_unix(ts: int | float, *, milliseconds: bool = False) -> datetime:
    """Platform timestamps: Kryptex uses seconds, Clore `remaining_time` uses ms."""
    seconds = ts / 1000 if milliseconds else ts
    return datetime.fromtimestamp(seconds, UTC)


def hours_between(start: datetime, end: datetime) -> Decimal:
    start, end = ensure_aware(start), ensure_aware(end)
    if end < start:
        raise ValueError("end before start")
    delta = end - start
    micros = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
    return Decimal(micros) / 1_000_000 / SECONDS_PER_HOUR


def accounting_day_bounds(day: date, tz: str, day_start_hour: int = 0) -> tuple[datetime, datetime]:
    """UTC [start, end) of accounting day `day` in timezone `tz`.

    Uses local wall-clock times, so on DST-change days the span is 23 or 25 hours.
    """
    if not 0 <= day_start_hour <= 23:
        raise ValueError("day_start_hour must be 0..23")
    zone = ZoneInfo(tz)
    start_local = datetime.combine(day, time(day_start_hour), zone)
    end_local = datetime.combine(day + timedelta(days=1), time(day_start_hour), zone)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def accounting_day_of(moment: datetime, tz: str, day_start_hour: int = 0) -> date:
    local = ensure_aware(moment).astimezone(ZoneInfo(tz))
    shifted = local - timedelta(hours=day_start_hour)
    return shifted.date()


@dataclass(frozen=True)
class DaySlice:
    day: date
    start: datetime  # UTC
    end: datetime  # UTC
    hours: Decimal


def split_by_accounting_day(
    start: datetime, end: datetime, tz: str, day_start_hour: int = 0
) -> list[DaySlice]:
    """Split [start, end) into per-accounting-day slices with exact hours."""
    start, end = ensure_aware(start), ensure_aware(end)
    if end < start:
        raise ValueError("end before start")
    slices: list[DaySlice] = []
    day = accounting_day_of(start, tz, day_start_hour)
    cursor = start
    while cursor < end:
        _, day_end = accounting_day_bounds(day, tz, day_start_hour)
        slice_end = min(end, day_end)
        if slice_end > cursor:
            slices.append(DaySlice(day, cursor, slice_end, hours_between(cursor, slice_end)))
        cursor = slice_end
        day = day + timedelta(days=1)
    return slices


def merge_intervals(intervals: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    """Union of half-open intervals; overlapping or touching intervals are merged.

    Used so a period reported twice (e.g. by two syncs) is only counted once.
    """
    clean = sorted((ensure_aware(s), ensure_aware(e)) for s, e in intervals)
    merged: list[tuple[datetime, datetime]] = []
    for s, e in clean:
        if e < s:
            raise ValueError("interval end before start")
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def union_hours(intervals: list[tuple[datetime, datetime]]) -> Decimal:
    return sum((hours_between(s, e) for s, e in merge_intervals(intervals)), ZERO)


class PeriodPreset(StrEnum):
    TODAY = "today"
    YESTERDAY = "yesterday"
    LAST_7_DAYS = "last_7_days"
    LAST_30_DAYS = "last_30_days"
    THIS_MONTH = "this_month"
    PREVIOUS_MONTH = "previous_month"


def period_days(preset: PeriodPreset, today: date) -> tuple[date, date]:
    """Inclusive (first_day, last_day) for a period preset relative to `today`."""
    preset = PeriodPreset(preset)
    if preset is PeriodPreset.TODAY:
        return today, today
    if preset is PeriodPreset.YESTERDAY:
        y = today - timedelta(days=1)
        return y, y
    if preset is PeriodPreset.LAST_7_DAYS:
        return today - timedelta(days=6), today
    if preset is PeriodPreset.LAST_30_DAYS:
        return today - timedelta(days=29), today
    if preset is PeriodPreset.THIS_MONTH:
        return today.replace(day=1), today
    first_this = today.replace(day=1)
    last_prev = first_this - timedelta(days=1)
    return last_prev.replace(day=1), last_prev


Interval = tuple[datetime, datetime]


def clip_intervals(intervals: list[Interval], start: datetime, end: datetime) -> list[Interval]:
    """Intersect each interval with [start, end); drop empty results."""
    out = []
    for s, e in intervals:
        s2, e2 = max(ensure_aware(s), start), min(ensure_aware(e), end)
        if e2 > s2:
            out.append((s2, e2))
    return out


def subtract_intervals(base: list[Interval], remove: list[Interval]) -> list[Interval]:
    """Parts of the union of `base` not covered by the union of `remove`."""
    result: list[Interval] = []
    cuts = merge_intervals(remove)
    for s, e in merge_intervals(base):
        cursor = s
        for cs, ce in cuts:
            if ce <= cursor or cs >= e:
                continue
            if cs > cursor:
                result.append((cursor, cs))
            cursor = max(cursor, ce)
            if cursor >= e:
                break
        if cursor < e:
            result.append((cursor, e))
    return result

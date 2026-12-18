from datetime import UTC, date, datetime
from decimal import Decimal as D

import pytest

from app.core.timeutil import (
    PeriodPreset,
    accounting_day_bounds,
    accounting_day_of,
    from_unix,
    hours_between,
    merge_intervals,
    period_days,
    split_by_accounting_day,
    union_hours,
)

BH = "Asia/Bahrain"  # UTC+3, no DST


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def test_naive_datetimes_rejected():
    with pytest.raises(ValueError):
        hours_between(datetime(2026, 1, 1), utc(2026, 1, 2))


def test_from_unix_seconds_and_millis():
    assert from_unix(1_709_400_000) == utc(2024, 3, 2, 17, 20)
    assert from_unix(1_709_400_000_000, milliseconds=True) == utc(2024, 3, 2, 17, 20)


def test_bahrain_day_bounds():
    start, end = accounting_day_bounds(date(2026, 10, 29), BH)
    assert start == utc(2026, 10, 28, 21) and end == utc(2026, 10, 29, 21)


def test_custom_day_start_hour():
    start, _ = accounting_day_bounds(date(2026, 10, 29), BH, day_start_hour=6)
    assert start == utc(2026, 10, 29, 3)
    assert accounting_day_of(utc(2026, 10, 29, 2, 59), BH, 6) == date(2026, 10, 28)
    assert accounting_day_of(utc(2026, 10, 29, 3, 0), BH, 6) == date(2026, 10, 29)


def test_dst_day_has_25_hours():
    start, end = accounting_day_bounds(date(2026, 10, 25), "Europe/London")
    assert hours_between(start, end) == 25


def test_rental_of_6_hours_in_one_day():
    slices = split_by_accounting_day(utc(2026, 10, 29, 6), utc(2026, 10, 29, 12), BH)
    assert len(slices) == 1
    assert slices[0].day == date(2026, 10, 29) and slices[0].hours == 6


def test_100_hour_rental_split_across_days_sums_exactly():
    start = utc(2026, 10, 1, 19, 30)  # 22:30 Bahrain on Oct 1
    end = utc(2026, 10, 5, 23, 30)  # 100 hours later
    slices = split_by_accounting_day(start, end, BH)
    assert sum(s.hours for s in slices) == 100
    assert [s.day for s in slices] == [date(2026, 10, d) for d in range(1, 7)]
    assert slices[0].hours == D("1.5")
    assert all(s.hours == 24 for s in slices[1:-1])
    assert slices[-1].hours == D("2.5")


def test_empty_interval_yields_no_slices():
    t = utc(2026, 10, 29, 6)
    assert split_by_accounting_day(t, t, BH) == []


def test_overlapping_reports_are_counted_once():
    a = (utc(2026, 10, 29, 0), utc(2026, 10, 29, 10))
    b = (utc(2026, 10, 29, 5), utc(2026, 10, 29, 12))  # same rental re-reported, extended
    c = (utc(2026, 10, 29, 12), utc(2026, 10, 29, 13))  # touches b
    d = (utc(2026, 10, 29, 20), utc(2026, 10, 29, 21))
    assert merge_intervals([d, b, a, c]) == [(a[0], c[1]), d]
    assert union_hours([a, b, c, d, a]) == 14


@pytest.mark.parametrize(
    ("preset", "expected"),
    [
        (PeriodPreset.TODAY, (date(2026, 3, 1), date(2026, 3, 1))),
        (PeriodPreset.YESTERDAY, (date(2026, 2, 28), date(2026, 2, 28))),
        (PeriodPreset.LAST_7_DAYS, (date(2026, 2, 23), date(2026, 3, 1))),
        (PeriodPreset.LAST_30_DAYS, (date(2026, 1, 31), date(2026, 3, 1))),
        (PeriodPreset.THIS_MONTH, (date(2026, 3, 1), date(2026, 3, 1))),
        (PeriodPreset.PREVIOUS_MONTH, (date(2026, 2, 1), date(2026, 2, 28))),
    ],
)
def test_period_presets(preset, expected):
    assert period_days(preset, date(2026, 3, 1)) == expected


def test_subtract_and_clip_intervals():
    from app.core.timeutil import clip_intervals, subtract_intervals

    base = [(utc(2026, 10, 29, 0), utc(2026, 10, 29, 10))]
    remove = [
        (utc(2026, 10, 29, 2), utc(2026, 10, 29, 3)),
        (utc(2026, 10, 29, 9), utc(2026, 10, 29, 12)),
    ]
    assert subtract_intervals(base, remove) == [
        (utc(2026, 10, 29, 0), utc(2026, 10, 29, 2)),
        (utc(2026, 10, 29, 3), utc(2026, 10, 29, 9)),
    ]
    assert subtract_intervals(base, []) == base
    assert subtract_intervals(base, base) == []
    assert clip_intervals(base, utc(2026, 10, 29, 8), utc(2026, 10, 30)) == [
        (utc(2026, 10, 29, 8), utc(2026, 10, 29, 10))
    ]

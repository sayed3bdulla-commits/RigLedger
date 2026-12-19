from datetime import UTC, date, datetime

import pytest

from app.core.timeutil import (
    PeriodPreset,
    accounting_day_bounds,
    accounting_day_of,
    hours_between,
    merge_intervals,
    period_days,
)

BH = "Asia/Bahrain"  # UTC+3, no DST


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def test_naive_datetimes_rejected():
    with pytest.raises(ValueError):
        hours_between(datetime(2026, 1, 1), utc(2026, 1, 2))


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


def test_overlapping_reports_are_counted_once():
    a = (utc(2026, 10, 29, 0), utc(2026, 10, 29, 10))
    b = (utc(2026, 10, 29, 5), utc(2026, 10, 29, 12))  # same rental re-reported, extended
    c = (utc(2026, 10, 29, 12), utc(2026, 10, 29, 13))  # touches b
    d = (utc(2026, 10, 29, 20), utc(2026, 10, 29, 21))
    assert merge_intervals([d, b, a, c]) == [(a[0], c[1]), d]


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

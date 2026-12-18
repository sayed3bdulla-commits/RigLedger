"""Salad (salad.md): entries turned into rental revenue spread over busy hours, estimates after the
last entry, busy hours as rental hours, and the helpers the pages read (link_source,
machine_state, rate_now, estimate_since_last). Business day = Asia/Bahrain (UTC+3) from 00:00."""

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import func, select

from app.core.config import Settings
from app.models import (
    AppSetting,
    AuditLog,
    DailyDevicePnl,
    Device,
    DeviceGpu,
    DevicePlatformLink,
    DeviceStatusSnapshot,
    GpuModel,
    IntegrationAccount,
    Platform,
    RevenueRecord,
    SaladDemandSample,
    SaladEntry,
    TelemetryReading,
)
from app.models.common import (
    DeviceStatus,
    DeviceType,
    OperatingState,
    PlatformRole,
    RevenueNature,
    RevenueSource,
    RevenueStream,
    TelemetrySource,
)
from app.services import accounting, distribution, salad, sync
from app.services.audit import AuditContext
from app.services.salad import SaladError

pytestmark = pytest.mark.integration

CTX = AuditContext(request_id="test")
OCT1, OCT2, OCT3 = date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 3)
RATE_3090 = D("0.10445574537194141")


def local(hour: float, day: int = 1) -> datetime:
    """Bahrain wall-clock time on October `day` as an aware UTC datetime."""
    return datetime(2026, 10, day, tzinfo=UTC) + timedelta(hours=hour - 3)


NOW = local(12, 3)


# ---------------------------------------------------------------- factories


def rig(db, name, card="RTX 3090", **kw):
    d = Device(name=name, device_type=DeviceType.GPU_RIG, **kw)
    db.add(d)
    db.flush()
    if card:
        model = db.scalar(select(GpuModel.id).where(GpuModel.model_name == card))
        assert model is not None, card
        db.add(DeviceGpu(device_id=d.id, gpu_model_id=model, slot=0))
        db.flush()
    return d


def busy(db, dev, start, hours, *, util=100, every=5, watts=300):
    """Agent samples every `every` minutes for `hours` from `start`."""
    at = start
    while at < start + timedelta(hours=hours):
        db.add(TelemetryReading(device_id=dev.id, gpu_index=0, measured_at=at,
                                source=TelemetrySource.AGENT, power_w=D(watts),
                                utilization_percent=D(util)))
        at += timedelta(minutes=every)
    db.flush()


def mark(db, dev, from_day=OCT1, now=NOW):
    return salad.add_machine(db, CTX, dev.id, from_day, now=now)


def enter(db, lifetime, at, device=None, start_day=None, now=NOW):
    return salad.add_entry(db, CTX, D(lifetime), at, device.id if device else None, start_day,
                           now=now)


def sample(db, taken_at=NOW - timedelta(minutes=30), **rates):
    """A demand reading: {salad name: avg $/h}."""
    for name, avg in (rates or {"NVIDIA GeForce RTX 3090": RATE_3090}).items():
        db.add(SaladDemandSample(taken_at=taken_at, name=name, display_name=name, tier="high",
                                 utilization_pct=D(97), avg_rate=D(avg), variant_names=[]))
    db.flush()


def money(db, nature=RevenueNature.ACTUAL) -> dict[tuple[int, date], D]:
    """Salad records per (device, accounting day)."""
    pid = db.scalar(select(Platform.id).where(Platform.code == "salad"))
    out: dict[tuple[int, date], D] = defaultdict(D)
    for r in db.scalars(select(RevenueRecord).where(RevenueRecord.platform_id == pid,
                                                    RevenueRecord.nature == nature)):
        out[(r.device_id, accounting.business_day(db, r.period_start))] += r.usd_net_amount
    return dict(out)


def row(db, dev, day) -> DailyDevicePnl:
    return db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.device_id == dev.id,
                                                   DailyDevicePnl.day == day)).one()


@pytest.fixture
def two(db):
    """Rig A busy 3 h on Oct 1 afternoon and 4 h on Oct 2; rig B busy 2 h on Oct 2."""
    a, b = rig(db, "Salad A"), rig(db, "Salad B")
    busy(db, a, local(14, 1), 3)
    busy(db, a, local(0, 2), 4)
    busy(db, b, local(8, 2), 2)
    mark(db, a)
    mark(db, b)
    return a, b


# ---------------------------------------------------------------- spreading


class TestSpread:
    def test_first_entry_is_the_starting_point_and_earns_nothing(self, db, two):
        first = enter(db, "50", local(12, 1))
        assert money(db) == {}
        assert salad.entry_out(db, first)["earned_usd"] == 0
        assert salad.entry_out(db, first)["from"] is None

    def test_an_entry_is_spread_over_busy_hours_and_adds_up_exactly(self, db, two):
        a, b = two
        enter(db, "50", local(12, 1))
        second = enter(db, "51", local(0, 3))
        got = money(db)
        # 1 USD over 9 busy hours: A 3 h on Oct 1 and 4 h on Oct 2, B 2 h on Oct 2.
        assert got == {(a.id, OCT1): D("0.33333333"), (a.id, OCT2): D("0.44444445"),
                       (b.id, OCT2): D("0.22222222")}
        assert sum(got.values()) == D(1)
        out = salad.entry_out(db, second)
        assert (out["earned_usd"], out["from"]) == (D(1), local(12, 1))
        # The engine counts them as actual rental revenue of each machine's day.
        assert row(db, a, OCT1).rental_revenue_actual == D("0.33333333")
        assert row(db, a, OCT2).rental_revenue_actual == D("0.44444445")
        assert row(db, b, OCT2).rental_revenue_actual == D("0.22222222")
        rec = db.scalars(select(RevenueRecord).where(
            RevenueRecord.source_record_id == f"salad:{second.id}:{a.id}:2026-10-02")).one()
        assert (rec.stream, rec.source, rec.currency) == (
            RevenueStream.RENTAL, RevenueSource.MANUAL_ADJUSTMENT, "USD")
        assert (rec.period_start, rec.period_end) == (local(0, 2), local(24, 2))

    def test_without_busy_hours_it_follows_linked_hours(self, db):
        a, b = rig(db, "Quiet A"), rig(db, "Quiet B")
        mark(db, a)
        mark(db, b, OCT2)
        enter(db, "0", local(0, 1))
        enter(db, "3", local(0, 3))
        # A linked 48 h, B 24 h.
        assert money(db) == {(a.id, OCT1): D(1), (a.id, OCT2): D(1), (b.id, OCT2): D(1)}

    def test_a_start_day_spreads_the_whole_first_figure(self, db, two):
        a, b = two
        entry = enter(db, "9", local(0, 3), start_day=OCT1)
        assert sum(money(db).values()) == D(9)
        assert money(db)[(b.id, OCT2)] == D(2)
        assert salad.entry_out(db, entry)["earned_usd"] == D(9)

    def test_machine_entries_count_first_and_the_account_covers_the_rest(self, db, two):
        a, b = two
        enter(db, "100", local(12, 1), device=a)
        enter(db, "10", local(12, 1))
        enter(db, "105", local(0, 3), device=a)  # A brought 5
        enter(db, "18", local(0, 3))  # the account 8: 3 more, B's
        got = money(db)
        assert got[(a.id, OCT1)] + got[(a.id, OCT2)] == D(5)
        assert got[(b.id, OCT2)] == D(3)
        assert sum(got.values()) == D(8)

    def test_account_entries_split_a_machine_record_at_their_time(self, db, two):
        a, b = two
        enter(db, "100", local(12, 1), device=a)
        enter(db, "107", local(0, 3), device=a)  # A: 3 h Oct 1, 4 h Oct 2 -> 3 + 4
        enter(db, "10", local(12, 1))
        # Up to Oct 2 02:00 A brought 3 + 2 (its Oct 2 record split at 02:00 by its busy hours);
        # the account says 6, so 1 goes to B, never busy then: by its linked hours, 12 h on Oct 1
        # and 2 h on Oct 2. After 02:00 A brought 2 of the account's 5: B's 2 busy hours get 3.
        enter(db, "16", local(2, 2))
        enter(db, "21", local(0, 3))
        got = money(db)
        assert got == {(a.id, OCT1): D(3), (a.id, OCT2): D(4), (b.id, OCT1): D("0.85714286"),
                       (b.id, OCT2): D("3.14285714")}
        assert sum(got.values()) == D(11)  # 7 from A's entries, 4 more from the account's

    def test_refuses_an_entry_that_leaves_the_account_below_its_machines(self, db, two):
        a, _b = two
        enter(db, "100", local(12, 1), device=a)
        enter(db, "10", local(12, 1))
        enter(db, "18", local(0, 3))
        before = money(db)
        with pytest.raises(SaladError) as refused, db.begin_nested():
            enter(db, "110", local(0, 3), device=a)  # A alone would be 10 > the account's 8
        assert refused.value.code == "account_below_machines"
        assert money(db) == before

    def test_void_spreads_the_next_entry_over_the_longer_interval(self, db, two):
        a, b = two
        enter(db, "10", local(12, 1))
        middle = enter(db, "13", local(6, 2))  # A's 3 h + 4 h -> 3
        enter(db, "15", local(0, 3))  # B's 2 h -> 2
        assert money(db) == {(a.id, OCT1): D("1.28571429"), (a.id, OCT2): D("1.71428571"),
                             (b.id, OCT2): D(2)}
        salad.void_entry(db, CTX, middle.id, "typed the wrong figure", now=NOW)
        got = money(db)
        # 5 over A's 7 h and B's 2 h.
        assert got == {(a.id, OCT1): D("1.66666667"), (a.id, OCT2): D("2.22222222"),
                       (b.id, OCT2): D("1.11111111")}
        assert sum(got.values()) == D(5)
        assert row(db, b, OCT2).rental_revenue_actual == D("1.11111111")
        out = salad.entry_out(db, db.get(SaladEntry, middle.id))
        assert out["voided_at"] is not None and out["earned_usd"] is None
        with pytest.raises(SaladError) as again:
            salad.void_entry(db, CTX, middle.id, "twice", now=NOW)
        assert again.value.code == "already_voided"

    def test_an_entry_between_two_others_must_lie_between_their_figures(self, db, two):
        enter(db, "10", local(12, 1))
        enter(db, "20", local(0, 3))
        for figure, code in (("9", "lower_than_previous"), ("21", "higher_than_next")):
            with pytest.raises(SaladError) as refused, db.begin_nested():
                enter(db, figure, local(12, 2))
            assert refused.value.code == code
        enter(db, "15", local(12, 2))
        assert sum(money(db).values()) == D(10)


class TestValidation:
    @pytest.mark.parametrize(("figure", "code"), [
        ("-1", "lifetime_negative"), ("1000000000000", "lifetime_too_large"),
        ("1.000000001", "lifetime_too_many_decimals"),
    ])
    def test_figures(self, db, two, figure, code):
        with pytest.raises(SaladError) as refused:
            enter(db, figure, local(12, 1))
        assert refused.value.code == code

    def test_twelve_integer_digits_are_fine(self, db, two):
        assert enter(db, "999999999999.99999999", local(12, 1)).lifetime_usd == D(
            "999999999999.99999999")

    def test_lower_than_the_previous_entry(self, db, two):
        enter(db, "10", local(12, 1))
        with pytest.raises(SaladError) as refused:
            enter(db, "9.99", local(0, 3))
        assert refused.value.code == "lower_than_previous"

    def test_time(self, db, two):
        with pytest.raises(SaladError) as refused:
            enter(db, "1", NOW + timedelta(hours=1))
        assert refused.value.code == "at_in_future"
        with pytest.raises(SaladError) as naive:
            enter(db, "1", datetime(2026, 10, 2, 12))
        assert naive.value.code == "at_needs_timezone"
        enter(db, "1", local(12, 1))
        with pytest.raises(SaladError) as same:
            enter(db, "2", local(12, 1))
        assert (same.value.code, same.value.status) == ("entry_exists_at", 409)

    def test_a_machine_entry_needs_a_salad_machine_then(self, db, two):
        other = rig(db, "Clore rig")
        with pytest.raises(SaladError) as refused:
            enter(db, "1", local(12, 2), device=other)
        assert refused.value.code == "not_a_salad_machine"
        late = rig(db, "Late")
        mark(db, late, OCT3)
        with pytest.raises(SaladError) as before:
            enter(db, "1", local(12, 2), device=late)
        assert before.value.code == "not_a_salad_machine"

    def test_start_day_only_on_a_first_entry(self, db, two):
        enter(db, "1", local(12, 1))
        with pytest.raises(SaladError) as refused:
            enter(db, "2", local(0, 3), start_day=OCT1)
        assert refused.value.code == "start_day_only_first"
        with pytest.raises(SaladError) as after:
            enter(db, "2", local(12, 2), device=two[0], start_day=OCT3)
        assert after.value.code == "start_day_after_at"

    def test_an_entry_needs_a_machine_to_go_to(self, db):
        enter(db, "1", local(12, 1))
        with pytest.raises(SaladError) as refused:
            enter(db, "2", local(0, 3))
        assert refused.value.code == "no_salad_machine"


# ---------------------------------------------------------------- machines


class TestMachines:
    def test_a_salad_machine_is_a_rental_link_on_the_salad_account(self, db):
        a = rig(db, "Marked")
        link = mark(db, a, OCT2)
        acct = db.get(IntegrationAccount, link.integration_account_id)
        code = db.scalar(select(Platform.code).where(Platform.id == acct.platform_id))
        assert (code, link.role, link.external_id, link.active_from) == (
            "salad", PlatformRole.RENTAL, f"device:{a.id}", OCT2)
        assert acct.is_enabled is False  # never read by the sync pass
        with pytest.raises(SaladError) as twice:
            mark(db, a, OCT3)
        assert (twice.value.code, twice.value.status) == ("already_salad_machine", 409)
        with pytest.raises(SaladError) as future:
            mark(db, rig(db, "Future"), date(2026, 10, 4))
        assert future.value.code == "from_day_in_future"
        asic = Device(name="An ASIC", device_type=DeviceType.ASIC)
        db.add(asic)
        db.flush()
        with pytest.raises(SaladError) as wrong:
            mark(db, asic)
        assert wrong.value.code == "not_a_gpu_machine"

    def test_ending_sets_the_last_day(self, db, two):
        a, _b = two
        enter(db, "1", local(12, 1), device=a)
        enter(db, "2", local(12, 2), device=a)
        with pytest.raises(SaladError) as later:
            salad.end_machine(db, CTX, a.id, OCT1, now=NOW)
        assert later.value.code == "has_later_entries"
        link = salad.end_machine(db, CTX, a.id, OCT2, now=NOW)
        assert link.active_to == OCT2
        assert salad.machine_state(db, a.id, NOW) is None

    def test_the_last_figure_can_be_typed_after_the_end(self, db, two):
        """Read at the end of its Salad time or later: the money goes to its Salad days only."""
        a, _b = two
        enter(db, "1", local(12, 1), device=a)
        salad.end_machine(db, CTX, a.id, OCT2, now=NOW)
        at_end = enter(db, "8", local(0, 3), device=a)  # 7 busy hours: 3 on Oct 1, 4 on Oct 2
        assert money(db) == {(a.id, OCT1): D(3), (a.id, OCT2): D(4)}
        assert row(db, a, OCT2).rental_revenue_actual == D(4)
        with pytest.raises(SaladError) as nothing, db.begin_nested():
            enter(db, "9", local(5, 3), device=a)  # no Salad time since the last entry
        assert nothing.value.code == "no_salad_time"
        salad.void_entry(db, CTX, at_end.id, "read it again", now=NOW)
        enter(db, "15", NOW, device=a)  # typed the day after the end
        assert money(db) == {(a.id, OCT1): D(6), (a.id, OCT2): D(8)}

    def test_its_first_and_only_figure_after_the_end_takes_a_start_day(self, db, two):
        a, _b = two
        salad.end_machine(db, CTX, a.id, OCT2, now=NOW)
        enter(db, "7", NOW, device=a, start_day=OCT1)
        assert money(db) == {(a.id, OCT1): D(3), (a.id, OCT2): D(4)}

    def test_the_page_lists_ended_machines_after_the_others(self, db, two):
        a, b = two
        sample(db)
        gone = rig(db, "Archived")
        mark(db, gone)
        gone.archived_at, gone.status = local(9, 2), DeviceStatus.ARCHIVED
        salad.end_machine(db, CTX, a.id, OCT2, now=NOW)
        db.flush()
        got = salad.overview(db, NOW)["machines"]
        assert [(m["device_id"], m["until"], m["state"], m["rate_source"]) for m in got] == [
            (b.id, None, "stopped", "salad_avg"), (a.id, OCT2, "stopped", None),
            (gone.id, OCT2, "stopped", None)]
        assert got[1]["rate_per_hour"] is None

    def test_a_day_before_the_machine_or_the_books_is_refused(self, db):
        a = rig(db, "Commissioned", commissioned_on=OCT2)
        with pytest.raises(SaladError) as early:
            mark(db, a, OCT1)
        assert early.value.code == "before_commissioned"
        mark(db, a, OCT2)  # the books start on Oct 2
        other = rig(db, "Other")
        with pytest.raises(SaladError) as before:
            mark(db, other, OCT1)
        assert before.value.code == "before_the_books"
        with pytest.raises(SaladError) as start:
            enter(db, "5", local(12, 2), start_day=OCT1)
        assert start.value.code == "before_the_books"
        assert db.scalar(select(func.min(DailyDevicePnl.day))) == OCT2

    def test_one_salad_machine_id_is_one_machine_at_a_time(self, db):
        a, b = rig(db, "First"), rig(db, "Second")
        salad.add_machine(db, CTX, a.id, OCT1, "abc", now=NOW)
        with pytest.raises(SaladError) as taken:
            salad.add_machine(db, CTX, b.id, OCT1, " abc ", now=NOW)
        assert (taken.value.code, taken.value.status) == ("salad_machine_id_taken", 409)
        salad.end_machine(db, CTX, a.id, OCT1, now=NOW)
        salad.add_machine(db, CTX, b.id, OCT2, "abc", now=NOW)  # moved to the other machine

    def test_a_machine_marked_by_mistake_is_unmarked(self, db, two):
        a, b = two
        sample(db)
        salad.refresh_estimates(db, NOW, OCT1)
        assert any(d == a.id for d, _day in money(db, RevenueNature.ESTIMATE))
        assert row(db, a, OCT2).rental_hours == 4
        salad.remove_machine(db, CTX, a.id, now=NOW)
        assert not salad.linked_on(db, a.id, OCT1) and salad.linked_on(db, b.id, OCT1)
        assert all(d == b.id for d, _day in money(db, RevenueNature.ESTIMATE))
        for day in (OCT1, OCT2):  # its busy hours are no longer rental hours
            assert (row(db, a, day).rental_hours, row(db, a, day).rental_revenue_estimate) == (0, 0)
        assert [m["device_id"] for m in salad.overview(db, NOW)["machines"]] == [b.id]
        logged = db.scalars(select(AuditLog).where(
            AuditLog.entity_type == "salad_machine", AuditLog.action == "delete")).one()
        assert logged.old_values["device_id"] == a.id
        with pytest.raises(SaladError) as none:
            salad.remove_machine(db, CTX, a.id, now=NOW)
        assert (none.value.code, none.value.status) == ("not_a_salad_machine", 404)

    def test_a_machine_with_money_or_its_own_entry_stays_marked(self, db, two):
        a, b = two
        enter(db, "0", local(0, 1))
        paid = enter(db, "9", local(0, 3))  # a share each
        own = enter(db, "3", local(0, 3), device=b)
        for dev in (a, b):
            with pytest.raises(SaladError) as refused:
                salad.remove_machine(db, CTX, dev.id, now=NOW)
            assert (refused.value.code, refused.value.status) == ("machine_has_entries", 409)
        salad.void_entry(db, CTX, paid.id, "wrong machine", now=NOW)
        salad.remove_machine(db, CTX, a.id, now=NOW)
        with pytest.raises(SaladError):  # its starting point is still its own
            salad.remove_machine(db, CTX, b.id, now=NOW)
        salad.void_entry(db, CTX, own.id, "wrong machine", now=NOW)
        salad.remove_machine(db, CTX, b.id, now=NOW)


class TestTheBooksHoldEveryCent:
    """Every record lies on a day the books compute for its machine."""

    def books(self, db):
        return db.scalar(select(func.sum(DailyDevicePnl.rental_revenue_actual)))

    def test_not_before_commissioning(self, db):
        a = rig(db, "Late start")
        busy(db, a, local(0, 1), 20)
        busy(db, a, local(0, 2), 4)
        mark(db, a, OCT1)
        a.commissioned_on = OCT2  # put in by the owner afterwards
        db.flush()
        enter(db, "24", local(0, 3), device=a, start_day=OCT1)
        assert money(db) == {(a.id, OCT2): D(24)}
        assert self.books(db) == D(24)

    def test_not_after_archiving(self, db):
        a, b = rig(db, "Stays"), rig(db, "Goes")
        for dev in (a, b):
            mark(db, dev, OCT1)
        b.archived_at, b.status = local(6, 1), DeviceStatus.ARCHIVED  # its Oct 1 is still computed
        db.flush()
        enter(db, "0", local(0, 1))
        enter(db, "30", local(0, 3))  # nobody busy: linked hours, 48 h and 24 h
        assert money(db) == {(a.id, OCT1): D(10), (a.id, OCT2): D(10), (b.id, OCT1): D(10)}
        assert self.books(db) == D(30)


class TestRecompute:
    def test_only_the_days_that_changed(self, db, monkeypatch):
        """The same books as recomputing everything, without touching the days in between."""
        a = rig(db, "Rig")
        for day in (1, 6, 12):
            busy(db, a, local(8, day), 2)
        now = local(12, 14)
        mark(db, a, OCT1, now=now)
        enter(db, "0", local(0, 1), now=now)
        last = enter(db, "6", local(0, 14), now=now)
        ran = []
        real = distribution.recompute_range

        def spy(db, ctx, first, last, now=None):
            ran.append((first.day, last.day))
            return real(db, ctx, first, last, now)

        monkeypatch.setattr(distribution, "recompute_range", spy)
        salad.void_entry(db, CTX, last.id, "typo", now=now)
        enter(db, "9", local(0, 14), now=now)
        assert ran == [(1, 1), (6, 6), (12, 12)] * 2

        def books():
            db.expire_all()
            return [(r.day, r.rental_revenue_actual, r.rental_hours, r.net_profit_actual)
                    for r in db.scalars(select(DailyDevicePnl).order_by(DailyDevicePnl.day))]

        got = books()
        assert len(got) == 14 and sum(r[1] for r in got) == 9
        real(db, CTX, OCT1, date(2026, 10, 14), now)
        assert books() == got
        # Losses carried forward: a day depends on those before it, so the whole span runs.
        db.add(AppSetting(key="loss_policy", value="carry_forward", effective_from=local(0, 1)))
        db.flush()
        ran.clear()
        salad.void_entry(db, CTX, db.scalars(select(SaladEntry).where(
            SaladEntry.lifetime_usd == 9)).one().id, "typo", now=now)
        assert ran == [(1, 14)]

    def test_salad_link_is_not_a_clore_server(self, db, two):
        a, _b = two
        assert not _clore_linked(db, a.id, OCT2)
        clore = db.scalar(select(IntegrationAccount.id).join(
            Platform, Platform.id == IntegrationAccount.platform_id
        ).where(Platform.code == "clore"))
        if clore is None:
            acct = IntegrationAccount(platform_id=db.scalar(select(Platform.id).where(
                Platform.code == "clore")), label="clore test")
            db.add(acct)
            db.flush()
            clore = acct.id
        db.add(DevicePlatformLink(device_id=a.id, integration_account_id=clore,
                                  role=PlatformRole.RENTAL, external_id="srv", active_from=OCT1))
        db.flush()
        assert _clore_linked(db, a.id, OCT2)


def _clore_linked(db, device_id, day):
    """A rental link that isn't Salad's (a Clore server), as the miner control looks for one."""
    from sqlalchemy import or_

    return db.scalar(select(DevicePlatformLink.id).where(
        DevicePlatformLink.device_id == device_id, DevicePlatformLink.role == PlatformRole.RENTAL,
        salad.not_salad_link(), DevicePlatformLink.active_from <= day,
        or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= day),
    ).limit(1)) is not None


# ---------------------------------------------------------------- the engine


class TestEngine:
    def test_busy_hours_on_salad_days_are_rental_hours(self, db):
        a, plain = rig(db, "Salad rig"), rig(db, "Plain rig")
        for dev in (a, plain):
            busy(db, dev, local(10, 1), 2)
            busy(db, dev, local(10, 2), 3)
        mark(db, a, OCT2)
        pool = IntegrationAccount(platform_id=db.scalar(select(Platform.id).where(
            Platform.code == "kryptex")), label="pool for salad test")
        db.add(pool)
        db.flush()
        for h in range(6):  # the pool says RUNNING 09:00-15:00 on Oct 2
            db.add(DeviceStatusSnapshot(integration_account_id=pool.id, external_id="w",
                                        device_id=a.id, captured_at=local(9 + h, 2),
                                        state=OperatingState.RUNNING, online=True))
        db.flush()
        distribution.recompute_range(db, CTX, OCT1, OCT2, NOW)
        day2 = row(db, a, OCT2)
        assert day2.rental_hours == D("3.0000")
        assert day2.mining_hours == D("3.0000")  # RUNNING outside its Salad work only
        assert day2.inputs["salad_busy_hours"] == "3"
        assert day2.inputs["work_hours"]["rental"] == "3"
        assert row(db, a, OCT1).rental_hours == 0  # not a Salad machine yet
        assert row(db, plain, OCT2).rental_hours == 0  # nothing changes for the others

    def test_a_split_computer_keeps_its_salad_money_on_its_machine(self, db):
        host = rig(db, "Computer")
        card = rig(db, "1x RTX 4090", card="RTX 4090", host_device_id=host.id)
        busy(db, host, local(0, 2), 4)
        mark(db, host)
        enter(db, "0", local(12, 1))
        enter(db, "2", local(0, 3))
        distribution.recompute_range(db, CTX, OCT2, OCT2, NOW)
        assert row(db, host, OCT2).rental_revenue_actual == D(2)  # not halved by rental_share
        assert row(db, card, OCT2).rental_revenue_actual == 0


# ---------------------------------------------------------------- estimates


class TestEstimates:
    def test_busy_hours_after_the_last_entry_at_the_cards_rate(self, db):
        a = rig(db, "Est")
        busy(db, a, local(0, 2), 6)
        mark(db, a)
        sample(db)
        enter(db, "5", local(3, 2))
        est = money(db, RevenueNature.ESTIMATE)
        expected = (D(3) * RATE_3090).quantize(D("0.00000001"))
        assert est == {(a.id, OCT2): expected}  # 03:00-06:00 at the 3090's average
        rec = db.scalars(select(RevenueRecord).where(
            RevenueRecord.nature == RevenueNature.ESTIMATE)).one()
        assert rec.source is RevenueSource.RENTAL_SNAPSHOT_ESTIMATE
        assert rec.source_record_id.startswith(f"salad-est:{a.id}:2026-10-02:")
        assert salad.estimate_since_last(db, "gpu") == expected
        assert salad.estimate_since_last(db, "asic") == 0
        day = row(db, a, OCT2)
        assert (day.rental_revenue_estimate, day.rental_revenue_actual) == (expected, 0)

    def test_the_next_entry_replaces_them(self, db):
        a = rig(db, "Est")
        busy(db, a, local(0, 2), 6)
        mark(db, a)
        sample(db)
        enter(db, "5", local(3, 2))
        assert money(db, RevenueNature.ESTIMATE)
        enter(db, "5.4", local(10, 2))
        assert money(db, RevenueNature.ESTIMATE) == {}
        assert money(db) == {(a.id, OCT2): D("0.4")}
        assert salad.estimate_since_last(db, "gpu") == 0
        assert row(db, a, OCT2).rental_revenue_estimate == 0

    def test_rebuilt_by_each_pass(self, db):
        a = rig(db, "Est")
        mark(db, a)
        sample(db)
        enter(db, "5", local(3, 2))
        assert salad.refresh_estimates(db, NOW) is None  # nothing busy yet
        busy(db, a, local(8, 3), 1)
        assert salad.refresh_estimates(db, NOW) == OCT3
        assert sum(money(db, RevenueNature.ESTIMATE).values()) == RATE_3090.quantize(
            D("0.00000001"))
        assert salad.refresh_estimates(db, NOW) is None  # unchanged

    def test_the_sync_pass_rebuilds_them_and_recomputes_the_day(self, db):
        a = rig(db, "Est")
        mark(db, a)
        sample(db)
        enter(db, "5", local(3, 2))
        busy(db, a, local(8, 3), 2)
        later = NOW + timedelta(minutes=15)
        summary = sync.run_pass(db, Settings(_env_file=None, app_env="test",
                                             market_enabled=False),
                                transport=httpx.MockTransport(
                                    lambda _r: httpx.Response(404, json={})),
                                now=later, sleep=lambda _s: None)
        assert summary["recompute"]["to"] == "2026-10-03"
        expected = (D(2) * RATE_3090).quantize(D("0.00000001"))
        assert money(db, RevenueNature.ESTIMATE) == {(a.id, OCT3): expected}
        assert row(db, a, OCT3).rental_revenue_estimate == expected

    def test_no_rate_no_estimate(self, db):
        a = rig(db, "Est", card=None, model="Some unknown card")
        busy(db, a, local(0, 2), 6)
        mark(db, a)
        sample(db)
        assert salad.refresh_estimates(db, NOW) is None
        assert money(db, RevenueNature.ESTIMATE) == {}


# ---------------------------------------------------------------- helpers for the pages


class TestHelpers:
    def test_link_source(self, db):
        s, c, m, n, both = (rig(db, name) for name in ("S", "C", "M", "N", "Both"))
        mark(db, s)
        mark(db, both)
        clore = IntegrationAccount(platform_id=db.scalar(select(Platform.id).where(
            Platform.code == "clore")), label="clore helper test")
        pool = IntegrationAccount(platform_id=db.scalar(select(Platform.id).where(
            Platform.code == "kryptex")), label="pool helper test")
        db.add_all([clore, pool])
        db.flush()
        for dev, acct, role in ((c, clore, PlatformRole.RENTAL), (both, clore, PlatformRole.RENTAL),
                                (m, pool, PlatformRole.MINING)):
            db.add(DevicePlatformLink(device_id=dev.id, integration_account_id=acct.id,
                                      role=role, external_id=dev.name, active_from=OCT1))
        db.flush()
        assert salad.link_source(db, [s.id, c.id, m.id, n.id, both.id], OCT2) == {
            s.id: "salad", c.id: "clore", m.id: "mining", n.id: "none", both.id: "salad"}
        salad.end_machine(db, CTX, s.id, OCT1, now=NOW)
        assert salad.link_source(db, [s.id], OCT2) == {s.id: "none"}
        assert salad.link_source(db, [s.id], OCT1) == {s.id: "salad"}

    def test_machine_state(self, db):
        a, other = rig(db, "State"), rig(db, "Other")
        mark(db, a)
        assert salad.machine_state(db, other.id, NOW) is None
        assert salad.machine_state(db, a.id, NOW) == "stopped"
        busy(db, a, NOW - timedelta(minutes=20), 0.25)  # last reading 10 minutes ago, busy
        assert salad.machine_state(db, a.id, NOW) == "stopped"
        busy(db, a, NOW - timedelta(minutes=4), 0.05, util=3, watts=60)
        assert salad.machine_state(db, a.id, NOW) == "idle"
        busy(db, a, NOW - timedelta(minutes=1), 0.01)
        assert salad.machine_state(db, a.id, NOW) == "salad"

    def test_rate_now(self, db):
        a = rig(db, "Rate")
        plain = rig(db, "Model only", card=None, model="NVIDIA GeForce RTX 4090")
        unknown = rig(db, "Unknown", card=None)
        assert salad.rate_now(db, a.id, NOW) is None  # nothing read yet
        sample(db, NOW - timedelta(hours=2), **{"NVIDIA GeForce RTX 3090": "0.09"})
        sample(db, **{"NVIDIA GeForce RTX 3090": RATE_3090,
                      "NVIDIA GeForce RTX 3090 Ti": "0.12", "NVIDIA GeForce RTX 4090": "0.16"})
        assert salad.rate_now(db, a.id, NOW) == RATE_3090  # the latest reading, not the Ti
        assert salad.rate_now(db, plain.id, NOW) == D("0.16")
        assert salad.rate_now(db, unknown.id, NOW) is None

    def test_overview(self, db, two):
        a, _b = two
        sample(db)
        enter(db, "10", local(12, 1))
        enter(db, "12.5", local(0, 3))
        got = salad.overview(db, NOW)
        assert [m["device_id"] for m in got["machines"]] == [a.id, _b.id]
        machine = got["machines"][0]
        assert (machine["model"], machine["rate_per_hour"], machine["rate_source"],
                machine["salad_machine_id"], machine["since"]) == (
            "RTX 3090", RATE_3090, "salad_avg", None, OCT1)
        assert [e["earned_usd"] for e in got["entries"]] == [D("2.5"), 0]
        assert got["last_entry_at"] == local(0, 3)
        assert got["demand"]["count"] == 1
        assert db.scalar(select(func.count()).select_from(SaladEntry)) == 2

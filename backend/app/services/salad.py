"""Salad (salad.md): machines rented out by the hour through Salad's chef app, the owner's
lifetime-earnings entries turned into rental revenue, estimates after the last entry, and the
panel's own history of Salad's public demand monitor.

The panel never signs in to Salad, never keeps a Salad cookie and never calls an account endpoint:
Salad's chef terms forbid automated use of the site. What Salad paid is what the owner reads in the
app («إجمالي الأرباح», lifetime earnings, USD) and types in.

- A Salad machine is a rental link (`DevicePlatformLink`, role rental) on the one Salad account,
  for whole accounting days (`active_from` .. `active_to`). Ending it sets `active_to`. Only the
  days the books compute for the machine count: none before its commissioning, none after the day
  it was archived (`accounting.devices_active_on`), so no money goes to a day nobody adds up.
- Busy: the machine's own readings show a card working (the engine's rule, `busy.
  is_busy`). On a Salad machine's days its busy hours are rental hours (`busy_on`, called by
  `accounting.compute_device_day`).
- An entry is Salad's lifetime figure at `at`, for the account or for one machine (its scope).
  It adds the figure less the previous live entry of its scope, earned over (previous at, at].
  The first entry of a scope is the starting point and adds nothing, unless it has a start day:
  then the whole figure was earned from that day on.
- A machine's entry may be read at any time from its first Salad day on, also after its Salad time
  ended (its last figure, typed late): what it added goes to the machine's Salad time since its
  previous entry, never to a day after the end. With no Salad time left since then, it is refused.
- That money is actual rental revenue (`MANUAL_ADJUSTMENT`: the owner's own figure, USD, platform
  salad): one record per (entry, machine, accounting day), weighted by the machine's busy hours
  that day inside the interval, or by its linked hours when it was never seen busy in it. Parts go
  through `allocate` at 8 decimals, so an entry's records add up to it exactly.
- A machine entry covers its machine. An account entry covers the machines that have no machine
  entries for that time: what the machine entries already brought in the same time comes off its
  figure first (each of their records split at the account entry's times, by busy hours), and the
  rest is spread over the machines not covered (over every Salad machine when all are covered).
  A change that would leave an account interval below what its machine entries brought is refused.
- After the last entry covering a machine, its busy hours are valued at the latest avgEarningRate
  of its card model on the demand monitor: estimate records (`RENTAL_SNAPSHOT_ESTIMATE`, nature
  estimate, never in the partners' dues), one per (machine, day, last entry), rebuilt by each sync
  pass for the days it recomputes. A new entry deletes them: its actual money covers those hours.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any

import httpx
from sqlalchemy import Select, delete, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.core.money import ZERO, allocate, to_decimal
from app.core.timeutil import (
    clip_intervals,
    ensure_aware,
    hours_between,
    merge_intervals,
    subtract_intervals,
    utcnow,
)
from app.integrations import salad as salad_api
from app.integrations.base import make_client
from app.models import (
    AppSetting,
    DailyDevicePnl,
    Device,
    DeviceGpu,
    DevicePlatformLink,
    GpuModel,
    IntegrationAccount,
    Platform,
    RevenueRecord,
    SaladDemandSample,
    SaladEntry,
    TelemetryReading,
    User,
)
from app.models.common import DeviceType, PlatformRole, RevenueNature, RevenueSource, RevenueStream
from app.services import accounting, audit, busy, distribution
from app.services import settings as cfg_service
from app.services.audit import AuditContext

log = logging.getLogger(__name__)

CODE = "salad"
ACTUAL = accounting.SALAD_ACTUAL  # "salad:{entry}:{device}:{day}"
ESTIMATE = accounting.SALAD_ESTIMATE  # "salad-est:{device}:{day}:{last entry}"
Q = accounting.STORE_QUANTUM
# The sync pass runs every 15 minutes: never twice within 55 minutes reads the list once an hour
# even when a pass starts a few seconds early (as market.EVERY).
SAMPLE_EVERY = timedelta(minutes=55)
KEEP = timedelta(days=400)
ESTIMATE_DAYS = 7  # the days each sync pass recomputes (sync.RECOMPUTE_DAYS)
BACKFILL_DAYS = 92  # how far back a change rebuilds estimates (as distribution.refresh_from)
MAX_LIFETIME = Decimal(10) ** 12  # at most 12 integer digits
CLOCK_SKEW = timedelta(minutes=2)  # a browser clock a little ahead is "now", not the future
FAR = datetime(9999, 1, 1, tzinfo=UTC)
RANGES = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30),
          "180d": timedelta(days=180), "365d": timedelta(days=365)}
# After Salad refuses the panel (401, 403, 429) it is left alone for half a day.
BLOCKED_WAIT = timedelta(hours=12)
DAILY_FROM = timedelta(days=31)  # longer ranges show one point a day

Interval = tuple[datetime, datetime]


class SaladError(ValueError):
    """Refused. `code` is what the page shows, `status` the HTTP status."""

    def __init__(self, code: str, status: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


# ---------------------------------------------------------------- platform, account, links


def _salad_accounts() -> Select[tuple[int]]:
    return select(IntegrationAccount.id).join(
        Platform, Platform.id == IntegrationAccount.platform_id).where(Platform.code == CODE)


def not_salad_link() -> Any:
    """Where "a rental link" means a Clore server (the hashrate estimate, the local agent's
    machine, the Clore wallet's project): a Salad link is not one."""
    return DevicePlatformLink.integration_account_id.not_in(_salad_accounts())


def platform_id(db: Session) -> int:
    found = db.scalar(select(Platform.id).where(Platform.code == CODE))
    if found is None:
        raise RuntimeError("platform 'salad' missing: run the migrations")
    return found


def account(db: Session, create: bool = False) -> IntegrationAccount | None:
    """The one Salad account. It is never read by the sync pass (nothing to sign in to), so it is
    kept disabled: it doesn't count among the accounts the sync status reports."""
    found = db.scalars(select(IntegrationAccount).where(
        IntegrationAccount.id.in_(_salad_accounts())).order_by(IntegrationAccount.id).limit(1)
    ).first()
    if found is not None or not create:
        return found
    found = IntegrationAccount(platform_id=platform_id(db), label="Salad", is_enabled=False,
                               config={"entered_by_hand": True})
    db.add(found)
    db.flush()
    return found


def _links(db: Session, device_ids: Iterable[int] | None = None) -> list[DevicePlatformLink]:
    query = select(DevicePlatformLink).where(
        DevicePlatformLink.integration_account_id.in_(_salad_accounts()),
        DevicePlatformLink.role == PlatformRole.RENTAL)
    if device_ids is not None:
        query = query.where(DevicePlatformLink.device_id.in_(list(device_ids) or [-1]))
    return list(db.scalars(query.order_by(DevicePlatformLink.device_id,
                                          DevicePlatformLink.active_from)))


def _active_on(link: DevicePlatformLink, day: date) -> bool:
    return link.active_from <= day and (link.active_to is None or link.active_to >= day)


def linked_on(db: Session, device_id: int, day: date) -> bool:
    """A Salad machine on `day`."""
    return any(_active_on(link, day) for link in _links(db, [device_id]))


def busy_on(db: Session, device_id: int, day: date, readings: list[TelemetryReading],
            start: datetime, horizon: datetime, rate: Any) -> list[Interval]:
    """The engine's hook: when a Salad machine worked on `day` (its readings, the engine's busy
    rule). These are rental hours. Nothing for a day it isn't a Salad machine."""
    if not linked_on(db, device_id, day):
        return []
    return accounting._busy_intervals(  # noqa: SLF001 - the engine's own rule
        readings, start, horizon, busy.busy_threshold_watts(rate))


def link_source(db: Session, device_ids: Iterable[int], day: date) -> dict[int, str]:
    """Where each machine earns on `day`: "salad" with a Salad link, else "clore" with a rental
    link (Clore is the other rental platform), else "mining" with a pool link, else "none"."""
    ids = list(device_ids)
    out = {d: "none" for d in ids}
    if not ids:
        return out
    rank = {"none": 0, "mining": 1, "clore": 2, "salad": 3}
    rows = db.execute(
        select(DevicePlatformLink.device_id, DevicePlatformLink.role, Platform.code)
        .join(IntegrationAccount,
              IntegrationAccount.id == DevicePlatformLink.integration_account_id)
        .join(Platform, Platform.id == IntegrationAccount.platform_id)
        .where(DevicePlatformLink.device_id.in_(ids), DevicePlatformLink.active_from <= day,
               or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= day))
    ).all()
    for device_id, role, code in rows:
        if role == PlatformRole.RENTAL:
            found = "salad" if code == CODE else "clore"
        else:
            found = "mining"
        if rank[found] > rank[out[device_id]]:
            out[device_id] = found
    return out


def machine_state(db: Session, device_id: int, now: datetime | None = None) -> str | None:
    """"salad" while its latest readings (within the "mark offline after" setting,
    `settings.offline_after`) show it busy, "idle" when they show it on but not busy, "stopped"
    with no reading that long. None: not a Salad machine today."""
    now = now or utcnow()
    day = accounting.business_day(db, now)
    if not linked_on(db, device_id, day):
        return None
    since = now - cfg_service.offline_after(db, now)
    readings = db.scalars(select(TelemetryReading).where(
        TelemetryReading.device_id == device_id, TelemetryReading.measured_at > since,
        TelemetryReading.measured_at <= now).order_by(TelemetryReading.measured_at)).all()
    if not readings:
        return "stopped"
    latest = {r.gpu_index: r for r in readings}  # each card's (or the machine's) last word
    threshold = busy.busy_threshold_watts(cfg_service.device_rate_on(db, device_id,
                                                                                  day))
    return "salad" if any(busy.is_busy(r, threshold)
                          for r in latest.values()) else "idle"


# ---------------------------------------------------------------- demand monitor


def latest_sample(db: Session, now: datetime | None = None) -> list[SaladDemandSample]:
    """The rows of the newest reading (at or before `now`), in Salad's order."""
    query = select(func.max(SaladDemandSample.taken_at))
    if now is not None:
        query = query.where(SaladDemandSample.taken_at <= now)
    taken = db.scalar(query)
    if taken is None:
        return []
    return list(db.scalars(select(SaladDemandSample).where(
        SaladDemandSample.taken_at == taken).order_by(SaladDemandSample.id)))


def demand_pct(utilization: Decimal | None) -> Decimal | None:
    """What the page shows: utilization kept within 0..100 (Salad's figure can pass 100)."""
    if utilization is None:
        return None
    return min(Decimal(100), max(ZERO, utilization))


def _wait(db: Session, now: datetime) -> str | None:
    """Why the demand list isn't asked for now; None when it may be. It looks at the last attempt,
    not only the last reading: a failed or empty answer counts too."""
    acct = account(db)
    notes = acct.config if acct is not None else {}
    until = notes.get("demand_blocked_until")
    if until is not None and now < datetime.fromisoformat(until):
        return "refused by Salad, waiting"
    last = db.scalar(select(func.max(SaladDemandSample.taken_at)))
    tried = notes.get("demand_tried_at")
    if tried is not None:
        tried = datetime.fromisoformat(tried)
        last = tried if last is None else max(last, tried)
    if last is not None and now - last < SAMPLE_EVERY:
        return "read less than an hour ago"
    return None


def _note(db: Session, **notes: datetime | None) -> None:
    """Kept on the Salad account (made here if no machine was marked yet)."""
    if account(db) is None:
        _lock(db)  # an owner marking the first machine right now makes the same one account
    acct = account(db, create=True)
    assert acct is not None
    acct.config = {**acct.config, **{k: v.isoformat() if v else None for k, v in notes.items()}}
    db.flush()


def _read_demand(db: Session, now: datetime, transport: httpx.BaseTransport | None,
                 sleep: Callable[[float], None]) -> dict[str, Any]:
    """One request. Every row is kept as sent; readings older than 400 days go. Its own client:
    nothing is shared with the platform clients (no cookie can ride along)."""
    with make_client(transport) as http:
        rows = salad_api.fetch(http, sleep)
    for row in rows:
        db.add(SaladDemandSample(
            taken_at=now, name=row.name, display_name=row.display_name, tier=row.tier,
            tier_name=row.tier_name, utilization_pct=_bounded(row.utilization_pct, 10**8),
            avg_rate=_bounded(row.avg, 10**20), top25_rate=_bounded(row.top25, 10**20),
            min_rate=_bounded(row.min, 10**20), max_rate=_bounded(row.max, 10**20),
            ram_gb=row.ram_gb, variant_names=list(row.variant_names)))
    pruned = db.execute(delete(SaladDemandSample).where(
        SaladDemandSample.taken_at < now - KEEP)).rowcount
    db.flush()
    return {"gpus": len(rows), "pruned": pruned}


def collect_demand(db: Session, now: datetime, transport: httpx.BaseTransport | None = None,
                   sleep: Callable[[float], None] = time.sleep, force: bool = False
                   ) -> dict[str, Any]:
    """One read of the public demand list, unless one was tried in the last 55 minutes."""
    if not force and (why := _wait(db, now)) is not None:
        return {"skipped": why}
    _note(db, demand_tried_at=now)
    return _read_demand(db, now, transport, sleep)


def _bounded(value: Decimal | None, limit: int) -> Decimal | None:
    """A figure the column can't hold is dropped rather than failing the whole reading."""
    return value if value is not None and abs(value) < limit else None


def collect_guarded(db: Session, now: datetime, transport: httpx.BaseTransport | None = None,
                    sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """`collect_demand` for the sync pass: a failure is logged and left behind. The attempt is
    committed before the request, so whatever happens to it the next one is an hour away (half a
    day after a refusal)."""
    try:
        if (why := _wait(db, now)) is not None:
            return {"skipped": why}
        with db.begin_nested():
            _note(db, demand_tried_at=now)
        db.commit()
        with db.begin_nested():  # a failure takes back only what this step wrote
            result = _read_demand(db, now, transport, sleep)
    except Exception as exc:  # noqa: BLE001 - Salad must never stop the pass
        kind = getattr(exc, "kind", type(exc).__name__)
        log.warning("salad demand monitor not read: %s", type(exc).__name__)
        if kind == "blocked":
            _note(db, demand_blocked_until=now + BLOCKED_WAIT)
            db.commit()
        return {"error": kind}
    db.commit()
    return result


def _card_names(db: Session, device_ids: Iterable[int]) -> dict[int, list[tuple[int | None, str]]]:
    """Each machine's card models now ((gpu model id, name)); its own model name when it has no
    card on record."""
    ids = list(device_ids)
    out: dict[int, list[tuple[int | None, str]]] = defaultdict(list)
    for device_id, model_id, name in db.execute(
        select(DeviceGpu.device_id, GpuModel.id, GpuModel.model_name)
        .join(GpuModel, GpuModel.id == DeviceGpu.gpu_model_id)
        .where(DeviceGpu.device_id.in_(ids or [-1]), DeviceGpu.removed_on.is_(None))
        .order_by(DeviceGpu.device_id, DeviceGpu.slot)
    ):
        out[device_id].append((model_id, name))
    for device in db.scalars(select(Device).where(Device.id.in_(ids or [-1]))):
        if not out.get(device.id) and device.model:
            out[device.id].append((None, device.model))
    return dict(out)


def _rate(names: list[tuple[int | None, str]], rows: list[SaladDemandSample]
          ) -> tuple[Decimal | None, SaladDemandSample | None]:
    """The machine's $/hour while busy: Salad runs one GPU per machine, so the best-paid of its
    cards' classes."""
    best: tuple[Decimal | None, SaladDemandSample | None] = (None, None)
    for _model_id, name in names:
        row = salad_api.match(name, rows)
        if row is not None and row.avg_rate is not None and (
                best[0] is None or row.avg_rate > best[0]):
            best = (row.avg_rate, row)
    return best


def rate_now(db: Session, device_id: int, now: datetime | None = None) -> Decimal | None:
    """$/hour while busy: the latest avgEarningRate of the machine's card model on Salad's demand
    monitor. None when no reading names its model."""
    rows = latest_sample(db, now)
    if not rows:
        return None
    return _rate(_card_names(db, [device_id]).get(device_id, []), rows)[0]


# ---------------------------------------------------------------- days, links and busy hours


class _Clock:
    """Accounting days for one run: each day's bounds read once."""

    def __init__(self, db: Session, now: datetime) -> None:
        self.db, self.now = db, now
        self.day_of = accounting.day_reader(db)
        self._bounds: dict[date, Interval] = {}

    def bounds(self, day: date) -> Interval:
        if day not in self._bounds:
            ctx = accounting.make_day_context(self.db, day, self.now)
            self._bounds[day] = (ctx.start, ctx.end)
        return self._bounds[day]

    def days(self, lo: datetime, hi: datetime) -> list[tuple[date, datetime, datetime]]:
        """The accounting days meeting [lo, hi)."""
        out: list[tuple[date, datetime, datetime]] = []
        if hi <= lo:
            return out
        day = self.day_of(lo)
        while True:
            start, end = self.bounds(day)
            if start >= hi:
                return out
            out.append((day, start, end))
            day += timedelta(days=1)


class _Busy:
    """A machine's busy time per accounting day (the engine's rule), read once per run."""

    def __init__(self, db: Session, clock: _Clock) -> None:
        self.db, self.clock = db, clock
        self._cache: dict[tuple[int, date], list[Interval]] = {}

    def get(self, device_id: int, day: date) -> list[Interval]:
        key = (device_id, day)
        if key not in self._cache:
            start, end = self.clock.bounds(day)
            horizon = min(end, self.clock.now)
            found: list[Interval] = []
            if horizon > start:
                readings = list(self.db.scalars(select(TelemetryReading).where(
                    TelemetryReading.device_id == device_id,
                    TelemetryReading.measured_at >= start - accounting.TELEMETRY_MAX_GAP,
                    TelemetryReading.measured_at < end)))
                rate = cfg_service.device_rate_on(self.db, device_id, day)
                found = accounting._busy_intervals(  # noqa: SLF001 - the engine's own rule
                    readings, start, horizon, busy.busy_threshold_watts(rate))
            self._cache[key] = found
        return self._cache[key]


def _link_time(db: Session, clock: _Clock) -> dict[int, list[Interval]]:
    """Each Salad machine's linked time, from the start of its first day to the end of its last,
    within the days the books compute for it (`accounting.devices_active_on`): money on any other
    day would be in no figure."""
    out: dict[int, list[Interval]] = defaultdict(list)
    links = _links(db)
    service = {d: (first, archived) for d, first, archived in db.execute(
        select(Device.id, Device.commissioned_on, Device.archived_at)
        .where(Device.id.in_({link.device_id for link in links} or [-1])))}
    for link in links:
        start = clock.bounds(link.active_from)[0]
        end = clock.bounds(link.active_to)[1] if link.active_to is not None else FAR
        commissioned, archived = service[link.device_id]
        if commissioned is not None:
            start = max(start, clock.bounds(commissioned)[0])
        if archived is not None:
            day_start, day_end = clock.bounds(clock.day_of(archived))
            end = min(end, day_end if archived > day_start else day_start)
        if end > start:
            out[link.device_id].append((start, end))
    return {d: merge_intervals(ivs) for d, ivs in out.items()}


def _hours(intervals: list[Interval]) -> Decimal:
    return sum((hours_between(s, e) for s, e in merge_intervals(intervals)), ZERO)


def _q(value: Decimal) -> Decimal:
    return value.quantize(Q, rounding=ROUND_HALF_EVEN)


# ---------------------------------------------------------------- entries and their spread


@dataclass
class _Span:
    """What one live entry brought: `money` over (lo, entry.at]. `lo` is None for a first entry
    without a start day (the starting point)."""

    entry: SaladEntry
    lo: datetime | None
    money: Decimal

    @property
    def hi(self) -> datetime:
        return self.entry.at


def _live(db: Session) -> dict[int | None, list[SaladEntry]]:
    out: dict[int | None, list[SaladEntry]] = defaultdict(list)
    for entry in db.scalars(select(SaladEntry).where(SaladEntry.voided_at.is_(None))
                            .order_by(SaladEntry.at, SaladEntry.id)):
        out[entry.device_id].append(entry)
    return dict(out)


def _spans(chain: list[SaladEntry], clock: _Clock) -> list[_Span]:
    out: list[_Span] = []
    for i, entry in enumerate(chain):
        if i:
            prev = chain[i - 1]
            out.append(_Span(entry, prev.at, entry.lifetime_usd - prev.lifetime_usd))
        elif entry.start_day is not None:
            out.append(_Span(entry, clock.bounds(entry.start_day)[0], entry.lifetime_usd))
        else:
            out.append(_Span(entry, None, ZERO))
    return out


def _coverage(spans: list[_Span]) -> Interval | None:
    """The time a scope's entries account for: from its first entry (or start day) to its last."""
    if not spans:
        return None
    lo = spans[0].lo if spans[0].lo is not None else spans[0].hi
    return (lo, spans[-1].hi) if spans[-1].hi > lo else None


def _actual_id(entry_id: int, device_id: int, day: date) -> str:
    return f"{ACTUAL}{entry_id}:{device_id}:{day.isoformat()}"


def _estimate_id(device_id: int, day: date, last_entry: int) -> str:
    return f"{ESTIMATE}{device_id}:{day.isoformat()}:{last_entry}"


def _parse(source_id: str) -> tuple[int, int, date]:
    """An actual record's (entry, device, day); an estimate's (device, last entry, day)."""
    a, b, c = source_id.split(":", 1)[1].split(":")
    if source_id.startswith(ESTIMATE):
        return int(a), int(c), date.fromisoformat(b)  # (device, last entry, day)
    return int(a), int(b), date.fromisoformat(c)  # (entry, device, day)


class _Spreader:
    """Rebuilds the actual records of the entries whose intervals reach past a moment."""

    def __init__(self, db: Session, now: datetime) -> None:
        self.db, self.now = db, now
        self.clock = _Clock(db, now)
        self.busy = _Busy(db, self.clock)
        self.links = _link_time(db, self.clock)

    def slices(self, device_id: int, lo: datetime, hi: datetime,
               without: Interval | None = None) -> dict[tuple[int, date], list[Interval]]:
        """The machine's linked time in [lo, hi) per accounting day, less `without`."""
        out: dict[tuple[int, date], list[Interval]] = {}
        linked = clip_intervals(self.links.get(device_id, []), lo, min(hi, self.now))
        if not linked:
            return out
        for day, start, end in self.clock.days(linked[0][0], linked[-1][1]):
            part = clip_intervals(linked, start, end)
            if without is not None:
                part = subtract_intervals(part, [without])
            if part:
                out[(device_id, day)] = part
        return out

    def spread(self, money: Decimal, slices: dict[tuple[int, date], list[Interval]]
               ) -> dict[tuple[int, date], tuple[Decimal, Interval]] | None:
        """`money` over the slices by busy hours, else by linked hours. None: no time at all."""
        weights = {k: _hours(accounting.intersect_intervals(self.busy.get(*k), part))
                   for k, part in slices.items()}
        if sum(weights.values(), ZERO) == 0:
            weights = {k: _hours(part) for k, part in slices.items()}
        if sum(weights.values(), ZERO) == 0:
            return None
        parts = allocate(money, weights, quantum=Q)
        return {k: (amount, (slices[k][0][0], slices[k][-1][1]))
                for k, amount in parts.items() if amount != 0}

    def split(self, rec: RevenueRecord, cuts: list[datetime]) -> list[tuple[Interval, Decimal]]:
        """A machine record's amount over the pieces of its period between `cuts`, by the
        machine's busy hours (by time when it was never busy then)."""
        lo, hi = rec.period_start, rec.period_end
        inner = sorted({c for c in cuts if lo < c < hi})
        if not inner:
            return [((lo, hi), rec.usd_net_amount)]
        edges = [lo, *inner, hi]
        pieces = list(zip(edges, edges[1:], strict=False))
        busy = self.busy.get(rec.device_id, self.clock.day_of(lo))
        weights = {p: _hours(accounting.intersect_intervals(busy, [p])) for p in pieces}
        if sum(weights.values(), ZERO) == 0:
            weights = {p: hours_between(*p) for p in pieces}
        parts = allocate(rec.usd_net_amount, weights, quantum=Q)
        return [(p, parts[p]) for p in pieces]


def respread(db: Session, lo: datetime, now: datetime) -> set[date]:
    """Rebuild the actual records of every live entry whose interval ends after `lo`, and drop
    those of voided entries. Machine entries first, then the account entries their time reaches.
    Returns the accounting days whose records changed. Raises SaladError when the result would
    leave an account interval below its machine entries, or money with no Salad time to go to."""
    acct = account(db, create=True)
    pid = platform_id(db)
    run = _Spreader(db, now)
    chains = _live(db)
    spans = {scope: _spans(chain, run.clock) for scope, chain in chains.items()}
    machine = [s for scope, ss in spans.items() if scope is not None for s in ss if s.hi > lo]
    lo_account = min([lo] + [s.lo for s in machine if s.lo is not None])
    account_spans = spans.get(None, [])
    redo = [s for s in account_spans if s.hi > lo_account]
    rebuilt = {s.entry.id for s in machine + redo}
    live = {e.id for chain in chains.values() for e in chain}
    changed: set[date] = set()
    for rec in db.scalars(select(RevenueRecord).where(
            RevenueRecord.platform_id == pid, RevenueRecord.source_record_id.like(f"{ACTUAL}%"))):
        entry_id, _device, day = _parse(rec.source_record_id)
        if entry_id in rebuilt or entry_id not in live:
            changed.add(day)
            db.delete(rec)
    db.flush()

    def add(entry: SaladEntry, parts: dict[tuple[int, date], tuple[Decimal, Interval]]) -> None:
        for (device_id, day), (amount, (start, end)) in parts.items():
            db.add(RevenueRecord(
                platform_id=pid, integration_account_id=acct.id,
                source_record_id=_actual_id(entry.id, device_id, day), device_id=device_id,
                stream=RevenueStream.RENTAL, nature=RevenueNature.ACTUAL,
                source=RevenueSource.MANUAL_ADJUSTMENT, period_start=start, period_end=end,
                currency="USD", gross_amount=amount, fee_amount=ZERO, net_amount=amount,
                usd_net_amount=amount, created_by=entry.created_by,
                notes=f"Salad lifetime {entry.lifetime_usd} USD at {entry.at.isoformat()}"))
            changed.add(day)

    for span in machine:
        if span.lo is None or span.money == 0:
            continue
        parts = run.spread(span.money, run.slices(span.entry.device_id, span.lo, span.hi))
        if parts is None:
            raise SaladError("no_salad_time")
        add(span.entry, parts)
    db.flush()
    if not redo:
        return changed

    # What the machine entries brought inside each account interval.
    windows = [s for s in account_spans if s.lo is not None]
    cuts = sorted({s.lo for s in windows} | {s.hi for s in windows})
    by_scope = {e.id: e.device_id for chain in chains.values() for e in chain}
    brought: dict[int, Decimal] = defaultdict(lambda: ZERO)
    first_lo = min(s.lo for s in redo if s.lo is not None) if any(
        s.lo is not None for s in redo) else None
    if first_lo is not None:
        for rec in db.scalars(select(RevenueRecord).where(
                RevenueRecord.platform_id == pid,
                RevenueRecord.source_record_id.like(f"{ACTUAL}%"),
                RevenueRecord.period_end > first_lo)):
            if by_scope.get(_parse(rec.source_record_id)[0]) is None:
                continue  # an account entry's own record
            for (start, end), amount in run.split(rec, cuts):
                for s in windows:
                    if s.lo <= start and end <= s.hi:
                        brought[s.entry.id] += amount
                        break
    covered = {d: _coverage(ss) for d, ss in spans.items() if d is not None}
    for span in redo:
        if span.lo is None:
            continue
        rest = span.money - brought[span.entry.id]
        if rest < 0:
            raise SaladError("account_below_machines")
        if rest == 0:
            continue
        uncovered: dict[tuple[int, date], list[Interval]] = {}
        everyone: dict[tuple[int, date], list[Interval]] = {}
        for device_id in run.links:
            uncovered.update(run.slices(device_id, span.lo, span.hi, covered.get(device_id)))
            everyone.update(run.slices(device_id, span.lo, span.hi))
        parts = run.spread(rest, uncovered) if uncovered else None
        if parts is None:  # every machine had its own entries then: the rest is everyone's
            parts = run.spread(rest, everyone)
        if parts is None:
            raise SaladError("no_salad_machine")
        add(span.entry, parts)
    db.flush()
    return changed


# ---------------------------------------------------------------- estimates


def refresh_estimates(db: Session, now: datetime, since: date | None = None) -> date | None:
    """`_rebuild_estimates`, answering with the earliest day whose records changed."""
    return min(_rebuild_estimates(db, now, since), default=None)


def _rebuild_estimates(db: Session, now: datetime, since: date | None = None) -> set[date]:
    """Rebuild the estimate records of the days from `since` (default: the days the sync pass
    recomputes) to today: each Salad machine's busy hours after the last entry covering it, at its
    card model's latest avgEarningRate. Estimates of an older last entry go, whatever their day.
    Returns the days whose records changed."""
    acct = account(db)
    if acct is None:
        return set()  # no Salad machine was ever marked
    pid = platform_id(db)
    clock = _Clock(db, now)
    busy = _Busy(db, clock)
    today = clock.day_of(now)
    first = since if since is not None else today - timedelta(days=ESTIMATE_DAYS)
    first = max(first, today - timedelta(days=BACKFILL_DAYS))
    window = clock.bounds(first)[0]
    links = _link_time(db, clock)
    chains = _live(db)
    rows = latest_sample(db, now)
    names = _card_names(db, links)
    account_last = chains.get(None, [None])[-1]
    epochs: dict[int, int] = {}
    wanted: dict[str, tuple[int, date, Interval, Decimal, Decimal, Decimal]] = {}
    for device_id, linked in links.items():
        own_last = chains.get(device_id, [None])[-1]
        last = max((e for e in (account_last, own_last) if e is not None),
                   key=lambda e: e.at, default=None)
        epochs[device_id] = last.id if last is not None else 0
        rate, _row = _rate(names.get(device_id, []), rows)
        if not rate:
            continue
        lo = max(window, last.at) if last is not None else window
        for day, start, end in clock.days(lo, now):
            part = clip_intervals(linked, max(lo, start), min(end, now))
            if not part:
                continue
            worked = accounting.intersect_intervals(busy.get(device_id, day), part)
            hours = _hours(worked)
            amount = _q(hours * rate)
            if amount > 0:
                wanted[_estimate_id(device_id, day, epochs[device_id])] = (
                    device_id, day, (worked[0][0], worked[-1][1]), amount, hours, rate)
    marks: dict[int, list[DevicePlatformLink]] = defaultdict(list)
    for link in _links(db):
        marks[link.device_id].append(link)
    changed: set[date] = set()
    for rec in db.scalars(select(RevenueRecord).where(
            RevenueRecord.platform_id == pid,
            RevenueRecord.source_record_id.like(f"{ESTIMATE}%"))):
        device_id, epoch, day = _parse(rec.source_record_id)
        found = wanted.pop(rec.source_record_id, None)
        if found is not None:
            _, _, (start, end), amount, hours, rate = found
            if (rec.usd_net_amount, rec.period_start, rec.period_end) != (amount, start, end):
                rec.gross_amount = rec.net_amount = rec.usd_net_amount = amount
                rec.period_start, rec.period_end = start, end
                rec.notes = _estimate_note(hours, rate)
                changed.add(day)
        elif (epoch != epochs.get(device_id) or day >= first
              or not any(_active_on(link, day) for link in marks[device_id])):
            db.delete(rec)
            changed.add(day)
        # else: an older day after the same last entry, kept as it was valued
    for source_id, (device_id, day, (start, end), amount, hours, rate) in wanted.items():
        db.add(RevenueRecord(
            platform_id=pid, integration_account_id=acct.id, source_record_id=source_id,
            device_id=device_id, stream=RevenueStream.RENTAL, nature=RevenueNature.ESTIMATE,
            source=RevenueSource.RENTAL_SNAPSHOT_ESTIMATE, period_start=start, period_end=end,
            currency="USD", gross_amount=amount, fee_amount=ZERO, net_amount=amount,
            usd_net_amount=amount, notes=_estimate_note(hours, rate)))
        changed.add(day)
    db.flush()
    return changed


def _estimate_note(hours: Decimal, rate: Decimal) -> str:
    return f"Salad estimate: {hours.normalize():f} busy h x {rate.normalize():f} USD/h (avg)"


def refresh_guarded(db: Session, now: datetime) -> date | None:
    """`refresh_estimates` for the sync pass: a failure is logged and left behind."""
    try:
        with db.begin_nested():  # a failure takes back only what this step wrote
            found = refresh_estimates(db, now)
    except Exception as exc:  # noqa: BLE001 - Salad must never stop the pass
        log.warning("salad estimates not refreshed: %s", type(exc).__name__)
        return None
    db.commit()
    return found


def estimate_since_last(db: Session, kind: str) -> Decimal:
    """The estimate (USD) of one side's Salad machines since the last entry covering each."""
    ids = distribution.kind_device_ids(db, kind)
    return _estimate_total(db, ids)


def _estimate_total(db: Session, device_ids: Iterable[int] | None = None) -> Decimal:
    query = select(func.coalesce(func.sum(RevenueRecord.usd_net_amount), 0)).where(
        RevenueRecord.platform_id == platform_id(db),
        RevenueRecord.source_record_id.like(f"{ESTIMATE}%"))
    if device_ids is not None:
        query = query.where(RevenueRecord.device_id.in_(list(device_ids) or [-1]))
    return Decimal(db.scalar(query) or 0)


# ---------------------------------------------------------------- changes (API)


def _lock(db: Session) -> None:
    """Salad changes wait for each other: each rebuilds from what the last one left."""
    db.execute(select(Platform.id).where(Platform.code == CODE).with_for_update())


def _days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _first_book_day(db: Session) -> date | None:
    return db.scalar(select(func.min(DailyDevicePnl.day)))


def _before_books(db: Session, day: date) -> bool:
    """Recomputing a day before the books start would give every machine empty days there, which
    move the start of every figure counted "from the beginning"."""
    first = _first_book_day(db)
    return first is not None and day < first


def _after_change(db: Session, ctx: AuditContext, lo: datetime, now: datetime,
                  days: Iterable[date] = ()) -> None:
    """Rebuild the records from `lo` on, then recompute the days that changed: those whose records
    did, and `days` (newly, or no longer, Salad days)."""
    clock = _Clock(db, now)
    changed = respread(db, lo, now) | set(days)
    changed |= _rebuild_estimates(db, now, clock.day_of(min(lo, now)))
    today = clock.day_of(now)
    wanted = sorted({min(d, today) for d in changed})
    if not wanted:
        return
    if db.scalar(select(AppSetting.id).where(
            AppSetting.key == "loss_policy",
            AppSetting.value == literal("carry_forward", JSONB)).limit(1)) is not None:
        wanted = _days(wanted[0], today)  # there a day also depends on the losses before it
    start = wanted[0]
    for day, following in zip(wanted, [*wanted[1:], None], strict=True):
        if following != day + timedelta(days=1):
            distribution.recompute_range(db, ctx, start, day, now)
            start = following


def add_machine(db: Session, ctx: AuditContext, device_id: int, from_day: date,
                salad_machine_id: str | None = None, now: datetime | None = None
                ) -> DevicePlatformLink:
    now = now or utcnow()
    _lock(db)
    device = db.get(Device, device_id)
    if device is None:
        raise SaladError("device_not_found", 404)
    if device.archived_at is not None:
        raise SaladError("device_archived")
    if device.device_type is DeviceType.ASIC:
        raise SaladError("not_a_gpu_machine")
    clock = _Clock(db, now)
    if from_day > clock.day_of(now):
        raise SaladError("from_day_in_future")
    if device.commissioned_on is not None and from_day < device.commissioned_on:
        raise SaladError("before_commissioned")
    if _before_books(db, from_day):
        raise SaladError("before_the_books")
    if any(link.active_to is None or link.active_to >= from_day
           for link in _links(db, [device_id])):
        raise SaladError("already_salad_machine", 409)
    acct = account(db, create=True)
    assert acct is not None
    own = (salad_machine_id or "").strip()
    external = own or f"device:{device_id}"
    if any(link.external_id == external and link.device_id != device_id
           and (link.active_to is None or link.active_to >= from_day) for link in _links(db)):
        raise SaladError("salad_machine_id_taken", 409)  # one Salad machine is one of ours
    link = DevicePlatformLink(device_id=device_id, integration_account_id=acct.id,
                              role=PlatformRole.RENTAL, external_id=external,
                              active_from=from_day)
    db.add(link)
    db.flush()
    audit.record(db, ctx, "create", "salad_machine", link.id, None,
                 {"device_id": device_id, "from_day": from_day, "salad_machine_id": own or None})
    _after_change(db, ctx, clock.bounds(from_day)[0], now, _days(from_day, clock.day_of(now)))
    return link


def end_machine(db: Session, ctx: AuditContext, device_id: int, to_day: date,
                now: datetime | None = None) -> DevicePlatformLink:
    now = now or utcnow()
    _lock(db)
    clock = _Clock(db, now)
    if to_day > clock.day_of(now):
        raise SaladError("to_day_in_future")
    open_links = [link for link in _links(db, [device_id])
                  if link.active_to is None or link.active_to > to_day]
    if not open_links:
        raise SaladError("not_a_salad_machine", 404)
    started = [link for link in open_links if link.active_from <= to_day]
    if not started:
        raise SaladError("to_day_before_from_day")
    link = started[-1]
    end = clock.bounds(to_day)[1]
    if db.scalar(select(SaladEntry.id).where(
            SaladEntry.device_id == device_id, SaladEntry.voided_at.is_(None),
            SaladEntry.at >= end).limit(1)) is not None:
        raise SaladError("has_later_entries", 409)
    before = audit.snapshot(link)
    today = clock.day_of(now)
    last = today if link.active_to is None else min(link.active_to, today)
    link.active_to = to_day
    db.flush()
    audit.record(db, ctx, "update", "salad_machine", link.id, before, audit.snapshot(link))
    _after_change(db, ctx, end, now, _days(to_day, last))
    return link


def remove_machine(db: Session, ctx: AuditContext, device_id: int, now: datetime | None = None
                   ) -> None:
    """A machine marked by mistake: its latest Salad time goes as if never marked. Refused while a
    live entry is its own or put money on it then (void those first): that money would have no
    Salad time left to belong to."""
    now = now or utcnow()
    _lock(db)
    clock = _Clock(db, now)
    links = _links(db, [device_id])
    if not links:
        raise SaladError("not_a_salad_machine", 404)
    link = links[-1]
    lo = clock.bounds(link.active_from)[0]
    own = db.scalar(select(SaladEntry.id).where(
        SaladEntry.device_id == device_id, SaladEntry.voided_at.is_(None),
        SaladEntry.at >= lo).limit(1))
    paid = db.scalar(select(RevenueRecord.id).where(
        RevenueRecord.platform_id == platform_id(db), RevenueRecord.device_id == device_id,
        RevenueRecord.source_record_id.like(f"{ACTUAL}%"),
        RevenueRecord.period_end > lo).limit(1))
    if own is not None or paid is not None:
        raise SaladError("machine_has_entries", 409)
    before = audit.snapshot(link)
    today = clock.day_of(now)
    days = _days(link.active_from, today if link.active_to is None else min(link.active_to, today))
    db.delete(link)
    db.flush()
    audit.record(db, ctx, "delete", "salad_machine", before["id"], before, None)
    _after_change(db, ctx, lo, now, days)


def add_entry(db: Session, ctx: AuditContext, lifetime_usd: Any, at: datetime | None = None,
              device_id: int | None = None, start_day: date | None = None,
              now: datetime | None = None) -> SaladEntry:
    """The owner's lifetime figure. Refused: a negative figure or one of more than 12 integer
    digits or 8 decimals, a time in the future, a machine that wasn't a Salad machine by then (one
    whose Salad time has ended is fine: its last figure), a figure below the previous entry of its
    scope (or above the next), a start day on an entry that isn't its scope's first."""
    now = now or utcnow()
    try:
        lifetime = to_decimal(lifetime_usd)
    except (TypeError, ValueError, InvalidOperation) as exc:
        raise SaladError("lifetime_invalid") from exc
    if lifetime < 0:
        raise SaladError("lifetime_negative")
    if abs(lifetime) >= MAX_LIFETIME:
        raise SaladError("lifetime_too_large")
    if lifetime != lifetime.quantize(Q):
        raise SaladError("lifetime_too_many_decimals")
    if at is not None and (at.tzinfo is None or at.utcoffset() is None):
        raise SaladError("at_needs_timezone")
    at = ensure_aware(at) if at is not None else now
    if at > now + CLOCK_SKEW:
        raise SaladError("at_in_future")
    at = min(at, now)
    _lock(db)
    clock = _Clock(db, now)
    if device_id is not None:
        if db.get(Device, device_id) is None:
            raise SaladError("device_not_found", 404)
        linked = _link_time(db, clock).get(device_id, [])
        if not linked or at < linked[0][0]:
            raise SaladError("not_a_salad_machine")
    chain = _live(db).get(device_id, [])
    if any(e.at == at for e in chain):
        raise SaladError("entry_exists_at", 409)
    before = [e for e in chain if e.at < at]
    after = [e for e in chain if e.at > at]
    prev, nxt = (before[-1] if before else None), (after[0] if after else None)
    if prev is not None and lifetime < prev.lifetime_usd:
        raise SaladError("lower_than_previous")
    if nxt is not None and lifetime > nxt.lifetime_usd:
        raise SaladError("higher_than_next")
    if start_day is not None:
        if prev is not None:
            raise SaladError("start_day_only_first")
        if start_day > clock.day_of(at):
            raise SaladError("start_day_after_at")
        if _before_books(db, start_day):
            raise SaladError("before_the_books")
    if prev is None and nxt is not None and nxt.start_day is not None:
        raise SaladError("before_first_entry")
    account(db, create=True)
    entry = SaladEntry(at=at, device_id=device_id, lifetime_usd=lifetime.quantize(Q),
                       start_day=start_day, created_by=ctx.user_id)
    db.add(entry)
    db.flush()
    audit.record(db, ctx, "create", "salad_entry", entry.id, None, audit.snapshot(entry))
    if prev is not None:
        lo = prev.at
    elif start_day is not None:
        lo = clock.bounds(start_day)[0]
    else:
        lo = at
    _after_change(db, ctx, lo, now)
    return entry


def void_entry(db: Session, ctx: AuditContext, entry_id: int, reason: str,
               now: datetime | None = None) -> SaladEntry:
    now = now or utcnow()
    _lock(db)
    entry = db.get(SaladEntry, entry_id)
    if entry is None:
        raise SaladError("entry_not_found", 404)
    if entry.voided_at is not None:
        raise SaladError("already_voided", 409)
    reason = (reason or "").strip()
    if not reason:
        raise SaladError("reason_required")
    clock = _Clock(db, now)
    chain = _live(db).get(entry.device_id, [])
    before = [e for e in chain if e.at < entry.at]
    if before:
        lo = before[-1].at
    elif entry.start_day is not None:
        lo = clock.bounds(entry.start_day)[0]
    else:
        lo = entry.at
    entry.voided_at, entry.void_reason = now, reason
    db.flush()
    audit.record(db, ctx, "void", "salad_entry", entry.id, None, {"void_reason": reason})
    _after_change(db, ctx, lo, now)
    return entry


# ---------------------------------------------------------------- views (API)


def entry_out(db: Session, entry: SaladEntry, chains: dict[int | None, list[SaladEntry]] | None
              = None, names: dict[int, str] | None = None,
              users: dict[int, str | None] | None = None) -> dict[str, Any]:
    """One entry as the page shows it: what it added (`earned_usd`) since `from` (None for a
    starting point or a voided entry)."""
    chains = chains if chains is not None else _live(db)
    earned: Decimal | None = None
    start: datetime | None = None
    if entry.voided_at is None:
        chain = chains.get(entry.device_id, [])
        i = next(i for i, e in enumerate(chain) if e.id == entry.id)
        if i:
            earned, start = entry.lifetime_usd - chain[i - 1].lifetime_usd, chain[i - 1].at
        elif entry.start_day is not None:
            earned = entry.lifetime_usd
            start = accounting.make_day_context(db, entry.start_day).start
        else:
            earned = ZERO
    if names is None:
        names = dict(db.execute(select(Device.id, Device.name)).all())
    if users is None:
        users = _user_names(db)
    return {
        "id": entry.id, "at": entry.at, "scope_device_id": entry.device_id,
        "scope_name": names.get(entry.device_id) if entry.device_id is not None else None,
        "lifetime_usd": entry.lifetime_usd, "earned_usd": earned, "from": start,
        "start_day": entry.start_day, "voided_at": entry.voided_at,
        "void_reason": entry.void_reason,
        "created_by": users.get(entry.created_by) if entry.created_by is not None else None,
    }


def _user_names(db: Session) -> dict[int, str | None]:
    """Display names only: every viewer reads this page, and login names are for admins."""
    return {i: display or None for i, display in db.execute(select(User.id, User.display_name))}


def overview(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """GET /api/salad: the Salad machines (then those whose Salad time has ended, with `until`, so
    their last figure can still be entered), the entries (newest first), the estimate since the last
    entry and the latest demand reading."""
    now = now or utcnow()
    today = accounting.business_day(db, now)
    latest = {link.device_id: link for link in _links(db)}  # by device, then first day
    devices = {d.id: d for d in db.scalars(select(Device).where(Device.id.in_(latest or [-1])))}
    cards = _card_names(db, latest)
    rows = latest_sample(db, now)
    machines, ended = [], []
    for device_id, link in latest.items():
        device = devices[device_id]
        until = link.active_to
        if device.archived_at is not None:  # out of service: its Salad time ended that day
            gone = accounting.business_day(db, device.archived_at)
            until = gone if until is None else min(until, gone)
        over = device.archived_at is not None or (until is not None and until < today)
        rate = None if over else _rate(cards.get(device_id, []), rows)[0]
        (ended if over else machines).append({
            "device_id": device_id, "name": device.name,
            "model": cards.get(device_id, [(None, None)])[0][1],
            "since": link.active_from, "until": until,
            "salad_machine_id": (link.external_id if link.external_id != f"device:{device_id}"
                                 else None),
            "state": "stopped" if over else machine_state(db, device_id, now),
            "rate_per_hour": rate, "rate_source": "salad_avg" if rate is not None else None,
        })
    chains = _live(db)
    names = dict(db.execute(select(Device.id, Device.name)).all())
    users = _user_names(db)
    entries = [entry_out(db, e, chains, names, users) for e in db.scalars(
        select(SaladEntry).order_by(SaladEntry.at.desc(), SaladEntry.id.desc()))]
    live_ats = [e.at for chain in chains.values() for e in chain]
    return {
        "machines": machines + ended,
        "entries": entries,
        "last_entry_at": max(live_ats) if live_ats else None,
        "estimate_since_last_usd": _estimate_total(db),
        "demand": {"fetched_at": rows[0].taken_at if rows else None, "count": len(rows)},
    }


def _our_models(db: Session) -> list[tuple[int, str]]:
    """The card models in our machines now."""
    return list(db.execute(
        select(GpuModel.id, GpuModel.model_name).distinct()
        .join(DeviceGpu, DeviceGpu.gpu_model_id == GpuModel.id)
        .join(Device, Device.id == DeviceGpu.device_id)
        .where(DeviceGpu.removed_on.is_(None), Device.archived_at.is_(None))
        .order_by(GpuModel.id)).all())


def demand_models(db: Session, now: datetime | None = None) -> list[dict[str, Any]]:
    """GET /api/salad/demand/models: the latest reading, the classes our cards are first."""
    rows = latest_sample(db, now)
    # Each of our models is the one class it matches in the whole list.
    found = {model_id: salad_api.match(name, rows) for model_id, name in _our_models(db)}
    out = [{
        "name": row.name, "display_name": row.display_name, "tier": row.tier,
        "demand_pct": demand_pct(row.utilization_pct), "avg": row.avg_rate,
        "top25": row.top25_rate, "min": row.min_rate, "max": row.max_rate,
        "fetched_at": row.taken_at,
        "our_model_ids": [model_id for model_id, match in found.items() if match is row],
    } for row in rows]
    return sorted(out, key=lambda item: not item["our_model_ids"])  # stable: Salad's order


def demand_history(db: Session, gpu: str, span: str, now: datetime | None = None
                   ) -> dict[str, Any] | None:
    """GET /api/salad/demand: one GPU class over a range. Up to 30 days every reading; longer
    ranges one point a day (the day's mean, at its last reading, with its last tier). None when
    the class was never read."""
    now = now or utcnow()
    latest = db.scalars(select(SaladDemandSample).where(
        SaladDemandSample.name == gpu, SaladDemandSample.taken_at <= now)
        .order_by(SaladDemandSample.taken_at.desc()).limit(1)).first()
    if latest is None:
        return None
    rows = list(db.scalars(select(SaladDemandSample).where(
        SaladDemandSample.name == gpu, SaladDemandSample.taken_at > now - RANGES[span],
        SaladDemandSample.taken_at <= now).order_by(SaladDemandSample.taken_at)))
    points: list[dict[str, Any]]
    if RANGES[span] <= DAILY_FROM:
        points = [{"at": r.taken_at, "tier": r.tier, "demand_pct": demand_pct(r.utilization_pct),
                   "avg": r.avg_rate, "top25": r.top25_rate} for r in rows]
    else:
        day_of = accounting.day_reader(db)
        by_day: dict[date, list[SaladDemandSample]] = defaultdict(list)
        for r in rows:
            by_day[day_of(r.taken_at)].append(r)
        points = [{"at": group[-1].taken_at, "tier": group[-1].tier,
                   "demand_pct": _mean([demand_pct(r.utilization_pct) for r in group]),
                   "avg": _mean([r.avg_rate for r in group]),
                   "top25": _mean([r.top25_rate for r in group])}
                  for _day, group in sorted(by_day.items())]
    avg = latest.avg_rate
    return {
        "gpu": latest.name, "display_name": latest.display_name,
        "now": {"tier": latest.tier, "demand_pct": demand_pct(latest.utilization_pct),
                "avg": latest.avg_rate, "top25": latest.top25_rate, "min": latest.min_rate,
                "max": latest.max_rate, "fetched_at": latest.taken_at},
        "points": points,
        "potential": {"per_day_avg": _q(avg * 24) if avg is not None else None,
                      "per_30d_avg": _q(avg * 24 * 30) if avg is not None else None},
    }


def _mean(values: list[Decimal | None]) -> Decimal | None:
    found = [v for v in values if v is not None]
    if not found:
        return None
    return (sum(found, ZERO) / len(found)).quantize(Decimal("0.000000000001"))

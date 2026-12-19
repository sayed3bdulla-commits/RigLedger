"""Dashboard home (panel redesign): the today strip, the daily net per card chart and power now,
for one side of the panel (gpu or asic).

- Day figures (today, yesterday, month to date) add up the section's `daily_device_pnl` rows, the
  same rows the reports page reads, so the two always agree.
- The chart splits each machine-day between its cards. Revenue, fees and other costs follow the
  partner split (`distribution._device_weights`: equal per card installed that day; a card with
  no asset of its own counts towards the machine). Electricity, and the kWh shown with it, follow
  the energy each card measured that day from its own sensor (gpu_index = the card's slot), the
  same measure as `accounting._telemetry_energy`. When the machine's cards measured nothing,
  electricity is split equally too. Every split goes through `allocate`, so the cards of one
  machine add up to its row exactly. Partner money is not affected.
- An ASIC has no cards: each machine is one series.
- Shared-pool expenses of the side's assets come off a day's net exactly as the reports page takes
  them off (`reports.shared_pool_expenses`), and show in the chart as a last, negative series
  "pool". So a day's series add up to the reports page's net for that side and day.
- Power now: a card's latest reading within the "mark offline after" setting
  (`settings.offline_after`) gives its watts; otherwise it is stopped since its
  last reading.
- A card is named "<model> · <machine>" ("RTX 3090 · Rig 3090"), in the chart and in power now,
  with " #n" (1-based, by slot) only when its machine has two cards of that model in the range.
  One physical card is one series and one line everywhere (`card_idents`: its rows around a move,
  with or without the UUID, are one card), and a machine-day with no card on record is its
  nearest card's (`cards_on`), so a machine is its own series only when it never had a card.

The whole view costs a fixed handful of queries whatever the range: the range's P&L rows, cards
and assets once, the measured energy of every card-day in one aggregate query (only for machines
that had more than one card), and the latest reading of every card in one query.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from decimal import Decimal
from threading import Lock
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.money import ZERO, allocate, cents, to_decimal
from app.core.timeutil import accounting_day_bounds, accounting_day_of
from app.models import Asset, DailyDevicePnl, Device, DeviceGpu, Project, TelemetryReading
from app.services import card_names, distribution, reports
from app.services import settings as cfg_service
from app.services.accounting import TELEMETRY_DEFAULT_SPAN, TELEMETRY_MAX_GAP
from app.services.settings import AccountingConfig

WINDOWS = (7, 30, 90)
KINDS = ("gpu", "asic")
KWH_QUANTUM = Decimal("0.0001")  # what daily_device_pnl keeps
SHARE_QUANTUM = Decimal("0.0001")
PER_DAY_QUANTUM = Decimal("0.00000001")  # as reports keep a machine's net a day
NOTE = "revenue_split_equally"
POOL = "pool"  # the series of shared-pool expenses; the frontend names it, like NOTE
# "estimated": the part of mining (and so of revenue and net) estimated from an entered hashrate.
DAY_KEYS = ("revenue", "rental", "mining", "electricity", "kwh", "net", "estimated")

# Energy each card measured per business day, by the rule of accounting._telemetry_energy run on
# one card's readings: a sample holds until the next one when that comes within TELEMETRY_MAX_GAP,
# otherwise for the card's sampling interval just before it; each piece is clipped to the day.
# One difference: a sample with a gap on both sides holds TELEMETRY_DEFAULT_SPAN here, where
# _telemetry_energy remembers an older interval. The agents report every minute, which is that
# span, so the two agree for them.
# Done in the database, in one pass, because a card reports every minute: 90 days of one card are
# ~130,000 readings. :bounds holds the start of every day of the range plus the end of the last
# one (never later than "now"), as epoch seconds. A piece is at most TELEMETRY_MAX_GAP long, so it
# reaches at most into the next day: `spill` is that part, which belongs to day i + 1. The result
# only shares out a stored total, so float arithmetic is precise enough.
_CARD_KWH = text("""
WITH steps AS (
    SELECT device_id, gpu_index, date_part('epoch', measured_at) AS t, power_w::float8 AS w,
           date_part('epoch', lead(measured_at) OVER card - measured_at) AS step,
           date_part('epoch', measured_at - lag(measured_at) OVER card) AS prev
    FROM telemetry_readings
    WHERE device_id = ANY(:devices) AND gpu_index >= 0 AND power_w IS NOT NULL
      AND measured_at >= :lo AND measured_at < :hi
    WINDOW card AS (PARTITION BY device_id, gpu_index ORDER BY measured_at, source)
), segments AS (
    SELECT device_id, gpu_index, t, w,
           t + CASE WHEN step <= :max_gap THEN step WHEN prev <= :max_gap THEN prev
                    ELSE :default_span END AS e,
           width_bucket(t, CAST(:bounds AS float8[])) AS i
    FROM steps
)
SELECT device_id, gpu_index, i,
       sum(w * (least(e, b[i + 1]) - greatest(t, b[i]))) FILTER (WHERE i >= 1) / 3600000,
       sum(w * (least(e, b[i + 2]) - b[i + 1])) FILTER (WHERE e > b[i + 1]) / 3600000
FROM segments, (SELECT CAST(:bounds AS float8[]) AS b) AS bounds
WHERE i < cardinality(b)
GROUP BY device_id, gpu_index, i
""")

_LATEST_CARD = text("""
SELECT c.device_id, c.slot, r.measured_at, r.power_w
FROM unnest(CAST(:devices AS int[]), CAST(:slots AS int[])) AS c(device_id, slot)
LEFT JOIN LATERAL (
    SELECT measured_at, power_w FROM telemetry_readings t
    WHERE t.device_id = c.device_id AND t.gpu_index = c.slot AND t.measured_at <= :now
    ORDER BY t.measured_at DESC LIMIT 1
) r ON true
""")

_LATEST_MACHINE = text("""
SELECT d.id, r.gpu_index, r.measured_at, r.power_w
FROM unnest(CAST(:devices AS int[])) AS d(id)
LEFT JOIN LATERAL (
    SELECT gpu_index, measured_at, power_w FROM telemetry_readings t
    WHERE t.device_id = d.id AND t.measured_at = (
        SELECT max(x.measured_at) FROM telemetry_readings x
        WHERE x.device_id = d.id AND x.measured_at <= :now)
) r ON true
""")


# ---------------------------------------------------------------- helpers


def _installed(card: DeviceGpu, day: date) -> bool:
    """The rule of distribution._device_weights."""
    return ((card.installed_on is None or card.installed_on <= day)
            and (card.removed_on is None or card.removed_on > day))


def cards_on(cards: list[DeviceGpu], day: date, legacy: DeviceGpu | None = None
             ) -> list[DeviceGpu]:
    """A machine's cards on a day, for display: those installed that day; on a day with none on
    record (before the panel first saw its card, or after the books took it out), its nearest
    card - the earliest installed after that day, else the last removed before it - so the day
    shows on the card's line rather than as a line of its own. Partner money is not affected: the
    partner split still gives such a day to the machine (`distribution._device_weights`). With
    `legacy`, the days before the first card was seen are that card's (services/card_names.py)."""
    on = [c for c in cards if _installed(c, day)]
    if on or not cards:
        return on
    # A row that never covered a day (a card split off into its own machine from the day it was
    # first seen: services/card_machines.py) was never in this machine: it takes none of its days.
    cards = [c for c in cards if c.installed_on is None or c.removed_on is None
             or c.removed_on > c.installed_on]
    if not cards:
        return []
    later = [c for c in cards if c.installed_on is not None and c.installed_on > day]
    if legacy is not None and len(later) == len(cards):
        # Before any card was tracked the machine was the card its asset is linked to (a 3090
        # swapped out for a 3080 and back is the 3090's), not the first card seen.
        return [legacy]
    if later:
        first = min(c.installed_on for c in later if c.installed_on is not None)
        return [c for c in later if c.installed_on == first]
    gone = [c for c in cards if c.removed_on is not None and c.removed_on <= day]
    if not gone:
        return []
    last = max(c.removed_on for c in gone if c.removed_on is not None)
    return [c for c in gone if c.removed_on == last]


def card_idents(cards_by_device: dict[int, list[DeviceGpu]]) -> dict[int, str]:
    """{card row id: "card:<ident>"}: one physical card, whichever rows the books keep for it.
    Rows are one card when they share the driver's UUID, or when in one machine a row of a slot
    and model ends on the day the next row of that slot and model starts (a move from a date, or
    the same card seen again) and their UUIDs, where both are known, agree. The ident is the
    card's UUID when any of its rows has one, else its first row."""
    rows = sorted((c for cards in cards_by_device.values() for c in cards), key=lambda c: c.id)
    parent = {c.id: c.id for c in rows}
    uuids: dict[int, set[str]] = {c.id: {c.uuid} if c.uuid else set() for c in rows}

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            keep, drop = min(ra, rb), max(ra, rb)
            parent[drop] = keep
            uuids[keep] |= uuids.pop(drop)

    by_uuid: dict[str, int] = {}
    for c in rows:
        if c.uuid:
            if c.uuid in by_uuid:
                join(by_uuid[c.uuid], c.id)
            else:
                by_uuid[c.uuid] = c.id
    for cards in cards_by_device.values():
        for a in cards:
            for b in cards:
                if (a.id != b.id and a.removed_on is not None and a.removed_on == b.installed_on
                        and a.slot == b.slot and a.gpu_model_id == b.gpu_model_id):
                    ua, ub = uuids[find(a.id)], uuids[find(b.id)]
                    if not ua or not ub or ua == ub:
                        join(a.id, b.id)
    out = {}
    for c in rows:
        root = find(c.id)
        known = sorted(uuids[root])
        out[c.id] = f"card:{known[0]}" if known else f"card:row{root}"
    return out


def _day_figures(rows: Iterable[DailyDevicePnl], pool: Decimal = ZERO) -> dict[str, Decimal]:
    """Added-up machine rows, less `pool` (that period's shared-pool expenses), as reports do:
    income and net at the coins' worth now (services/coin_value.py)."""
    out = dict.fromkeys(DAY_KEYS, ZERO)
    out["net"] -= pool
    for p in rows:
        rental = p.rental_value
        mining = p.mining_value + p.mining_revenue_unconfirmed
        out["rental"] += rental
        out["mining"] += mining
        out["revenue"] += rental + mining
        out["electricity"] += p.electricity_cost
        out["kwh"] += p.energy_kwh_measured + p.energy_kwh_estimated
        out["net"] += p.net_value
        out["estimated"] += p.mining_estimate_hashrate
    return out


def card_kwh(db: Session, device_ids: list[int], days: list[date], now: datetime,
             config: AccountingConfig | None = None) -> dict[tuple[int, int, date], Decimal]:
    """{(device id, gpu_index, day): kWh the card in that slot measured}, for consecutive `days`."""
    if not device_ids or not days:
        return {}
    config = config or cfg_service.accounting_config(db, now)
    first = _day_start(days[0], config)
    end = min(_day_end(days[-1], config), now)
    return _card_kwh(db, device_ids, days, config, end, lo=first - TELEMETRY_MAX_GAP, hi=end)


def _day_start(day: date, config: AccountingConfig) -> datetime:
    return accounting_day_bounds(day, config.timezone, config.day_start_hour)[0]


def _day_end(day: date, config: AccountingConfig) -> datetime:
    return accounting_day_bounds(day, config.timezone, config.day_start_hour)[1]


def _card_kwh(db: Session, device_ids: list[int], days: list[date], config: AccountingConfig,
              end: datetime, *, lo: datetime, hi: datetime) -> dict[tuple[int, int, date], Decimal]:
    """The query behind card_kwh: readings in [lo, hi), day bounds of `days` ending at `end`."""
    bounds = [_day_start(d, config) for d in days]
    bounds.append(end)
    rows = db.execute(_CARD_KWH, {
        "devices": device_ids, "lo": lo, "hi": hi,
        "max_gap": TELEMETRY_MAX_GAP.total_seconds(),
        "default_span": TELEMETRY_DEFAULT_SPAN.total_seconds(),
        "bounds": [b.timestamp() for b in bounds],
    })
    out: dict[tuple[int, int, date], Decimal] = defaultdict(lambda: ZERO)
    for device_id, gpu, i, held, spill in rows:
        if held and 1 <= i <= len(days):
            out[(device_id, gpu, days[i - 1])] += to_decimal(held)
        if spill and i < len(days):
            out[(device_id, gpu, days[i])] += to_decimal(spill)
    return dict(out)


# Closed days' per-card kWh for the all-time view, which reaches back to the first P&L day and is
# read again on every refresh. A closed day's readings don't change, so its figures are computed
# once per (devices, first day, last closed day, day rule, the stored rows' kWh) - the last part
# changes when late readings make a day be recomputed - and only today is read live.
_CLOSED_KWH: dict[tuple[Any, ...], dict[tuple[int, int, date], Decimal]] = {}
_CLOSED_KWH_SIZE = 8
_CLOSED_KWH_LOCK = Lock()


def clear_kwh_cache() -> None:
    with _CLOSED_KWH_LOCK:
        _CLOSED_KWH.clear()


def cached_card_kwh(db: Session, device_ids: list[int], days: list[date], now: datetime,
                    config: AccountingConfig, fingerprint: int = 0
                    ) -> dict[tuple[int, int, date], Decimal]:
    """card_kwh(db, device_ids, days, now, config): the same figures, with the closed days cached.

    The same because the closed days are read with every reading that can touch them (up to
    TELEMETRY_MAX_GAP after their end, for the last sample's next one), and today with every
    reading whose piece can reach into it and the one before each (2 x TELEMETRY_MAX_GAP before
    its start). A piece is never longer than TELEMETRY_MAX_GAP."""
    if not device_ids or not days:
        return {}
    today = accounting_day_of(now, config.timezone, config.day_start_hour)
    closed = [d for d in days if d < today]
    live = [d for d in days if d >= today]
    if not closed or now < _day_end(closed[-1], config) + TELEMETRY_MAX_GAP:
        return card_kwh(db, device_ids, days, now, config)
    key = (tuple(sorted(device_ids)), closed[0], closed[-1], config.timezone,
           config.day_start_hour, fingerprint)
    past = _CLOSED_KWH.get(key)
    if past is None:
        closed_end = _day_end(closed[-1], config)
        past = _card_kwh(db, device_ids, closed, config, closed_end,
                         lo=_day_start(closed[0], config) - TELEMETRY_MAX_GAP,
                         hi=closed_end + TELEMETRY_MAX_GAP)
        with _CLOSED_KWH_LOCK:  # requests run in threads
            while len(_CLOSED_KWH) >= _CLOSED_KWH_SIZE:
                _CLOSED_KWH.pop(next(iter(_CLOSED_KWH)), None)
            _CLOSED_KWH[key] = past
    out = dict(past)
    if live:
        end = min(_day_end(live[-1], config), now)
        out.update(_card_kwh(db, device_ids, live, config, end,
                             lo=_day_start(live[0], config) - 2 * TELEMETRY_MAX_GAP, hi=end))
    return out


def _card_parts(row: DailyDevicePnl, cards: list[DeviceGpu],
                measured: dict[tuple[int, int, date], Decimal]
                ) -> dict[int | None, tuple[Decimal, Decimal, Decimal]]:
    """{card id (None = a machine with no card that day): (net, electricity, kWh)}.

    Before electricity the day goes equally to the cards; each card then pays the electricity its
    own sensor measured. Both splits are exact, so the nets add up to the day's net (at the coins'
    worth now, `net_value`)."""
    targets: list[int | None] = [c.id for c in cards] or [None]
    equal: dict[int | None, Decimal] = {t: Decimal(1) for t in targets}
    by_kwh: dict[int | None, Decimal] = {
        c.id: measured.get((row.device_id, c.slot, row.day), ZERO) if c.slot is not None else ZERO
        for c in cards}
    power_weights = by_kwh if sum(by_kwh.values(), ZERO) > 0 else equal
    before = distribution._split(row.net_value + row.electricity_cost, equal)
    electricity = distribution._split(row.electricity_cost, power_weights)
    kwh_total = (row.energy_kwh_measured + row.energy_kwh_estimated).quantize(KWH_QUANTUM)
    kwh = allocate(kwh_total, power_weights, quantum=KWH_QUANTUM)
    return {t: (before[t] - electricity[t], electricity[t], kwh[t]) for t in targets}


def archived_cards(db: Session) -> set[int]:
    """Cards of projects the owner archived or deleted (services/project.py, `archive`)."""
    return set(db.scalars(select(Asset.device_gpu_id).join(Project, Project.id == Asset.project_id)
                          .where(Project.archived_at.is_not(None), Project.keeps_books.is_(True),
                                 Asset.device_gpu_id.is_not(None))))


def card_names_namer(db: Session) -> card_names.Namer:
    return card_names.Namer(db)  # module-level: the chart functions name a local `card_names`


def _on(cards_by_device: dict[int, list[DeviceGpu]], legacy: dict[int, DeviceGpu],
        device_id: int, day: date) -> list[DeviceGpu]:
    return cards_on(cards_by_device.get(device_id, []), day, legacy.get(device_id))


def _card_names(db: Session, cards_by_device: dict[int, list[DeviceGpu]],
                devices: dict[int, Device], first: date, today: date,
                namer: card_names.Namer | None = None) -> dict[int, str]:
    """{card id: its name}, as every page names it (services/card_names.py): one physical card on
    several rows is one name; two cards of one name are told apart by " #2"."""
    namer = namer or card_names.Namer(db)
    return {c.id: namer.card_name(c) for cards in cards_by_device.values() for c in cards}


def _card_ident(card: DeviceGpu) -> str:
    """The ident `card_idents` gives a card whose rows are only this one (or that is the first,
    UUID-carrying row of its card)."""
    return f"card:{card.uuid or f'row{card.id}'}"


def _series_sort(key: str, card_order: dict[str, int]) -> tuple[int, int]:
    kind, ident = key.split(":", 1)
    if kind == "card":
        return (0, card_order.get(key, 0))
    return (1, int(ident))


def _income(row: DailyDevicePnl) -> Decimal:
    """A machine-day's income before electricity, as `_day_figures` counts revenue: rental (Clore,
    and Salad's actual money) + mining + unconfirmed mining, at the coins' worth now."""
    return row.rental_value + row.mining_value + row.mining_revenue_unconfirmed


def _card_gross(row: DailyDevicePnl, parts: dict[int | None, Any]) -> dict[int | None, Decimal]:
    """Each card's part of the day's income: equally between the cards of `_card_parts`, the split
    its part before electricity follows."""
    return distribution._split(_income(row), {t: Decimal(1) for t in parts})  # noqa: SLF001


def _device_of(cards_by_device: dict[int, list[DeviceGpu]], card_key: dict[int, str],
               live_cards: list[DeviceGpu], quiet_cards: dict[int, list[DeviceGpu]]
               ) -> dict[str, int]:
    """{card series key: the machine it is shown under}: where the card is installed now, else the
    machine power now lists it under, else the machine of its latest row."""
    out: dict[str, int] = {}
    for c in sorted((c for cards in cards_by_device.values() for c in cards), key=lambda c: c.id):
        out[card_key[c.id]] = c.device_id
    for d, cards in quiet_cards.items():
        for c in cards:
            out[card_key[c.id]] = d
    for c in live_cards:
        out[card_key[c.id]] = c.device_id
    return out


def _detail(db: Session, kind: str, today: date, ordered: list[str], chart_days: list[date],
            by_day: dict[date, list[DailyDevicePnl]], pool: dict[date, Decimal],
            gross: dict[date, dict[str, Decimal]], cost: dict[date, dict[str, Decimal]],
            kwh: dict[date, dict[str, Decimal]], modes: dict[str, str], power: dict[str, Any],
            today_figures: dict[str, Decimal], device_of: dict[str, int]) -> dict[str, Any]:
    """`wide_view`'s additions. A day's series add up to its side figures: gross to `revenue`,
    electricity and kWh to theirs, net (the chart, `pool` included) to `net`."""

    def per_day(values: dict[date, dict[str, Decimal]]) -> list[dict[str, Any]]:
        return [{"day": d, "values": {k: values[d].get(k, ZERO) for k in ordered}}
                for d in chart_days]

    machines = [k for k in ordered if k != POOL]
    return {
        "gross": per_day(gross),
        "electricity": per_day(cost),
        "kwh": per_day(kwh),
        # The side's own figures of each day; `rows` says whether any machine had a row.
        "days": [{"day": d, "rows": bool(by_day.get(d)),
                  **_day_figures(by_day.get(d, []), pool.get(d, ZERO))} for d in chart_days],
        "devices": {k: device_of[k] if k in device_of else int(k.split(":")[1])
                    for k in machines},
        "modes": {k: modes.get(k, "stopped") for k in machines},
        # Per day, the series that had a machine row that day (the pool is never one).
        "keys_by_day": [frozenset(gross[d]) for d in chart_days],
        # A whole day of electricity at the current draw (`_expected_net`'s figure), whether or not
        # anything earns now.
        "electricity_day": _expected_net(db, kind, today, ZERO, power, today_figures)[
            "expected_electricity_day"],
    }


# ---------------------------------------------------------------- the view


def view(db: Session, kind: str, days: int, now: datetime) -> dict[str, Any]:
    if days not in WINDOWS:
        raise ValueError("days must be 7, 30 or 90")
    if kind not in KINDS:
        raise ValueError("kind must be gpu or asic")
    return _view(db, kind, days, now)


def wide_view(db: Session, kind: str, days: int, now: datetime) -> dict[str, Any]:
    """`view` over any number of days up to today (the earnings page's year and "from the start",
    and the overview's week), with `detail` added: per series and day its income before
    electricity (`gross`: rental + mining + unconfirmed mining at the coins' worth now, split
    equally between the cards that day like the net's part before electricity), its electricity and
    kWh (the chart's split, `_card_parts`), and the side's figures of each day (`_day_figures`, as
    today/yesterday/month). Every number is the chart's: nothing here is reckoned another way. The
    closed days' per-card energy is cached as in `all_time`: a year is read on each refresh."""
    if kind not in KINDS:
        raise ValueError("kind must be gpu or asic")
    if not 1 <= days <= reports.MAX_DAYS:
        raise ValueError("days out of range")
    return _view(db, kind, days, now, detail=True)


def _view(db: Session, kind: str, days: int, now: datetime, *, detail: bool = False
          ) -> dict[str, Any]:
    config = cfg_service.accounting_config(db, now)
    today = accounting_day_of(now, config.timezone, config.day_start_hour)
    yesterday = today - timedelta(days=1)
    chart_days = [today - timedelta(days=i) for i in range(days - 1, -1, -1)]
    month_start = today.replace(day=1)
    first = min(chart_days[0], month_start, yesterday)

    device_ids = sorted(distribution.kind_device_ids(db, kind))
    devices = {d.id: d for d in db.scalars(
        select(Device).where(Device.id.in_(device_ids or [-1])))}
    rows = db.scalars(select(DailyDevicePnl).where(
        DailyDevicePnl.device_id.in_(device_ids or [-1]),
        DailyDevicePnl.day >= first, DailyDevicePnl.day <= today,
    ).order_by(DailyDevicePnl.day, DailyDevicePnl.device_id)).all()
    by_day: dict[date, list[DailyDevicePnl]] = defaultdict(list)
    for p in rows:
        by_day[p.day].append(p)
    pool: dict[date, Decimal] = defaultdict(lambda: ZERO)
    for e in reports.shared_pool_expenses(db, first, today, distribution.kind_asset_ids(db, kind)):
        pool[e.incurred_on] += e.amount_usd

    # Per series, per day: the net of each part. For GPU also each card's part of today. With
    # `detail`, also each part's income before electricity, its electricity and its kWh.
    names: dict[str, str] = {}
    daily: dict[date, dict[str, Decimal]] = {d: {} for d in chart_days}
    gross: dict[date, dict[str, Decimal]] = {d: {} for d in chart_days}
    power_cost: dict[date, dict[str, Decimal]] = {d: {} for d in chart_days}
    power_kwh: dict[date, dict[str, Decimal]] = {d: {} for d in chart_days}
    today_parts: dict[int | None, tuple[Decimal, Decimal, Decimal]] = {}
    card_key: dict[int, str] = {}
    card_order: dict[str, int] = {}
    sources: dict[str, dict[str, Decimal]] = {}
    card_names: dict[int, str] = {}
    legacy: dict[int, DeviceGpu] = {}
    cards_by_device: dict[int, list[DeviceGpu]] = defaultdict(list)

    if kind == "gpu":
        for c in db.scalars(select(DeviceGpu).where(DeviceGpu.device_id.in_(device_ids or [-1]))
                            .order_by(DeviceGpu.id)):
            cards_by_device[c.device_id].append(c)
        namer = card_names_namer(db)
        card_names = _card_names(db, cards_by_device, devices, chart_days[0], today, namer)
        legacy = namer.legacy()
        # The chart follows the physical card: a card moved to other partners or another machine
        # keeps one series and one colour. Who owns it is the partners page's business.
        card_key = card_idents(cards_by_device)
        for cards in cards_by_device.values():
            for c in cards:
                card_order[card_key[c.id]] = min(card_order.get(card_key[c.id], c.id), c.id)
        for cards in cards_by_device.values():  # the latest row names the card
            for c in sorted(cards, key=lambda c: c.id):
                names[card_key[c.id]] = card_names[c.id]
        # One card takes its machine's whole day: only machines that had two cards need readings.
        shared = [d for d in device_ids if any(
            len(_on(cards_by_device, legacy, d, day)) > 1 for day in chart_days)]
        if detail:  # long ranges: closed days' energy from the cache, as all_time reads it
            on_shared = set(shared)
            fingerprint = hash(tuple(
                (p.device_id, p.day, p.energy_kwh_measured, p.energy_kwh_estimated)
                for p in rows if p.day < today and p.device_id in on_shared))
            measured = (cached_card_kwh(db, shared, chart_days, now, config, fingerprint)
                        if shared else {})
        else:
            measured = card_kwh(db, shared, chart_days, now, config)
        series: set[str] = {
            card_key[c.id] for cards in cards_by_device.values() for c in cards
            if (c.installed_on is None or c.installed_on <= today)
            and (c.removed_on is None or c.removed_on > chart_days[0])}
        for day in chart_days:
            for p in by_day.get(day, []):
                on_day = _on(cards_by_device, legacy, p.device_id, day)
                parts = _card_parts(p, on_day, measured)
                _add_sources(sources, p, [card_key[c.id] for c in on_day]
                             or [f"device:{p.device_id}"])
                income = _card_gross(p, parts) if detail else {}
                for card_id, (net, elec, kwh) in parts.items():
                    key = card_key[card_id] if card_id is not None else f"device:{p.device_id}"
                    daily[day][key] = daily[day].get(key, ZERO) + net
                    series.add(key)
                    if detail:
                        gross[day][key] = gross[day].get(key, ZERO) + income[card_id]
                        power_cost[day][key] = power_cost[day].get(key, ZERO) + elec
                        power_kwh[day][key] = power_kwh[day].get(key, ZERO) + kwh
                if day == today:
                    today_parts.update(parts)
        live_cards = [c for d in device_ids if devices[d].archived_at is None
                      for c in cards_by_device.get(d, []) if _installed(c, today)]
        series |= {card_key[c.id] for c in live_cards}
        # A machine whose card the books took out is still that card, stopped, in power now;
        # unless the card is live in another machine now (moved there): then it is listed there
        # only, and this machine shows as itself.
        with_live = {c.device_id for c in live_cards}
        live_keys = {card_key[c.id] for c in live_cards}
        gone = archived_cards(db)  # a card whose project was archived is no longer here
        quiet_cards = {d: [c for c in cards_on(cards_by_device[d], today)
                           if card_key[c.id] not in live_keys and c.id not in gone]
                       for d in device_ids
                       if devices[d].archived_at is None and d not in with_live
                       and cards_by_device.get(d)}
        if detail:
            # Every machine in power now is a series there, even with nothing in the range yet (one
            # just added, or whose card left before it), so the pages that list machines miss none.
            for d in device_ids:
                if devices[d].archived_at is None and d not in with_live:
                    series |= {card_key[c.id] for c in quiet_cards.get(d, [])} or {f"device:{d}"}
    else:
        for day in chart_days:
            for p in by_day.get(day, []):
                daily[day][f"device:{p.device_id}"] = p.net_value
                _add_sources(sources, p, [f"device:{p.device_id}"])
                if detail:
                    gross[day][f"device:{p.device_id}"] = _income(p)
                    power_cost[day][f"device:{p.device_id}"] = p.electricity_cost
                    power_kwh[day][f"device:{p.device_id}"] = (p.energy_kwh_measured
                                                               + p.energy_kwh_estimated)
        live_cards = []
        quiet_cards = {}
        series = {f"device:{p.device_id}" for d in chart_days for p in by_day.get(d, [])}
        series |= {f"device:{d}" for d in device_ids if devices[d].archived_at is None}

    for key in series:
        if key.startswith("device:"):
            names[key] = devices[int(key.split(":")[1])].name
    ordered = sorted(series, key=lambda k: _series_sort(k, card_order))
    if any(day in pool for day in chart_days):
        names[POOL] = POOL
        ordered.append(POOL)
        for day in chart_days:
            daily[day][POOL] = -pool.get(day, ZERO)

    today_rows = by_day.get(today, [])
    rigs = _rigs_now(db, [devices[d] for d in device_ids if devices[d].archived_at is None])
    modes: dict[str, str] = {f"device:{d}": _mode(r) for d, r in rigs.items()}
    for cards in cards_by_device.values():
        for c in cards:
            if _installed(c, today) and f"device:{c.device_id}" in modes:
                modes[card_key[c.id]] = modes[f"device:{c.device_id}"]
    for d, cards in quiet_cards.items():
        for c in cards:
            if f"device:{d}" in modes:
                modes.setdefault(card_key[c.id], modes[f"device:{d}"])
    power = (_gpu_power(db, live_cards, card_key, card_names, devices, today_parts, now,
                        [d for d in device_ids if devices[d].archived_at is None], quiet_cards)
             if kind == "gpu"
             else _asic_power(db, [d for d in device_ids if devices[d].archived_at is None],
                              devices, {p.device_id: p for p in today_rows}, now))
    index = {key: i for i, key in enumerate(ordered)}
    power["cards"].sort(key=lambda c: (index.get(c["key"], len(index)), c["_slot"]))
    for card in power["cards"]:
        del card["_slot"]
    today_figures = _day_figures(today_rows, pool.get(today, ZERO))
    power["kwh_today"] = today_figures["kwh"]
    power["cost_today"] = today_figures["electricity"]
    extra = {"detail": _detail(db, kind, today, ordered, chart_days, by_day, pool, gross,
                               power_cost, power_kwh, modes, power, today_figures,
                               _device_of(cards_by_device, card_key, live_cards, quiet_cards))
             } if detail else {}

    return {
        **extra,
        "today": today_figures if today_rows else None,
        "yesterday": (_day_figures(by_day[yesterday], pool.get(yesterday, ZERO))
                      if by_day.get(yesterday) else None),
        "month": _day_figures((p for p in rows if p.day >= month_start),
                              sum((v for d, v in pool.items() if d >= month_start), ZERO)),
        "as_of": now,
        "series": [{"key": k, "name": names[k], "index": i} for i, k in enumerate(ordered)],
        "daily": [{"day": d, "values": {k: daily[d].get(k, ZERO) for k in ordered}}
                  for d in chart_days],
        "period_totals": {k: sum((daily[d].get(k, ZERO) for d in chart_days), ZERO)
                          for k in ordered},
        "power": power,
        "expected_day": _expected_day(rigs),
        # The same day after electricity, so it reads like the chart (which is net): the power the
        # machines draw now for 24 hours, at today's price per kWh (else the tariff).
        **_expected_net(db, kind, today, _expected_day(rigs), power, today_figures),
        "machine_modes": {str(d): _mode(r) for d, r in rigs.items()},
        "machine_per_day": {str(d): cents(f)
                            for d, f in ((d, _rig_per_day(r)) for d, r in rigs.items())
                            if f is not None},
        # Machines whose figure is an estimate (labelled "تقديري"): none since round 5, when the
        # estimate from a hashrate went (`_rig_estimated`); the key is kept for the page.
        "machine_per_day_estimate": sorted(str(d) for d, r in rigs.items() if _rig_estimated(r)),
        "expected_day_estimate": any(_rig_estimated(r) for r in rigs.values()),
        "sources": _sources_view(sources, ordered, names, daily, chart_days, modes),
        "note": NOTE,
    }


def all_time(db: Session, kind: str, now: datetime, *, item_days: bool = False
             ) -> dict[str, Any]:
    """From the start (the reports page's "all" period) for one side: its totals, and each card
    (or ASIC machine) with its own all-time rental, mining, electricity, net, days and average
    day. A card's part of a machine-day is the dashboard's: rental and mining equally between the
    cards it had that day (`_add_sources`), the net and electricity as the chart splits them
    (`_card_parts`). A machine-day with no card on record goes to its nearest card (`cards_on`);
    a machine with no card at all is its own line. So the items add up to
    the totals, less the shared-pool expenses (`pool`) and plus a real electricity bill's gap in
    electricity and less it in net (`electricity_bill_gap`), which belong to no card.
    `item_days`: also {key: the days it had a row} (the earnings page's net a day for a choice of
    machines)."""
    if kind not in KINDS:
        raise ValueError("kind must be gpu or asic")
    config = cfg_service.accounting_config(db, now)
    start, end = reports.resolve_period(db, "all", None, None)
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    device_ids = sorted(distribution.kind_device_ids(db, kind))
    devices = {d.id: d for d in db.scalars(
        select(Device).where(Device.id.in_(device_ids or [-1])))}
    rows = db.scalars(select(DailyDevicePnl).where(
        DailyDevicePnl.device_id.in_(device_ids or [-1]),
        DailyDevicePnl.day >= start, DailyDevicePnl.day <= end,
    ).order_by(DailyDevicePnl.day, DailyDevicePnl.device_id)).all()
    side_assets = distribution.kind_asset_ids(db, kind)
    pool = sum((e.amount_usd for e in reports.shared_pool_expenses(db, start, end, side_assets)),
               ZERO)
    # A real electricity bill's gap, as the daily report's totals carry it: on no card.
    bill_gap = sum((g for _d, _p, g in reports._bill_gaps(  # noqa: SLF001
        db, start, end, side_assets)), ZERO)

    cards_by_device: dict[int, list[DeviceGpu]] = defaultdict(list)
    if kind == "gpu":
        for c in db.scalars(select(DeviceGpu).where(DeviceGpu.device_id.in_(device_ids or [-1]))
                            .order_by(DeviceGpu.id)):
            cards_by_device[c.device_id].append(c)
    namer = card_names_namer(db)
    card_names = _card_names(db, cards_by_device, devices, start, end, namer)
    legacy = namer.legacy()
    card_key = card_idents(cards_by_device)
    names: dict[str, str] = {}
    order: dict[str, int] = {}
    for c in sorted((c for cards in cards_by_device.values() for c in cards), key=lambda c: c.id):
        names[card_key[c.id]] = card_names[c.id]  # the latest row names the card
        order[card_key[c.id]] = min(order.get(card_key[c.id], c.id), c.id)
    shared = sorted({p.device_id for p in rows
                     if len(_on(cards_by_device, legacy, p.device_id, p.day)) > 1})
    today = accounting_day_of(now, config.timezone, config.day_start_hour)
    on_shared = set(shared)
    fingerprint = hash(tuple((p.device_id, p.day, p.energy_kwh_measured, p.energy_kwh_estimated)
                             for p in rows if p.day < today and p.device_id in on_shared))
    measured = (cached_card_kwh(db, shared, days, now, config, fingerprint)
                if shared and days else {})

    items: dict[str, dict[str, Decimal]] = {}
    seen: dict[str, set[date]] = defaultdict(set)
    for p in rows:
        on_day = _on(cards_by_device, legacy, p.device_id, p.day)
        parts = _card_parts(p, on_day, measured)
        keys = {card_id: (card_key[card_id] if card_id is not None else f"device:{p.device_id}")
                for card_id in parts}
        equal = {k: Decimal(1) for k in keys.values()}
        rental = distribution._split(p.rental_value, equal)  # noqa: SLF001
        mining = distribution._split(  # noqa: SLF001
            p.mining_value + p.mining_revenue_unconfirmed, equal)
        for card_id, (net, electricity, _kwh) in parts.items():
            key = keys[card_id]
            acc = items.setdefault(key, defaultdict(lambda: ZERO))
            acc["rental"] += rental[key]
            acc["mining"] += mining[key]
            acc["electricity"] += electricity
            acc["net"] += net
            acc["days"] += 1
            seen[key].add(p.day)
    for key in items:
        if key.startswith("device:"):
            names[key] = devices[int(key.split(":")[1])].name

    figures = _day_figures(rows, pool)
    figures["electricity"] += bill_gap
    figures["net"] -= bill_gap
    result_days = len({p.day for p in rows})
    extra = {"item_days": dict(seen)} if item_days else {}
    return {
        **extra,
        "from": start, "to": end, "pool": pool, "electricity_bill_gap": bill_gap,
        "totals": {
            "rental": figures["rental"], "mining": figures["mining"],
            "electricity": figures["electricity"], "net": figures["net"],
            "other": figures["revenue"] - figures["electricity"] - figures["net"],
            "days": result_days,
            "net_per_day": (figures["net"] / result_days).quantize(PER_DAY_QUANTUM)
            if result_days else None,
        },
        "items": [
            {"key": key, "name": names[key], "days": int(acc["days"]),
             "rental": acc["rental"], "mining": acc["mining"],
             "electricity": acc["electricity"], "net": acc["net"],
             "net_per_day": (acc["net"] / acc["days"]).quantize(PER_DAY_QUANTUM)}
            for key, acc in sorted(items.items(), key=lambda kv: _series_sort(kv[0], order))
        ],
    }


def _rigs_now(db: Session, machines: list[Device]) -> dict[int, dict[str, Any]]:
    from app.services import project  # project imports this module

    return {d.id: project._rig_now(db, d) for d in machines}  # noqa: SLF001


def _mode(rig: dict[str, Any]) -> str:
    """What the machine does now: rented, mining, idle (listed, waiting for a renter) or stopped."""
    state = rig.get("state")
    if rig.get("rental") or state == "rented":
        return "rented"
    if state == "running" or rig.get("mining_usd_per_day") is not None:
        return "mining"
    if state in ("available", "listed"):
        return "idle"
    return "stopped"


def _expected_day(rigs: dict[int, dict[str, Any]]) -> Decimal | None:
    """What a whole day brings at the current pace, before electricity: each rented machine at what
    really reached the wallet over the last day of its rental (the rentals page's "يصلك فعلاً في
    اليوم", else its contract price), each mining one at its measured earnings a day (the mining
    page). None when nothing is running. "Today" so far is only part of a day, so the strip shows
    this beside it rather than comparing a part day with yesterday's whole one."""
    figures = [f for f in (_rig_per_day(r) for r in rigs.values()) if f is not None]
    return cents(sum(figures, ZERO)) if figures else None


def _expected_net(db: Session, kind: str, today: date, gross: Decimal | None,
                  power: dict[str, Any], today_figures: dict[str, Decimal]) -> dict[str, Any]:
    """`expected_electricity_day`: a whole day of electricity at the current draw and today's price
    per kWh (the tariff before any kWh is counted today); `expected_net_day`: `expected_day` less
    it. Both None when nothing is running."""
    if gross is None:
        return {"expected_electricity_day": None, "expected_net_day": None}
    electricity = day_electricity(db, kind, today, power.get("watts_now") or ZERO, today_figures)
    return {"expected_electricity_day": electricity, "expected_net_day": gross - electricity}


def day_electricity(db: Session, kind: str, today: date, watts: Decimal,
                    today_figures: dict[str, Decimal]) -> Decimal:
    """A whole day at `watts`, at today's price per kWh (the tariff before any kWh is counted
    today), to the cent."""
    kwh, cost = today_figures["kwh"], today_figures["electricity"]
    rate = cost / kwh if kwh > 0 else None
    if rate is None:
        tariff = cfg_service.tariff_on(db, today, kind)
        rate = tariff.usd_per_kwh if tariff else ZERO
    return cents(Decimal(watts) * 24 / 1000 * rate)


def _rig_per_day(rig: dict[str, Any]) -> Decimal | None:
    """One machine's part of `expected_day`: rented at what reached the wallet over the last day
    (else its contract price), mining at its measured earnings a day; None when neither is known.
    The devices page shows it per machine (to the cent); the strip shows their sum."""
    rental = rig.get("rental")
    if rental:
        figure = rental.get("received_per_day_usd") or rental.get("usd_per_day")
    else:
        figure = rig.get("mining_usd_per_day")
    return to_decimal(figure) if figure is not None else None


def _rig_estimated(rig: dict[str, Any]) -> bool:
    """Its part of `expected_day` is an estimate, not a measurement. Nothing is estimated from a
    hashrate any more (round 5), so this stays False; the key is kept for the page."""
    return not rig.get("rental") and rig.get("mining_basis") == "hashrate_estimate" and (
        rig.get("mining_usd_per_day") is not None)


def _add_sources(sources: dict[str, dict[str, Decimal]], row: DailyDevicePnl,
                 keys: list[str]) -> None:
    """A machine-day's rental and mining income, split equally between the cards it had (as the
    partner split and the chart do), and its rented and mining hours, which every card shares:
    Clore rents the whole server and the miner runs on all its cards."""
    weights = {k: Decimal(1) for k in keys}
    rental = distribution._split(row.rental_value, weights)  # noqa: SLF001
    mining = distribution._split(  # noqa: SLF001
        row.mining_value + row.mining_revenue_unconfirmed, weights)
    estimated = distribution._split(row.mining_estimate_hashrate, weights)  # noqa: SLF001
    for k in keys:
        acc = sources.setdefault(k, defaultdict(lambda: ZERO))
        acc["rental"] += rental[k]
        acc["mining"] += mining[k]
        acc["estimated"] += estimated[k]
        acc["rental_hours"] += row.rental_hours
        acc["mining_hours"] += row.mining_hours
        acc["days"] += 1


def _sources_view(sources: dict[str, dict[str, Decimal]], ordered: list[str],
                  names: dict[str, str], daily: dict[date, dict[str, Decimal]],
                  chart_days: list[date], modes: dict[str, str]) -> dict[str, Any]:
    """Where the chart's income came from over its range: rental and mining in total, and per card
    its share of hours rented and mining, and its average day from each (over the days it was in a
    machine with results), plus its average net day as the chart shows it."""
    items = []
    for key in ordered:
        acc = sources.get(key)
        if acc is None:
            continue
        days = acc["days"]
        hours = days * 24
        net = sum((daily[d].get(key, ZERO) for d in chart_days), ZERO)
        items.append({
            "key": key, "name": names[key], "mode": modes.get(key, "stopped"),
            "days": int(days),
            "rental_usd": acc["rental"], "mining_usd": acc["mining"],
            "estimated_usd": acc["estimated"],
            "rental_pct": (acc["rental_hours"] * 100 / hours).quantize(Decimal("0.1")),
            "mining_pct": (acc["mining_hours"] * 100 / hours).quantize(Decimal("0.1")),
            "rental_per_day": cents(acc["rental"] / days),
            "mining_per_day": cents(acc["mining"] / days),
            "net_per_day": cents(net / days),
        })
    return {
        "rental_usd": sum((i["rental_usd"] for i in items), ZERO),
        "mining_usd": sum((i["mining_usd"] for i in items), ZERO),
        # The part of mining_usd (so of the chart's figures) estimated from an entered hashrate.
        "estimated_usd": sum((i["estimated_usd"] for i in items), ZERO),
        "items": items,
    }


# ---------------------------------------------------------------- power now


def _power_entry(key: str, name: str, device: str, slot: int, latest: datetime | None,
                 watts: Decimal | None, kwh: Decimal, cost: Decimal, now: datetime,
                 live: timedelta) -> dict[str, Any]:
    running = latest is not None and now - latest <= live
    return {"key": key, "name": name, "device": device,
            "watts": watts if running else None, "share": None, "estimated": False,
            "kwh_today": kwh, "cost_today": cost,
            "stopped_since": None if running else latest, "_slot": slot}


def _with_shares(cards: list[dict[str, Any]]) -> dict[str, Any]:
    total = sum((c["watts"] for c in cards if c["watts"] is not None), ZERO)
    for c in cards:
        if c["watts"] is not None and total > 0:
            c["share"] = (c["watts"] / total).quantize(SHARE_QUANTUM)
    return {"cards": cards, "watts_now": total}


def _gpu_power(db: Session, cards: list[DeviceGpu], card_key: dict[int, str],
               card_names: dict[int, str], devices: dict[int, Device],
               today_parts: dict[int | None, tuple[Decimal, Decimal, Decimal]],
               now: datetime, machine_ids: list[int],
               quiet_cards: dict[int, list[DeviceGpu]] | None = None) -> dict[str, Any]:
    with_slot = [c for c in cards if c.slot is not None]
    latest = {(d, s): (at, w) for d, s, at, w in db.execute(_LATEST_CARD, {
        "devices": [c.device_id for c in with_slot], "slots": [c.slot for c in with_slot],
        "now": now})} if with_slot else {}
    out = []
    live = cfg_service.offline_after(db, now)
    for c in cards:
        machine = devices[c.device_id].name
        at, watts = latest.get((c.device_id, c.slot), (None, None))
        _net, cost, kwh = today_parts.get(c.id, (ZERO, ZERO, ZERO))
        out.append(_power_entry(card_key[c.id], card_names[c.id], machine, c.slot or 0, at,
                                watts, kwh, cost, now, live))
    # A machine whose cards the books took out (switched off for more than a day) still belongs
    # here, as stopped since its last reading, rather than vanishing from the list.
    with_cards = {c.device_id for c in cards}
    quiet = [d for d in machine_ids if d not in with_cards]
    if quiet:
        last = dict(db.execute(select(TelemetryReading.device_id,
                                      func.max(TelemetryReading.measured_at))
                               .where(TelemetryReading.device_id.in_(quiet),
                                      TelemetryReading.measured_at <= now)
                               .group_by(TelemetryReading.device_id)).all())
        for d in quiet:
            name = devices[d].name
            nearest = (quiet_cards or {}).get(d) or []
            if not nearest:
                out.append(_power_entry(f"device:{d}", name, name, 99, last.get(d), None,
                                        ZERO, ZERO, now, live))
            for c in nearest:  # its card, stopped since the machine's last reading
                _net, cost, kwh = today_parts.get(c.id, (ZERO, ZERO, ZERO))
                out.append(_power_entry(card_key[c.id], card_names[c.id], name, 99,
                                        last.get(d), None, kwh, cost, now, live))
    return _with_shares(out)


def _asic_power(db: Session, device_ids: list[int], devices: dict[int, Device],
                today_rows: dict[int, DailyDevicePnl], now: datetime) -> dict[str, Any]:
    boards: dict[int, list[tuple[int, datetime, Decimal | None]]] = defaultdict(list)
    if device_ids:
        for device_id, gpu, at, watts in db.execute(_LATEST_MACHINE,
                                                     {"devices": device_ids, "now": now}):
            if at is not None:
                boards[device_id].append((gpu, at, watts))
    out = []
    live = cfg_service.offline_after(db, now)
    for device_id in device_ids:
        latest = boards.get(device_id, [])
        whole = [w for gpu, _at, w in latest if gpu == -1 and w is not None]
        parts = [w for _gpu, _at, w in latest if w is not None]
        watts = sum(whole, ZERO) if whole else (sum(parts, ZERO) if parts else None)
        row = today_rows.get(device_id)
        name = devices[device_id].name
        entry = _power_entry(
            f"device:{device_id}", name, name, 0, latest[0][1] if latest else None, watts,
            row.energy_kwh_measured + row.energy_kwh_estimated if row else ZERO,
            row.electricity_cost if row else ZERO, now, live)
        if entry["watts"] is None and entry["stopped_since"] is None and latest:
            # Reporting (temperature, hashrate) but with no power sensor: the watts entered for the
            # machine stand in, marked as an estimate, as the day's electricity already does.
            from app.services import machines  # machines imports project, which imports this

            rated = machines.rated_power(db, device_id)
            if rated:
                entry["watts"], entry["estimated"] = Decimal(rated), True
        out.append(entry)
    return _with_shares(out)

"""The overview page (spec.md, page 1) for one side of the panel (gpu or asic).

Nothing is reckoned afresh; every figure is one another page already shows:
- hero.month and hero.lifetime (lead's decision, 2026-12-17): the side's own revenue, electricity
  and net at the coins' worth now, as the reports count them (`side_totals`: the machines' rows,
  less shared-pool expenses, a real bill's gap in electricity): this month to date, and from the
  start, which is the earnings page's lifetime. So the month is never below the last 7 days of the
  same month. `mine` is the signed-in partner's part on the partners page's statement
  (`project.partners_statement`) at the same worth: their net plus their coins' price change (the
  running month's, from the start for lifetime; a paid month keeps its payment's prices).
  `unassigned_net` is the side's net less all the partners' (net and price change): money that
  reaches no partner (a project with no contributions yet, electricity charged to nobody...).
- hero.recovery: the funded projects (with contributions) only, all five figures from the
  statement's partners: capital = their contributions, recovered = their net from the start plus
  their price change, `project._recovery` at their average realized net a day over the last
  RECOVERY_DAYS days. A project nobody has entered contributions for (made by the panel for a new
  card) has no capital to recover and its net, still given to nobody, doesn't pay back the others.
  `mine` is that partner's own recovery there, on the same rule.
- hero.open_due / open_count: the dues page's open ended months (`dues.open_count`).
- kpis, pulse, fleet, projections: the dashboard's view (`home.wide_view` over the week): its day
  figures, its machines' pace a day (`expected_day`, `machine_per_day`), modes, power now and a
  day of electricity at the current draw.
- Salad (salad.md): the source and a Salad machine's state come from `salad.link_source` and
  `salad.machine_state`. A busy Salad machine's pace is `salad.rate_now` an hour: an estimate, so
  it is in the pace figures (per hour, per day, projections) and never in a net or income figure.
- The balance is the Clore wallet as the wallets endpoint values it (each currency at its latest
  USD rate). The panel can't read Salad's balance (the owner enters lifetime earnings only), so
  Salad is not part of it. The Clore wallet holds GPU rental money: the ASIC side has none.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO, cents
from app.core.timeutil import accounting_day_bounds, accounting_day_of
from app.models import DailyDevicePnl, Partner, PartnerAllocation, PlatformSnapshot, User
from app.models.common import DistributionNature
from app.services import coin_value, distribution, dues, home, project, reports, salad, sync
from app.services import settings as cfg_service

KINDS = home.KINDS
Q = Decimal("0.00000001")  # what the books keep; the pages show cents
CENT = Decimal("0.01")
PULSE_DAYS = 7
STOPPED = "stopped"
# A running machine with no rate now is paced at its average income over its completed days with
# rows among the last RECENT_DAYS (the earnings page's projections.recent window).
RECENT_DAYS = 7
RUNNING = ("rented", "mining", "salad")


@dataclass
class Machine:
    """One series of the dashboard's chart (a card on GPU, a machine on ASIC) as it is now."""

    key: str
    device_id: int
    name: str
    source: str  # "clore" | "mining" | "salad" | "none"
    state: str  # "rented" | "mining" | "salad" | "idle" | "stopped"
    live: bool  # listed in power now (a machine not archived)
    per_day: Decimal | None  # its part of its machine's pace a day, before electricity
    stopped_since: datetime | None
    # Its pace is an estimate: a Salad rate now, a hashrate estimate, or its recent days' average.
    estimate: bool = False

    @property
    def per_hour(self) -> Decimal | None:
        return (self.per_day / 24).quantize(Q) if self.per_day is not None else None


def today_of(db: Session, now: datetime) -> date:
    config = cfg_service.accounting_config(db, now)
    return accounting_day_of(now, config.timezone, config.day_start_hour)


def side_first_day(db: Session, kind: str, today: date) -> date | None:
    """The side's first day with a machine row (the electricity page's "all" start)."""
    return db.scalar(select(func.min(DailyDevicePnl.day)).where(
        DailyDevicePnl.device_id.in_(distribution.kind_device_ids(db, kind) or [-1]),
        DailyDevicePnl.day <= today))


@dataclass
class Now:
    machines: list[Machine]
    # The side's pace a day before electricity: the dashboard's `expected_day`, plus each busy
    # Salad machine (which has no figure there) at its rate now x 24. None when nothing earns.
    per_day: Decimal | None
    # The pace holds an estimate: a busy Salad machine at its rate now, or a machine's mining
    # reckoned from its hashrate (the dashboard's `expected_day_estimate`), or a running machine
    # at its recent days' average.
    estimate: bool = False

    @property
    def unpriced(self) -> list[str]:
        """Running machines (rented, mining, Salad) with no pace (no rate, no recent days): left
        out of the projections' income and electricity alike. An idle machine still draws: its
        electricity stays in, a loss."""
        return [m.key for m in self.fleet if m.per_day is None and m.state in RUNNING]

    @property
    def per_hour(self) -> Decimal | None:
        return (self.per_day / 24).quantize(Q) if self.per_day is not None else None

    @property
    def fleet(self) -> list[Machine]:
        return [m for m in self.machines if m.live]


def machines_now(db: Session, view: dict[str, Any], now: datetime) -> Now:
    """Every series of a `home.wide_view` but the shared-pool one, in the chart's order.

    State: a Salad machine's is `salad.machine_state`; any other's the dashboard's mode. A series
    not in power now (a card taken out, an archived machine) is stopped, with no source: it keeps
    its past figures only, and its old machine's link isn't its own. Pace a day: the dashboard's
    figure for the machine (`machine_per_day`), else for a busy Salad machine its rate now x 24;
    split equally between the machine's series in power now, as the chart splits a machine-day."""
    detail = view["detail"]
    today = today_of(db, now)
    keys = [s["key"] for s in view["series"] if s["key"] != home.POOL]
    names = {s["key"]: s["name"] for s in view["series"]}
    devices: dict[str, int] = detail["devices"]
    power = {c["key"]: c for c in view["power"]["cards"]}
    ids = sorted({devices[k] for k in keys})
    sources = salad.link_source(db, ids, today)
    shown: dict[int, list[str]] = defaultdict(list)
    for k in keys:
        if k in power:
            shown[devices[k]].append(k)
    salad_state = {d: salad.machine_state(db, d, now) for d in ids
                   if sources[d] == "salad" and shown[d]}
    per_day: dict[int, Decimal] = {int(d): Decimal(v) for d, v in view["machine_per_day"].items()}
    extra = ZERO
    for d, state in salad_state.items():
        if d not in per_day and state == "salad":
            rate = salad.rate_now(db, d, now)
            if rate is not None:
                per_day[d] = (rate * 24).quantize(Q)
                extra += per_day[d]
    estimated = {int(d) for d in view.get("machine_per_day_estimate", [])} | {
        d for d, state in salad_state.items() if state == "salad" and d in per_day
        and str(d) not in view["machine_per_day"]}
    running = {d for d in ids if shown[d] and d not in per_day and (
        salad_state[d] == "salad" if d in salad_state
        else any(detail["modes"].get(k) in RUNNING for k in shown[d]))}
    for d, figure in _recent_per_day(db, running, today).items():
        per_day[d] = figure
        extra += figure
        estimated.add(d)
    expected = view["expected_day"]
    pace = None if expected is None and not extra else (expected or ZERO) + extra
    out = []
    for k in keys:
        d = devices[k]
        live = k in power
        if not live:
            state = STOPPED
        elif d in salad_state:
            state = salad_state[d] or STOPPED
        else:
            state = detail["modes"].get(k, STOPPED)
        share = None
        if live and d in per_day:
            share = distribution._split(  # noqa: SLF001 - the chart's equal split
                per_day[d], {x: Decimal(1) for x in shown[d]})[k]
        out.append(Machine(k, d, names[k], sources[d] if live else "none", state, live, share,
                           power[k]["stopped_since"] if live else None,
                           live and share is not None and d in estimated))
    return Now(out, pace, bool(extra) or bool(view.get("expected_day_estimate")))


def _recent_per_day(db: Session, device_ids: set[int], today: date) -> dict[int, Decimal]:
    """Each machine's income a day before electricity (rental, mining and unconfirmed mining at
    the coins' worth now, as the chart counts it) averaged over its completed days with rows among
    the last RECENT_DAYS. A machine with no such day has none."""
    if not device_ids:
        return {}
    days: dict[int, list[Decimal]] = defaultdict(list)
    for row in db.scalars(select(DailyDevicePnl).where(
            DailyDevicePnl.device_id.in_(device_ids),
            DailyDevicePnl.day >= today - timedelta(days=RECENT_DAYS),
            DailyDevicePnl.day < today)):
        days[row.device_id].append(
            row.rental_value + row.mining_value + row.mining_revenue_unconfirmed)
    return {d: cents(sum(v, ZERO) / len(v)) for d, v in days.items()}


def pace_electricity(db: Session, kind: str, view: dict[str, Any],
                     machines: list[Machine]) -> Decimal:
    """A whole day of electricity for `machines` at their draw now (`home.day_electricity`), less
    the running ones with no pace (`Now.unpriced`): a running machine's electricity never goes in
    without its income. An idle machine's does: it draws and earns nothing."""
    counted = {m.key for m in machines
               if m.live and (m.per_day is not None or m.state not in RUNNING)}
    watts = sum((c["watts"] for c in view["power"]["cards"]
                 if c["key"] in counted and c["watts"] is not None), ZERO)
    days = view["detail"]["days"]
    return home.day_electricity(db, kind, days[-1]["day"], watts, days[-1])


def last_24h_part(db: Session, now: datetime) -> Decimal:
    """The part of yesterday that lies in the last 24 hours. The books are daily (one row per
    machine and accounting day), so "the last 24 hours" is today's rows so far plus yesterday's
    rows prorated by the hours of yesterday inside [now - 24 h, now]."""
    config = cfg_service.accounting_config(db, now)
    today = accounting_day_of(now, config.timezone, config.day_start_hour)
    start, end = accounting_day_bounds(today - timedelta(days=1), config.timezone,
                                       config.day_start_hour)
    inside = (end - max(start, now - timedelta(hours=24))).total_seconds()
    length = (end - start).total_seconds()
    if inside <= 0 or length <= 0:
        return ZERO
    return min(Decimal(str(inside)) / Decimal(str(length)), Decimal(1))


def last_24h(today: Decimal, yesterday: Decimal, part: Decimal) -> Decimal:
    return (today + yesterday * part).quantize(Q)


def side_totals(db: Session, kind: str, first: date, last: date) -> dict[str, Decimal]:
    """The side's revenue, electricity and net over [first, last] as the reports count them: the
    machines' rows at the coins' worth now (`home._day_figures`), less the shared-pool expenses,
    with a real bill's gap in electricity and net (`home.all_time` over "all")."""
    figures = project.side_figures(db, kind, first, last)  # the statement's totals row's
    return {k: figures[k] for k in ("revenue", "electricity", "net")}


def _recent(db: Session, assets: set[int], today: date) -> tuple[Decimal, int]:
    """The realized net of these assets over the last RECOVERY_DAYS days and how many of them had
    results: what partners_statement adds up for each partner (`recent_net`, `recent_days`)."""
    rows = db.execute(
        select(PartnerAllocation.day, func.sum(PartnerAllocation.net_usd))
        .where(PartnerAllocation.asset_id.in_(assets or [-1]),
               PartnerAllocation.nature == DistributionNature.REALIZED,
               PartnerAllocation.day >= today - timedelta(days=project.RECOVERY_DAYS - 1),
               PartnerAllocation.day <= today)
        .group_by(PartnerAllocation.day)).all()
    return sum((net for _day, net in rows), ZERO), len(rows)


def _recovered(row: dict[str, Any]) -> dict[str, Any]:
    """A partner's recovery with their coins' price change in what they recovered."""
    rec = row["recovery"]
    return project._recovery(  # noqa: SLF001
        rec["capital"], rec["recovered"] + row["price_diff"], rec["recent_net"],
        rec["recent_days"])


def recovery(db: Session, today: date, statement: dict[str, Any],
             mine: dict[str, Any] | None) -> dict[str, Any]:
    funded = {p["id"] for p in statement["projects"] if p["capital_usd"] > 0}
    partners = statement["partners"]
    capital = sum((p["recovery"]["capital"] for p in partners), ZERO)
    recovered = sum((p["recovery"]["recovered"] + p["price_diff"] for p in partners), ZERO)
    assets: set[int] = set()
    for project_id in funded:
        assets |= distribution.project_asset_ids(db, project_id)
    recent, days = _recent(db, assets, today)
    figures = project._recovery(capital, recovered, recent, days)  # noqa: SLF001
    if capital <= 0:
        figures["days_left"] = None  # nothing to recover, which is not "recovered"
    theirs = _recovered(mine) if mine else None
    return {
        **{k: figures[k] for k in ("capital", "recovered", "remaining", "recovered_pct",
                                   "days_left", "avg_daily")},
        "mine": ({k: theirs[k] for k in ("capital", "recovered", "remaining", "recovered_pct")}
                 if theirs else None),
    }


def balance(db: Session, kind: str, now: datetime) -> dict[str, Any]:
    """The Clore wallet as last read, each currency at its latest USD rate (as GET /api/wallets
    totals it). GPU side only; Salad's balance is not known to the panel."""
    if kind != "gpu":
        return {"usd": None, "parts": []}
    snap = db.scalars(select(PlatformSnapshot).where(PlatformSnapshot.endpoint == "wallets")
                      .order_by(desc(PlatformSnapshot.captured_at)).limit(1)).first()
    if snap is None:
        return {"usd": None, "parts": []}
    total = ZERO
    for code, amount in sync._wallet_balances(snap.payload).items():  # noqa: SLF001
        if code == "USD":
            total += amount
            continue
        fx = cfg_service.fx_rate_at(db, code, "USD", now)
        if fx is not None:
            total += amount * fx.rate
    return {"usd": total, "parts": [{"platform": "clore", "usd": total,
                                     "read_at": snap.captured_at}]}


def _partner_row(statement: dict[str, Any], partner_id: int | None) -> dict[str, Any] | None:
    if partner_id is None:
        return None
    return next((p for p in statement["partners"] if p["id"] == partner_id), None)


def _hero(totals: dict[str, Decimal], statement: dict[str, Any], mine: dict[int, Decimal],
          partner_id: int | None) -> dict[str, Any]:
    """`statement`: the partners page's for the same days; `mine`: each partner's net and price
    change, as their statement shows it. What reaches no partner is the statement's own
    `unassigned` row (`project.reconcile`), so the two pages agree to the cent."""
    unassigned = statement["unassigned"]["net"]
    # The statement's totals row, cents settled with its rows (`project.reconcile`).
    totals = {**totals, **{k: statement["side"][k] for k in ("revenue", "electricity", "net")}}
    return {**totals, "mine": None if partner_id is None else mine.get(partner_id, ZERO),
            "unassigned_net": unassigned if unassigned else ZERO.quantize(CENT)}


def overview(db: Session, kind: str, user: User | None, now: datetime) -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError("kind must be gpu or asic")
    today = today_of(db, now)
    partner = db.get(Partner, user.partner_id) if user and user.partner_id else None
    pid = partner.id if partner else None

    month = project.partners_statement(db, kind, today.replace(day=1), today)
    first_month = dues.first_due_month(db)
    if dues.month_key(today) >= first_month:
        # The partners page's month view (api/partners.py): its net is in the dues' cents.
        dues.month_view(db, kind, dues.month_key(today), month)
    first, last = reports.resolve_period(db, "all", None, None)
    ever = project.partners_statement(db, kind, first, last)
    side = {p.id for p in project.book_projects(db, kind)}
    running = dues.running_month(today, first_month)
    month_parts = {p["id"]: p["net"] for p in month["partners"]}
    for (who, project_id, key), value in coin_value.price_changes(db, by_month=True).items():
        if project_id in side and key == running:
            month_parts[who] = month_parts.get(who, ZERO) + value
    ever_parts = {p["id"]: p["net"] + p["price_diff"] for p in ever["partners"]}
    open_dues = dues.open_count(db, kind)

    view = home.wide_view(db, kind, PULSE_DAYS, now)
    days = view["detail"]["days"]
    pace = machines_now(db, view, now)
    fleet, per_day = pace.fleet, pace.per_day
    electricity_day = pace_electricity(db, kind, view, fleet)
    top = max((m for m in fleet if m.per_day is not None), key=lambda m: m.per_day,
              default=None)
    part = last_24h_part(db, now)
    order = {m.key: i for i, m in enumerate(fleet)}

    return {
        "kind": kind, "as_of": now, "today": today,
        "me": {"partner_id": pid, "name": partner.name if partner else None},
        "hero": {
            "month": _hero(side_totals(db, kind, today.replace(day=1), today), month,
                           month_parts, pid),
            "recovery": recovery(db, today, ever, _partner_row(ever, pid)),
            "lifetime": {**_hero(side_totals(db, kind, first, last), ever, ever_parts, pid),
                         "since": side_first_day(db, kind, today)},
            "open_due": open_dues["open_usd"], "open_count": open_dues["open_count"],
        },
        # Income before electricity (the strip of the screenshots); the pace includes busy Salad
        # machines at their rate now (an estimate).
        "kpis": {
            "per_hour": pace.per_hour,
            "per_day": per_day,
            "estimate": pace.estimate,
            "last_24h": last_24h(days[-1]["revenue"], days[-2]["revenue"], part),
            "last_7d": sum((d["revenue"] for d in days), ZERO),
            "online": sum(1 for m in fleet if m.state != STOPPED),
            "machines": len(fleet),
        },
        "pulse": {
            "days": [{k: d[k] for k in ("day", "revenue", "electricity", "net")} for d in days],
            "balance": balance(db, kind, now),
        },
        "fleet": [
            {"key": m.key, "device_id": m.device_id, "name": m.name, "source": m.source,
             "state": m.state, "per_hour": m.per_hour, "estimate": m.estimate,
             "since": m.stopped_since if m.state == STOPPED else None}
            # Stopped ones first, then the chart's order.
            for m in sorted(fleet, key=lambda m: (m.state != STOPPED, order[m.key]))
        ],
        "projections": {
            "day": per_day,
            "month": per_day * 30 if per_day is not None else None,
            # After electricity: a whole day at the current draw and today's price per kWh.
            "net_day": per_day - electricity_day if per_day is not None else None,
            "top": ({"key": top.key, "name": top.name, "per_day": top.per_day}
                    if top is not None else None),
            # Running machines with no pace: out of the day's income and electricity alike.
            "unpriced": pace.unpriced,
        },
    }

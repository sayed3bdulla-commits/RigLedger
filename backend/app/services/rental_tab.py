"""The devices page's «Rental and wallet» tab: one read for the whole tab.

- Received: what really reached the Clore wallet, net of Clore's fee, is the wallet increases the
  sync books per machine (`clore-wallet:` revenue records; an excluded deposit is not counted).
  Clore has no per-contract earnings, so a rental's received money is the increases booked for its
  machine inside its window: from its start to its end (or now), plus GRACE for the reading that
  sees the last payment. A credit two contracts of one machine could both claim (a second tenant
  on the same machine) is split between them by their price, so nothing is counted twice. A rental
  entered with its own revenue (by hand or by CSV) keeps that figure instead.
- Cards: a machine's figures are split equally between the cards it had that day (the panel's
  rule everywhere, `distribution._device_weights`), at the coin's last decimal, so the cards of a
  machine add up to it exactly. A card is the physical card (`home.card_idents`), whichever
  machine or rows the books keep for it. A machine with no card on record that day gives its part
  to its nearest card (`home.cards_on`); one with no card at all keeps it as "machine:<id>"
  (named after the machine); a credit no machine took is "none". A rental's price
  and received money go to the cards day by day over its run, so a card installed during it has
  only its own days.
- Balance per card: every coin that arrived (the opening balance included, as `wallet_shares`
  counts it) split the same way, worth what it is worth today. The wallet's balance itself is the
  wallets page's figure (`total_usd`).
- Uptime: `uptime.device_uptime` over the last UPTIME_DAYS days, from the panel's own readings.
  Clore's own reliability figure is not in its API.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO, allocate
from app.core.timeutil import accounting_day_bounds, accounting_day_of
from app.models import (
    Device,
    DeviceGpu,
    DeviceStatusSnapshot,
    PlatformSnapshot,
    Rental,
    RevenueRecord,
)
from app.models.common import RentalStatus, RevenueNature
from app.services import card_names, distribution, home, project, uptime, wallet_shares
from app.services import settings as cfg_service
from app.services.settings import AccountingConfig
from app.services.sync import _wallet_balances

CREDIT_PREFIX = "clore-wallet:"
GRACE = timedelta(minutes=20)  # the wallet is read every 15 minutes
UPTIME_DAYS = 30
DAY = timedelta(days=1)
Q = Decimal("0.00000001")
NONE = "none"


# ---------------------------------------------------------------- helpers


def latest_rate(db: Session, currency: str, now: datetime) -> Decimal | None:
    """The rate the wallets page uses: the latest one."""
    if currency == "USD":
        return Decimal(1)
    fx = cfg_service.fx_rate_at(db, currency, "USD", now)
    return fx.rate if fx else None


def wallet_now(db: Session, now: datetime) -> dict[str, Any]:
    """What the wallet holds, worth today: the same figure as GET /api/wallets `total_usd`."""
    snap = db.scalars(
        select(PlatformSnapshot)
        .where(PlatformSnapshot.endpoint == "wallets")
        .order_by(desc(PlatformSnapshot.captured_at))
        .limit(1)
    ).first()
    balances = _wallet_balances(snap.payload) if snap else {}
    total = ZERO
    for code, balance in balances.items():
        rate = latest_rate(db, code, now)
        total += balance * rate if rate is not None else ZERO
    return {"read_at": snap.captured_at if snap else None, "balances": balances, "total_usd": total}


def _wallet_credits(db: Session, device_ids: set[int] | None = None) -> list[RevenueRecord]:
    """The wallet increases booked per machine (not the opening balance), excluded ones left out."""
    query = select(RevenueRecord).where(
        RevenueRecord.source_record_id.like(CREDIT_PREFIX + "%"),
        RevenueRecord.superseded_by_id.is_(None),
    )
    if device_ids is not None:
        query = query.where(RevenueRecord.device_id.in_(device_ids or [-1]))
    return list(db.scalars(query.order_by(RevenueRecord.period_end, RevenueRecord.id)))


def _end(r: Rental, now: datetime) -> datetime:
    return r.ended_at if r.ended_at is not None else now


def _price_weight(db: Session, r: Rental) -> Decimal | None:
    """The contract's dollars a day, or None when it has no dollar price."""
    usd = project.rental_money(db, r)["usd_per_day"]
    return usd if usd is not None and usd > 0 else None


def ran(r: Rental, now: datetime) -> bool:
    """A rental that ran at least a minute: the history hides the others; they take no credit."""
    return (_end(r, now) - r.started_at) >= timedelta(minutes=1)


def assign_credits(
    db: Session, rentals: list[Rental], credits: list[RevenueRecord], now: datetime
) -> dict[int, list[tuple[RevenueRecord, Decimal]]]:
    """{rental id: [(credit, the part of it that is this rental's)]}. A credit belongs to the
    rentals of its machine whose window holds it; inside a contract beats the grace after one.
    Shared between contracts by their dollar price, or equally when one of them has none. A
    rental that never ran (under a minute) takes nothing."""
    by_device: dict[int, list[Rental]] = defaultdict(list)
    for r in rentals:
        if r.device_id is not None and r.status is not RentalStatus.CANCELLED and ran(r, now):
            by_device[r.device_id].append(r)
    weights: dict[int, Decimal | None] = {}
    out: dict[int, list[tuple[RevenueRecord, Decimal]]] = defaultdict(list)
    for c in credits:
        mine = by_device.get(c.device_id or -1, [])
        at = c.period_end
        inside = [r for r in mine if r.started_at < at <= _end(r, now)]
        if not inside:
            inside = [r for r in mine
                      if r.ended_at is not None and r.ended_at < at <= r.ended_at + GRACE]
        if not inside:
            continue
        if len(inside) == 1:
            out[inside[0].id].append((c, Decimal(1)))
            continue
        for r in inside:
            if r.id not in weights:
                weights[r.id] = _price_weight(db, r)
        priced = {r.id: weights[r.id] for r in inside}
        if any(w is None for w in priced.values()):
            priced = dict.fromkeys(priced, Decimal(1))
        total = sum((w for w in priced.values() if w is not None), ZERO)
        for r in inside:
            out[r.id].append((c, (priced[r.id] or ZERO) / total))
    return out


def _linked_actual(db: Session, rental_ids: list[int]) -> dict[int, Decimal]:
    """Revenue entered against a rental itself (by hand or from a CSV)."""
    rows = db.execute(
        select(RevenueRecord.rental_id, func.sum(RevenueRecord.usd_net_amount))
        .where(RevenueRecord.rental_id.in_(rental_ids or [-1]),
               RevenueRecord.nature == RevenueNature.ACTUAL,
               RevenueRecord.superseded_by_id.is_(None))
        .group_by(RevenueRecord.rental_id)
    ).all()
    return {rid: total for rid, total in rows if total is not None}


def received_by_rental(db: Session, rentals: list[Rental], now: datetime) -> dict[int, Decimal]:
    """What really reached the wallet for each rental, net of Clore's fee (see the module doc).
    Every rental of the same machines takes part, so a shared credit is never counted twice."""
    devices = {r.device_id for r in rentals if r.device_id is not None}
    all_rentals = list(db.scalars(select(Rental).where(Rental.device_id.in_(devices or [-1]))))
    parts = assign_credits(db, all_rentals, _wallet_credits(db, devices), now)
    linked = _linked_actual(db, [r.id for r in rentals])
    out: dict[int, Decimal] = {}
    for r in rentals:
        if r.id in linked:
            out[r.id] = linked[r.id]
        elif r.device_id is not None:
            mine = parts.get(r.id, [])
            out[r.id] = sum(((c.usd_net_amount or ZERO) * share for c, share in mine), ZERO)
    return out


# ---------------------------------------------------------------- cards


class Cards:
    """Which physical cards a machine had on a day, and the card's name and machine now."""

    def __init__(self, db: Session, device_ids: list[int], devices: dict[int, Device],
                 first: date, today: date) -> None:
        self.db = db
        self.by_device: dict[int, list[DeviceGpu]] = defaultdict(list)
        for c in db.scalars(select(DeviceGpu).where(DeviceGpu.device_id.in_(device_ids or [-1]))
                            .order_by(DeviceGpu.id)):
            self.by_device[c.device_id].append(c)
        self.namer = card_names.Namer(db)
        names = home._card_names(db, self.by_device, devices, first, today,  # noqa: SLF001
                                 self.namer)
        self.legacy = self.namer.legacy()
        self.ident = home.card_idents(self.by_device)
        self.name: dict[str, str] = {}
        self.device: dict[str, int] = {}
        self.order: dict[str, int] = {}
        for cards in self.by_device.values():
            for c in sorted(cards, key=lambda c: c.id):  # the latest row names the card
                key = self.ident[c.id]
                self.name[key] = names[c.id]
                self.device[key] = c.device_id
                self.order[key] = min(self.order.get(key, c.id), c.id)
        self._cache: dict[tuple[int, date], list[str]] = {}

    def on(self, device_id: int | None, day: date) -> list[str]:
        if device_id is None:
            return [NONE]
        key = (device_id, day)
        if key not in self._cache:
            keys = [self.ident[c.id]
                    for c in home.cards_on(self.by_device.get(device_id, []), day,
                                           self.legacy.get(device_id))]
            self._cache[key] = keys or [f"machine:{device_id}"]
        return self._cache[key]

    def split(self, amount: Decimal, device_id: int | None, day: date) -> dict[str, Decimal]:
        """`amount` split equally between the cards on that day, adding up to it exactly."""
        keys = self.on(device_id, day)
        exact = amount.quantize(Q)
        if len(keys) == 1:
            return {keys[0]: exact}
        return allocate(exact, dict.fromkeys(keys, Decimal(1)), quantum=Q)


# ---------------------------------------------------------------- machines


def _scalar(v: Any) -> Any:
    return v if isinstance(v, (str, int, float)) and not isinstance(v, bool) else None


def _server(db: Session, device_id: int) -> dict[str, Any] | None:
    """The machine's entry in the latest Clore `my_servers` reading."""
    row = db.execute(
        select(DeviceStatusSnapshot.external_id, PlatformSnapshot.payload,
               DeviceStatusSnapshot.captured_at)
        .join(PlatformSnapshot, PlatformSnapshot.id == DeviceStatusSnapshot.raw_snapshot_id)
        .where(DeviceStatusSnapshot.device_id == device_id,
               PlatformSnapshot.endpoint == "my_servers")
        .order_by(desc(DeviceStatusSnapshot.captured_at))
        .limit(1)
    ).first()
    if row is None:
        return None
    name, payload, at = row
    servers = payload.get("servers") if isinstance(payload, dict) else None
    raw = next((s for s in servers or [] if isinstance(s, dict) and s.get("name") == name), None)
    if raw is None:
        return None
    specs = raw.get("specs") if isinstance(raw.get("specs"), dict) else {}
    net = specs.get("net") if isinstance(specs.get("net"), dict) else {}
    pricing = raw.get("pricing") if isinstance(raw.get("pricing"), dict) else {}
    return {
        "name": name,
        "read_at": at,
        "online": raw.get("online") if isinstance(raw.get("online"), bool) else None,
        "rental_state": _scalar(raw.get("rental_state")),
        "visibility": _scalar(raw.get("visibility")),
        "pricing": {k: str(v) for k, v in pricing.items() if _scalar(v) is not None},
        "specs": {
            "cpu": _scalar(specs.get("cpu")),
            "cpus": _scalar(specs.get("cpus")),
            "ram": _scalar(specs.get("ram")),
            "disk": _scalar(specs.get("disk")),
            "disk_speed": _scalar(specs.get("disk_speed")),
            "gpu": _scalar(specs.get("gpu")),
            "gpuram": _scalar(specs.get("gpuram")),
            "net_down": _scalar(net.get("down")),
            "net_up": _scalar(net.get("up")),
        },
    }


def _listed_usd(db: Session, pricing: dict[str, str], now: datetime) -> Decimal | None:
    """The price the machine is listed at a day, in dollars, for a machine not rented."""
    from app.integrations.clore import currency_code, to_decimal

    for name, value in pricing.items():
        amount = to_decimal(value)
        rate = latest_rate(db, currency_code(name), now)
        if amount is not None and amount > 0 and rate is not None:
            return amount * rate
    return None


# ---------------------------------------------------------------- the view


def _new_view() -> dict[str, Any]:
    return {"coins": defaultdict(lambda: ZERO), "coins_usd": ZERO, "booked_usd": ZERO,
            "period_usd": ZERO, "day_usd": ZERO}


def view(db: Session, days: int, now: datetime) -> dict[str, Any]:
    config = cfg_service.accounting_config(db, now)
    cards_day = lambda at: accounting_day_of(at, config.timezone, config.day_start_hour)  # noqa: E731
    today = cards_day(now)
    device_ids = sorted(distribution.kind_device_ids(db, "gpu"))
    devices = {d.id: d for d in db.scalars(select(Device).where(Device.id.in_(device_ids or [-1])))}
    live = [d for d in device_ids if devices[d].archived_at is None]
    cards = Cards(db, device_ids, devices, today - timedelta(days=days), today)
    since = now - timedelta(days=days)

    # Every coin that arrived (the balance by card) and what arrived in the period and the day.
    views: dict[str, dict[str, Any]] = defaultdict(_new_view)
    rates: dict[str, Decimal | None] = {}
    for rec in wallet_shares._clore_records(db):  # noqa: SLF001
        day = cards_day(rec.period_end)
        coin_parts = cards.split(rec.net_amount, rec.device_id, day)
        usd_parts = cards.split(rec.usd_net_amount or ZERO, rec.device_id, day)
        if rec.currency not in rates:
            rates[rec.currency] = latest_rate(db, rec.currency, now)
        rate = rates[rec.currency]
        is_credit = rec.source_record_id.startswith(CREDIT_PREFIX)
        for key, coins in coin_parts.items():
            v = views[key]
            v["coins"][rec.currency] += coins
            v["coins_usd"] += coins * rate if rate is not None else ZERO
            v["booked_usd"] += usd_parts[key]
            if is_credit and rec.period_end > since:
                v["period_usd"] += usd_parts[key]
            if is_credit and rec.period_end > now - DAY:
                v["day_usd"] += usd_parts[key]

    # Machines now: their rental, their Clore entry and their uptime.
    active = {r.device_id: r for r in db.scalars(
        select(Rental).where(Rental.status == RentalStatus.ACTIVE,
                             Rental.device_id.in_(live or [-1]))
        .order_by(Rental.started_at))}
    machines = []
    for device_id in live:
        d = devices[device_id]
        r = active.get(device_id)
        money = project.rental_money(db, r) if r else None
        server = _server(db, device_id)
        up = uptime.device_uptime(db, d, now - timedelta(days=UPTIME_DAYS), now, now)
        machines.append({
            "id": device_id,
            "name": d.name,
            "cards": cards.on(device_id, today),
            "rented": r is not None,
            "rental": None if r is None else {
                "id": r.id, "rental_type": r.rental_type.value, "started_at": r.started_at,
                "expected_end_at": r.expected_end_at, "currency": r.currency,
                "price_per_day": money["price_per_day"] if money else None,
                "usd_per_day": money["usd_per_day"] if money else None,
            },
            "listed_usd_per_day": _listed_usd(db, server["pricing"], now) if server else None,
            "server": server,
            "uptime": {"percent": up["percent"], "running_seconds": up["running_seconds"],
                       "window_seconds": up["window_seconds"], "source": up["source"],
                       "online": up["online"]},
        })

    # Each card's part of its machine's strip figures.
    strip: dict[str, dict[str, Any]] = {}
    for m in machines:
        keys = m["cards"]
        per_day = m["rental"]["usd_per_day"] if m["rental"] else None
        parts = (cards_split_usd(per_day, keys) if per_day is not None else {})
        for key in keys:
            strip[key] = {
                "device_id": m["id"],
                "rented": m["rented"],
                "usd_per_day": parts.get(key),
                "ends_at": m["rental"]["expected_end_at"] if m["rental"] else None,
                "uptime_percent": m["uptime"]["percent"],
            }
    run = sum((m["uptime"]["running_seconds"] for m in machines), 0)
    window = sum((m["uptime"]["window_seconds"] for m in machines), 0)
    rented = [m for m in machines if m["rented"]]
    all_strip = {
        "device_id": None,
        "rented": bool(rented),
        "rented_machines": len(rented),
        "machines": len(machines),
        "usd_per_day": (sum((m["rental"]["usd_per_day"] for m in rented
                             if m["rental"]["usd_per_day"] is not None), ZERO)
                        if rented else None),
        "ends_at": min((m["rental"]["expected_end_at"] for m in rented
                        if m["rental"]["expected_end_at"]), default=None),
        "uptime_percent": round(run * 100 / window, 1) if window else None,
    }

    keys_now = {k for m in machines for k in m["cards"]}
    shown = sorted({k for k in views if k != NONE} | keys_now, key=lambda k: _order(k, cards))
    totals = _new_view()
    for v in views.values():
        for c, amount in v["coins"].items():
            totals["coins"][c] += amount
        for f in ("coins_usd", "booked_usd", "period_usd", "day_usd"):
            totals[f] += v[f]

    def figures(v: dict[str, Any], s: dict[str, Any]) -> dict[str, Any]:
        per_day = s.get("usd_per_day")
        return {
            **s,
            "usd_per_hour": per_day / 24 if per_day is not None else None,
            "received_day_usd": v["day_usd"],
            "received_period_usd": v["period_usd"],
            "balance": {"coins": dict(sorted(v["coins"].items())), "usd_today": v["coins_usd"],
                        "booked_usd": v["booked_usd"]},
        }

    names = dict(db.execute(select(Device.id, Device.name)).all())
    rentals = _rental_rows(db, cards, now, cards_day, config, names)
    return {
        "as_of": now,
        "days": days,
        "uptime_days": UPTIME_DAYS,
        "wallet": wallet_now(db, now),
        "cards": [{"key": k, "name": _name(k, cards, names),
                   "device_id": cards.device.get(k) or _machine_id(k)}
                  for k in shown],
        "views": {"all": figures(totals, all_strip),
                  **{k: figures(views[k] if k in views else _new_view(),
                                strip.get(k, {"device_id": cards.device.get(k) or _machine_id(k),
                                              "rented": False, "usd_per_day": None,
                                              "ends_at": None, "uptime_percent": None}))
                     for k in shown}},
        "unassigned": {"coins": dict(sorted(views[NONE]["coins"].items())) if NONE in views else {},
                       "usd_today": views[NONE]["coins_usd"] if NONE in views else ZERO},
        "machines": machines,
        "rentals": rentals,
    }


def cards_split_usd(amount: Decimal, keys: list[str]) -> dict[str, Decimal]:
    exact = amount.quantize(Q)
    if len(keys) == 1:
        return {keys[0]: exact}
    return allocate(exact, dict.fromkeys(keys, Decimal(1)), quantum=Q)


def _machine_id(key: str) -> int | None:
    return int(key.split(":")[1]) if key.startswith("machine:") else None


def _order(key: str, cards: Cards) -> tuple[int, int]:
    if key in cards.order:
        return (0, cards.order[key])
    return (1, _machine_id(key) or 0)


def _name(key: str, cards: Cards, names: dict[int, str]) -> str:
    if key in cards.name:
        return cards.name[key]
    mid = _machine_id(key)
    return names.get(mid, key) if mid is not None else key


def _days_of(start: datetime, end: datetime, business_day: Callable[[datetime], date],
             config: AccountingConfig) -> dict[date, Decimal]:
    """{business day: seconds of [start, end) in it}; the start day alone when it is empty."""
    out: dict[date, Decimal] = {}
    t = start
    while t < end:
        day = business_day(t)
        stop = min(accounting_day_bounds(day, config.timezone, config.day_start_hour)[1], end)
        if stop <= t:  # never on a sane clock; don't loop
            break
        out[day] = out.get(day, ZERO) + Decimal((stop - t).total_seconds())
        t = stop
    return out or {business_day(start): Decimal(1)}


def _split_over_days(amount: Decimal, device_id: int | None, days: dict[date, Decimal],
                     cards: Cards) -> dict[str, Decimal]:
    """`amount` spread over the rental's days by time, each day's part split between the cards
    the machine had that day: a card installed during the rental has only its days."""
    out: dict[str, Decimal] = defaultdict(lambda: ZERO)
    by_day = allocate(amount.quantize(Q), days, quantum=Q) if len(days) > 1 else {
        next(iter(days)): amount.quantize(Q)}
    for day, part in by_day.items():
        for key, v in cards.split(part, device_id, day).items():
            out[key] += v
    return out


def _rental_rows(db: Session, cards: Cards, now: datetime, business_day: Callable[[datetime], date],
                 config: AccountingConfig, names: dict[int, str],
                 limit: int = 200) -> list[dict[str, Any]]:
    """The rental history: newest first, rentals that never ran (0 minutes) left out."""
    rentals = list(db.scalars(select(Rental).where(Rental.status != RentalStatus.CANCELLED)
                              .order_by(desc(Rental.started_at)).limit(limit)))
    devices = {r.device_id for r in rentals if r.device_id is not None}
    every = list(db.scalars(select(Rental).where(Rental.device_id.in_(devices or [-1]))))
    parts = assign_credits(db, every, _wallet_credits(db, devices), now)
    linked = _linked_actual(db, [r.id for r in rentals])
    rows = []
    for r in rentals:
        minutes = int((_end(r, now) - r.started_at).total_seconds() // 60)
        if minutes <= 0:
            continue
        money = project.rental_money(db, r)
        run_days = _days_of(r.started_at, _end(r, now), business_day, config)
        by_card: dict[str, dict[str, Decimal]] = defaultdict(
            lambda: {"received_usd": ZERO, "due_usd": ZERO})
        received = ZERO
        coins: dict[str, Decimal] = defaultdict(lambda: ZERO)
        if r.id in linked:
            received = linked[r.id]
            for key, part in _split_over_days(received, r.device_id, run_days, cards).items():
                by_card[key]["received_usd"] += part
        else:
            for c, share in parts.get(r.id, []):
                usd = (c.usd_net_amount or ZERO) * share
                received += usd
                coins[c.currency] += c.net_amount * share
                day = business_day(c.period_end)
                for key, part in cards.split(usd, r.device_id, day).items():
                    by_card[key]["received_usd"] += part
        days = Decimal(minutes) / 1440
        due = money["usd_per_day"] * days if money["usd_per_day"] is not None else None
        fee = _fee(r, money, due, received, coins, days, r.id in linked)
        if due is not None:
            for key, part in _split_over_days(due, r.device_id, run_days, cards).items():
                by_card[key]["due_usd"] += part
        card_rows = {}
        for key, v in by_card.items():
            share = (v["due_usd"] / due) if due else None
            card_rows[key] = {
                "received_usd": v["received_usd"],
                "usd_per_day": money["usd_per_day"] * share if share is not None else None,
                "fee_usd": fee * share if fee is not None and share is not None else None,
            }
        rows.append({
            "id": r.id,
            "device_id": r.device_id,
            # The card(s) it ran on that day: a rental of a card since swapped out keeps its name.
            "device_name": (cards.namer.name_on(r.device_id, business_day(r.started_at))
                            if r.device_id is not None else None),
            "started_at": r.started_at,
            "ended_at": r.ended_at,
            "status": r.status.value,
            "minutes": minutes,
            "currency": r.currency,
            "price_per_day": money["price_per_day"],
            "usd_per_day": money["usd_per_day"],
            "received_usd": received if r.device_id is not None or r.id in linked else None,
            "fee_usd": fee,
            "by_card": card_rows,
        })
    return rows


def _fee(r: Rental, money: dict[str, Any], due: Decimal | None, received: Decimal,
         coins: dict[str, Decimal], days: Decimal, linked: bool) -> Decimal | None:
    """What Clore kept: the contract's price for the time it ran less what reached the wallet.
    Worked out in the contract's coin when everything arrived in it (a coin's price moves), then
    priced like the contract. Nothing while it runs (payments trail the clock) or when unknown."""
    if due is None or r.status is RentalStatus.ACTIVE or received <= 0:
        return None
    per_day = money["price_per_day"]
    if not linked and per_day and set(coins) == {r.currency}:
        due_coins = per_day * days
        fee_share = (due_coins - coins[r.currency]) / due_coins
        fee = due * fee_share
    else:
        fee = due - received
    return fee if fee >= 0 else None

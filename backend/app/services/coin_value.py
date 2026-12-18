"""What the business's coins are worth now (the owner, 2026-12-15): income follows its coin's price.

Every coin the business earns (Clore wallet credits, the pool's daily rewards) is booked at its
dollar value the moment it arrived. The owner asked that every figure follow the coin instead:

- a coin still held is worth today's price;
- a coin sold is worth what it brought;
- sales take the oldest coins first (first in, first out), one coin at a time, whoever held them.

So each day's coins have one worth per coin (`Ledger.unit_value`). The difference from the book is
the coin's price change: the screens add it to the day's income (`DailyDevicePnl.rental_value` and
friends, from the coin records the day was built from), and what a partner is owed carries it
(`price_changes`). A partner's month follows the price until it is paid: «تم الدفع» keeps the
prices of that moment on the payment (`PartnerTransaction.month_prices`), so a paid month stays
what it was paid; «تم الدفع» for everything does the same for every coin up to its day.

What was settled or sold before this rule stays as it was (migration 0041): a payment that settled
then keeps its coins at their book, and a sale entered then still counts the old way, what it
brought above its book, on the month it was entered.

Dollars stay dollars. A coin with no price yet keeps its book. Nothing here is stored: the
worth is read from the records, the sales and the latest prices each time, kept for one database
transaction (`ledger`).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import event, select
from sqlalchemy.orm import Session, object_session

from app.models import PartnerTransaction, Project, WalletSale, WalletSalePart
from app.models.accounting import DailyDevicePnl

ZERO = Decimal(0)
CACHE = "coin_value_ledger"
# Daily income lines whose coins follow the price (accounting: inputs["revenue"][..]["counted_as"]).
COUNTED = {"rental_actual": "rental", "mining_actual": "mining"}


@dataclass
class Sale:
    id: int
    day: date
    units: Decimal
    proceeds: Decimal
    old_rule: bool  # entered before 2026-12-15: its coins count at their book (see module doc)


@dataclass
class Coin:
    """One coin's days: what arrived each day and its book, and the sales in order."""

    units: dict[date, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    book: dict[date, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    sales: list[Sale] = field(default_factory=list)


@dataclass
class Delta:
    """A day's price change on one machine: on its rental and its mining, and the coins."""

    rental: Decimal = ZERO
    mining: Decimal = ZERO
    coins: dict[str, Decimal] = field(default_factory=dict)

    @property
    def total(self) -> Decimal:
        return self.rental + self.mining


NONE = Delta()


class Ledger:
    """Every coin record, every sale, and today's prices, read once."""

    def __init__(self, db: Session) -> None:
        from app.services import accounting, wallet_sales, wallet_shares

        self.db = db
        day_of = accounting.day_reader(db)
        self.coins: dict[str, Coin] = defaultdict(Coin)
        # record id -> (coin, day, coins, book)
        self.records: dict[int, tuple[str, date, Decimal, Decimal]] = {}
        for rec, reward in wallet_shares.coin_records(db):
            if rec.currency == "USD":
                continue
            day = wallet_shares.arrival_day(rec, reward, day_of)
            book = rec.usd_net_amount or ZERO
            coin = self.coins[rec.currency]
            coin.units[day] += rec.net_amount
            coin.book[day] += book
            self.records[rec.id] = (rec.currency, day, rec.net_amount, book)
        sales: dict[tuple[int, str], list[Decimal]] = {}
        meta: dict[int, WalletSale] = {}
        for part, sale in db.execute(
                select(WalletSalePart, WalletSale).join(WalletSale)
                .where(WalletSale.voided_at.is_(None), WalletSalePart.currency != "USD")):
            got = sales.setdefault((sale.id, part.currency), [ZERO, ZERO])
            got[0] += part.units
            got[1] += part.proceeds_usd
            meta[sale.id] = sale
        for (sale_id, currency), (units, proceeds) in sorted(sales.items()):
            if units > 0 and currency in self.coins:
                self.coins[currency].sales.append(Sale(
                    sale_id, meta[sale_id].sold_on, units, proceeds, meta[sale_id].old_rule))
        self.last_sale = max(meta, default=0)
        self.prices = wallet_sales.prices(db, set(self.coins))
        self._values: dict[Any, dict[date, Decimal]] = {}
        self._rows: dict[int, Delta] = {}
        self.changes: dict[bool, dict[tuple[Any, ...], Decimal]] = {}

    # ------------------------------------------------------------------ worth of one coin
    def unit_values(self, currency: str, prices: dict[str, Decimal] | None = None,
                    last_sale: int | None = None) -> dict[date, Decimal]:
        """{day: what one coin that arrived that day is worth}: the sold part at what it brought,
        the rest at the price (today's, or `prices`, the ones a paid month kept). Sales up to
        `last_sale` only (by id), oldest coins first; a sale takes no coin from after its day."""
        price = (prices if prices is not None else self.prices).get(currency)
        key = (currency, price, last_sale)
        if key in self._values:
            return self._values[key]
        coin = self.coins.get(currency)
        out: dict[date, Decimal] = {}
        if coin is None:
            return out
        days = sorted(d for d, u in coin.units.items() if u > 0)
        left = {d: coin.units[d] for d in days}
        got = dict.fromkeys(days, ZERO)
        for sale in coin.sales:
            if last_sale is not None and sale.id > last_sale:
                continue
            need = sale.units
            for d in days:
                if need <= 0 or d > sale.day:
                    break
                take = min(left[d], need)
                if take <= 0:
                    continue
                left[d] -= take
                # A sale from before the rule left its coins at their book: what it brought above
                # that is still counted the old way (`price_changes`).
                got[d] += (coin.book[d] / coin.units[d] * take if sale.old_rule
                           else sale.proceeds * take / sale.units)
                need -= take
        for d in days:
            rest = left[d] * (price if price is not None else coin.book[d] / coin.units[d])
            out[d] = (got[d] + rest) / coin.units[d]
        self._values[key] = out
        return out

    def unit_value(self, currency: str, day: date) -> Decimal | None:
        return self.unit_values(currency).get(day)

    # ------------------------------------------------------------------ a machine's day
    def row_delta(self, row: DailyDevicePnl) -> Delta:
        """The price change of one stored day of one machine, from the coin records its income
        was built from (with the part of each the day took)."""
        if row.id in self._rows:
            return self._rows[row.id]
        delta = Delta()
        coins: dict[str, Decimal] = defaultdict(Decimal)
        for entry in (row.inputs or {}).get("revenue") or []:
            line = COUNTED.get(entry.get("counted_as"))
            found = self.entry(entry)
            if line is None or found is None:
                continue
            currency, held, change = found
            coins[currency] += held
            setattr(delta, line, getattr(delta, line) + change)
        delta.coins = dict(coins)
        self._rows[row.id] = delta
        return delta

    def entry(self, entry: dict[str, Any]) -> tuple[str, Decimal, Decimal] | None:
        """One coin record's part in a machine-day (an `inputs["revenue"]` entry): its coin, how
        many of them, and how far their worth now is from what they were booked at (0 for a
        coin with no price). None for an entry that is not a coin record."""
        found = self.records.get(entry.get("id"))
        if found is None:
            return None
        currency, day, units, _book = found
        held = units * Decimal(str(entry.get("fraction", "1")))
        worth = self.unit_value(currency, day)
        if worth is None:
            return currency, held, ZERO
        booked = Decimal(str(entry.get("gross_usd", "0"))) - Decimal(
            str(entry.get("fee_usd", "0")))
        return currency, held, held * worth - booked


def ledger(db: Session) -> Ledger:
    """The ledger of this database transaction: built once, dropped when the transaction ends or
    anything is written."""
    found = db.info.get(CACHE)
    if found is None:
        found = db.info[CACHE] = Ledger(db)
    return found


@event.listens_for(Session, "after_flush")
def _written(session: Session, _context: Any) -> None:
    session.info.pop(CACHE, None)


@event.listens_for(Session, "after_transaction_end")
def _ended(session: Session, _transaction: Any) -> None:
    session.info.pop(CACHE, None)


def row_delta(row: DailyDevicePnl) -> Delta:
    db = object_session(row)
    return ledger(db).row_delta(row) if db is not None else NONE


# The stored columns a screen shows at the coins' worth now, by the property that gives it.
VALUE_NOW = {"rental_revenue_actual": "rental_value", "mining_revenue_actual": "mining_value",
             "net_profit_actual": "net_value", "net_profit_estimate": "net_estimate_value"}


def value_of(row: DailyDevicePnl, column: str) -> Decimal:
    """A machine-day's figure as the screens show it: income and net at the coins' worth now,
    and `coin_change`, how far the price has moved them; any other column as stored."""
    if column == "coin_change":
        return row_delta(row).total
    return getattr(row, VALUE_NOW.get(column, column))


def coin_summary(db: Session, rows: list[DailyDevicePnl], part: Callable[[Any], Decimal]
                 ) -> dict[str, Any]:
    """{coins: {coin: amount}, price_change: $, prices: {coin: today}} over some machine-days,
    each counted at `part(row)` (a project's part of a shared machine)."""
    book = ledger(db)
    coins: dict[str, Decimal] = defaultdict(Decimal)
    change = ZERO
    for row in rows:
        d = book.row_delta(row)
        share = part(row)
        change += d.total * share
        for c, v in d.coins.items():
            coins[c] += v * share
    return {"coins": {c: v for c, v in sorted(coins.items()) if v},
            "price_change": change,
            "prices": {c: book.prices.get(c) for c in sorted(coins) if coins[c]}}


# ---------------------------------------------------------------- what partners are owed

def month_prices(db: Session) -> dict[str, Any]:
    """What a payment that settles keeps (a month's «تم الدفع», or the partners page's «تم الدفع»
    for everything): today's prices and the last sale counted."""
    book = ledger(db)
    return {"prices": {c: str(v) for c, v in sorted(book.prices.items())},
            "sale": book.last_sale}


@dataclass
class Lock:
    """A payment that settled coins: a month's (its coins), or everything owed then (every coin
    up to its day). `kept` is None for one made before 2026-12-15: those coins stay at book."""

    id: int
    kept: dict[str, Any] | None
    month: str | None
    upto: date | None


def _locks(db: Session) -> dict[tuple[int, str], list[Lock]]:
    """{(partner, side): the payments that settled coins, first first}."""
    from app.services import accounting, dues

    sides = dict(db.execute(select(Project.id, Project.kind)).all())
    out: dict[tuple[int, str], list[Lock]] = defaultdict(list)
    seen: set[tuple[int, str, str]] = set()
    for row in db.scalars(select(PartnerTransaction).where(
            PartnerTransaction.voided_at.is_(None),
            PartnerTransaction.month_prices.is_not(None)).order_by(PartnerTransaction.id)):
        side = sides.get(row.project_id)
        if side is None or not row.month_prices:
            continue
        press = (row.partner_id, side, row.reference or f"#{row.id}")
        if press in seen:  # one press, spread over projects
            continue
        seen.add(press)
        kept = None if row.month_prices.get("before") else row.month_prices
        if row.due_month is not None:
            lock = Lock(row.id, kept, dues.month_key(row.due_month), None)
        else:
            lock = Lock(row.id, kept, None, accounting.business_day(db, row.created_at))
        out[(row.partner_id, side)].append(lock)
    return out


def price_changes(db: Session, *, by_month: bool = False
                  ) -> dict[tuple[Any, ...], Decimal]:
    """{(partner, project): how far their coins have moved from their book}, or with `by_month`
    {(partner, project, due month): …}. A coin counts at today's worth until a payment settles it,
    then at the prices that payment kept; a payment from before 2026-12-15 left its coins at
    book. Sales entered before 2026-12-15 still count the old way: what they brought above their
    book, on the month they were entered."""
    from app.services import accounting, dues, wallet_shares

    book = ledger(db)
    if by_month in book.changes:
        return book.changes[by_month]
    # Both answers from one pass over the arrivals, added up in the same order as before.
    running = dues.running_month(accounting.business_today(db))
    locks = _locks(db)
    sides = dict(db.execute(select(Project.id, Project.kind)).all())
    units, booked = wallet_shares.arrivals(db, mined=True, by_day=True)
    total: dict[tuple[Any, ...], Decimal] = defaultdict(Decimal)
    monthly: dict[tuple[Any, ...], Decimal] = defaultdict(Decimal)

    def settled_by(partner_id: int, side: str | None, month: str, day: date) -> Lock | None:
        for lock in locks.get((partner_id, side), []) if side else []:
            if lock.month == month or (lock.upto is not None and day <= lock.upto):
                return lock
        return None

    for (partner_id, project_id, currency, day), amount in units.items():
        if partner_id is None or currency == "USD":
            continue
        month = dues._bucket(day, running)  # noqa: SLF001
        lock = settled_by(partner_id, sides.get(project_id), month, day)
        if lock is None:
            value = book.unit_values(currency).get(day)
        elif lock.kept is None:
            continue  # settled before the rule: at its book
        else:
            prices = {c: Decimal(v) for c, v in (lock.kept.get("prices") or {}).items()}
            value = book.unit_values(currency, prices, int(lock.kept.get("sale") or 0)).get(day)
        if value is None:
            continue
        change = amount * value - booked[(partner_id, project_id, currency, day)]
        monthly[(partner_id, project_id, month)] += change
        total[(partner_id, project_id)] += change
    # Sales entered before the rule: what they brought above their book, as they always did.
    for part, sale in db.execute(
            select(WalletSalePart, WalletSale).join(WalletSale)
            .where(WalletSale.voided_at.is_(None), WalletSale.old_rule.is_(True),
                   WalletSalePart.partner_id.is_not(None))):
        month = dues._bucket(sale.sold_on, running)  # noqa: SLF001
        monthly[(part.partner_id, part.project_id, month)] += part.proceeds_usd - part.book_usd
        total[(part.partner_id, part.project_id)] += part.proceeds_usd - part.book_usd
    book.changes[True], book.changes[False] = dict(monthly), dict(total)
    return book.changes[by_month]


def for_project(changes: dict[tuple[Any, ...], Decimal], project_id: int) -> dict[int, Decimal]:
    return {k[0]: v for k, v in changes.items() if k[1] == project_id}

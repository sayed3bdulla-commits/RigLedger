"""What the Clore wallet's coins brought when sold. Unsold coins are shown, never owed.

Profit books each amount at its dollar value when it arrived ("book"). What a partner is owed only
moves when coins are sold:

    difference = what their sold coins brought - the book of those coins

Coins still in the wallet follow their price on screen only ("holdings": book, worth now, and the
difference), and that difference is not part of what anyone is owed.

Each partner owns a number of coins, so the same coin is worth the same to everyone whenever it
arrived, and dollars stay dollars. A withdrawal alone changes nothing: coins that left the wallet
are still theirs. When the owner enters what a withdrawal brought, it covers every coin that has
left since the last entry, each partner giving up the same part of the coins they still have.
Dollars come out of the total at face value, the rest goes to the coins by market value (by market
value for all if the total doesn't cover more than the dollars). The result is stored, so no later
price or change of ownership moves it. Undoing the last entry is possible.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import desc, select, text
from sqlalchemy.orm import Session

from app.core.money import ZERO, allocate, cents
from app.core.timeutil import accounting_day_bounds, utcnow
from app.models import (
    Partner,
    PlatformSnapshot,
    Project,
    WalletSale,
    WalletSalePart,
)
from app.services import accounting, audit, local_currency
from app.services import settings as cfg_service
from app.services.accounting import STORE_QUANTUM
from app.services.audit import AuditContext

COIN_PLACES = Decimal("0.00000001")
DUST_USD = Decimal("0.005")
CENT = Decimal("0.01")
UNIT = Decimal("0.000000000000000001")
# (partner or None for a part nobody owns, project or None, currency)
Key = tuple[int | None, int | None, str]


class SaleError(ValueError):
    pass


@dataclass
class Position:
    units: dict[Key, Decimal]  # not sold yet
    book: dict[Key, Decimal]  # what those were booked at
    received_book: dict[Key, Decimal]  # everything that ever arrived
    proceeds: dict[Key, Decimal]  # what sold coins brought
    sold: dict[str, Decimal]  # units sold, by currency
    received: dict[str, Decimal]


def wallet_reading(db: Session) -> tuple[dict[str, Decimal], PlatformSnapshot | None]:
    from app.services import sync  # sync imports this package's users

    snap = db.scalars(
        select(PlatformSnapshot)
        .where(PlatformSnapshot.endpoint == "wallets")
        .order_by(desc(PlatformSnapshot.captured_at))
        .limit(1)
    ).first()
    return (sync._wallet_balances(snap.payload) if snap else {}), snap  # noqa: SLF001


def position(db: Session) -> Position:
    from app.services import wallet_shares

    # The pool's coins too: they are shown with their price like the wallet's, and are never part
    # of a sale (only what left the Clore wallet is, see `pending`).
    units, book = wallet_shares.arrivals(db, mined=True)
    received: dict[str, Decimal] = defaultdict(Decimal)
    for (_p, _j, currency), amount in units.items():
        received[currency] += amount
    left, left_book = defaultdict(Decimal, units), defaultdict(Decimal, book)
    proceeds: dict[Key, Decimal] = defaultdict(Decimal)
    sold: dict[str, Decimal] = defaultdict(Decimal)
    for part in db.scalars(select(WalletSalePart).join(WalletSale).where(
            WalletSale.voided_at.is_(None))):
        key = (part.partner_id, part.project_id, part.currency)
        left[key] -= part.units
        left_book[key] -= part.book_usd
        proceeds[key] += part.proceeds_usd
        sold[part.currency] += part.units
    return Position(left, left_book, book, proceeds, sold, received)


def prices(db: Session, currencies: set[str]) -> dict[str, Decimal]:
    """The latest dollar price of each; one with no price is left out."""
    now, out = utcnow(), {}
    for currency in currencies:
        worth = cfg_service.to_usd(db, Decimal(1), currency, now)
        if worth is not None:
            out[currency] = worth[0]
    return out


def differences(db: Session, pos: Position | None = None
                ) -> dict[tuple[int, int | None], Decimal]:
    """{(partner, project): what their sold coins brought minus what those were booked at}.
    Coins not sold yet count for nothing here; see holdings()."""
    pos = pos or position(db)
    out: dict[tuple[int, int | None], Decimal] = defaultdict(Decimal)
    for key, got in pos.proceeds.items():
        partner_id, project_id, _currency = key
        if partner_id is None:
            continue
        sold_book = pos.received_book.get(key, ZERO) - pos.book.get(key, ZERO)
        out[(partner_id, project_id)] += got - sold_book
    return out


def for_project(diffs: dict[tuple[int, int | None], Decimal], project_id: int
                ) -> dict[int, Decimal]:
    return {p: v for (p, j), v in diffs.items() if j == project_id}


def pending(db: Session, pos: Position, balances: dict[str, Decimal] | None = None
            ) -> dict[str, Decimal]:
    """Coins that left the wallet and whose sale hasn't been entered. A coin the reading doesn't
    list at all is left out: Clore lists an emptied one as 0, so a missing or renamed one says
    nothing about it having left."""
    if balances is None:
        balances, snap = wallet_reading(db)
        if snap is None:
            return {}
    out, rate = {}, prices(db, set(pos.received))
    for currency, got in pos.received.items():
        if currency not in balances:
            continue
        gone = (got - balances[currency] - pos.sold.get(currency, ZERO)).quantize(
            COIN_PLACES)
        # Rounding dust in the last digits isn't a withdrawal.
        if gone > 0 and gone * rate.get(currency, Decimal(1)) >= DUST_USD:
            out[currency] = gone
    return out


def _day_end(db: Session, on: date | None) -> datetime:
    """The end of business day `on` (now for today, a later day or none): a sale entered for a
    past day is valued at that day's rate and price."""
    now = utcnow()
    if on is None:
        return now
    config = cfg_service.accounting_config(db, now)
    return min(accounting_day_bounds(on, config.timezone, config.day_start_hour)[1], now)


def _usd(db: Session, amount: Decimal, currency: str, on: date | None = None) -> Decimal:
    """`amount` in USD at the rate stored at the end of day `on` (now when not given)."""
    if currency not in ("USD", local_currency.LOCAL):
        raise SaleError("the currency is USD or the local currency")
    code = local_currency.current(db).code if currency == local_currency.LOCAL else currency
    if currency == local_currency.LOCAL:
        places = local_currency.current(db).decimals
        if amount != amount.quantize(Decimal(1).scaleb(-places)):
            raise SaleError(f"{code} has {places} decimal places")
    worth = cfg_service.to_usd(db, amount, currency, _day_end(db, on))
    if worth is None:
        raise SaleError(f"no exchange rate for {code}")
    return worth[0].quantize(STORE_QUANTUM)


def _split(db: Session, pos: Position, gone: dict[str, Decimal], total: Decimal
           ) -> tuple[dict[Key, tuple[Decimal, Decimal, Decimal]], Decimal]:
    """{key: (units, book, proceeds)} for a sale of `gone` that brought `total`, and what the
    market would have given."""
    rate = prices(db, set(gone))
    for currency in gone:
        if currency not in rate:
            raise SaleError(f"no price for {currency} yet")
    market = {c: v * rate[c] for c, v in gone.items()}
    cash = market.get("USD", ZERO)
    coins = {c: v for c, v in market.items() if c != "USD"}
    if cash and coins and sum(coins.values(), ZERO) > 0 and total > cash:
        each = {"USD": cash.quantize(STORE_QUANTUM)}
        each |= allocate(total - each["USD"], coins, quantum=STORE_QUANTUM)
    elif sum(market.values(), ZERO) > 0:
        each = allocate(total, market, quantum=STORE_QUANTUM)
    else:
        raise SaleError("what left the wallet is worth nothing at today's price")
    out: dict[Key, tuple[Decimal, Decimal, Decimal]] = {}
    for currency, amount in gone.items():
        have = {k: v for k, v in pos.units.items() if k[2] == currency and v > 0}
        if not have:
            raise SaleError(f"nobody has {currency} left to sell")
        units = allocate(amount.quantize(UNIT), have, quantum=UNIT)
        paid = allocate(each[currency], units, quantum=STORE_QUANTUM)
        for key, taken in units.items():
            part = min(taken / have[key], Decimal(1))
            out[key] = (taken, (pos.book[key] * part).quantize(STORE_QUANTUM), paid[key])
    return out, sum(market.values(), ZERO).quantize(STORE_QUANTUM)


def _by_partner(db: Session, parts: dict[Key, tuple[Decimal, Decimal, Decimal]]
                ) -> list[dict[str, Any]]:
    names = dict(db.execute(select(Partner.id, Partner.name)).all())
    rows: dict[int | None, dict[str, Any]] = {}
    for (partner_id, _project, currency), (units, book, paid) in parts.items():
        row = rows.setdefault(partner_id, {
            "id": partner_id, "name": names.get(partner_id), "coins": defaultdict(Decimal),
            "book_usd": ZERO, "proceeds_usd": ZERO})
        row["coins"][currency] += units
        row["book_usd"] += book
        row["proceeds_usd"] += paid
    out = sorted(rows.values(), key=lambda r: (r["id"] is None, r["id"] or 0))
    for row in out:
        row["coins"] = {c: v.quantize(COIN_PLACES) for c, v in sorted(row["coins"].items())}
    _to_cents(out, ("book_usd", "proceeds_usd"))
    return out


def _to_cents(rows: list[dict[str, Any]], keys: tuple[str, ...]) -> None:
    """For reading: each column's cents add up to its total. What's stored keeps every digit."""
    from app.services.project import _cents_column  # project imports this module

    for key in keys:
        for row, value in zip(rows, _cents_column([r[key] for r in rows]), strict=True):
            row[key] = value


def preview(db: Session, amount: Decimal, currency: str) -> dict[str, Any]:
    """What an entry would give each partner. Stores nothing."""
    pos = position(db)
    gone = pending(db, pos)
    if not gone:
        raise SaleError("nothing has left the Clore wallet since the last entry")
    total = _usd(db, amount, currency)
    if total <= 0:
        raise SaleError("enter how much it brought")
    parts, market = _split(db, pos, gone, total)
    return {"pending": gone, "usd_amount": total, "market_usd": market,
            "partners": _by_partner(db, parts)}


def record(db: Session, ctx: AuditContext, amount: Decimal, currency: str,
           expected: dict[str, Decimal]) -> WalletSale:
    """`expected` is what the owner was shown as having left the wallet: if a new reading changed
    it meanwhile, they look again rather than selling more than they meant."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('wallet_sale'))"))
    pos = position(db)
    gone = pending(db, pos)
    if not gone:
        raise SaleError("nothing has left the Clore wallet since the last entry")
    if gone != {c: v.quantize(COIN_PLACES) for c, v in expected.items()}:
        raise SaleError("the wallet was read again meanwhile; check the amounts and try again")
    total = _usd(db, amount, currency)
    if total <= 0:
        raise SaleError("enter how much it brought")
    parts, market = _split(db, pos, gone, total)
    sale = WalletSale(sold_on=accounting.business_today(db), amount=amount, currency=currency,
                      usd_amount=total, market_usd=market, created_by=ctx.user_id)
    db.add(sale)
    db.flush()
    for (partner_id, project_id, coin), (units, book, paid) in parts.items():
        db.add(WalletSalePart(sale_id=sale.id, partner_id=partner_id, project_id=project_id,
                              currency=coin, units=units, book_usd=book, proceeds_usd=paid))
    db.flush()
    audit.record(db, ctx, "create", "wallet_sale", sale.id, None, {
        "amount": str(amount), "currency": currency, "usd": str(total),
        "coins": {c: str(v) for c, v in gone.items()}})
    return sale


def undo(db: Session, ctx: AuditContext, sale: WalletSale, reason: str) -> None:
    """Only the last entry: the ones after it were divided from what it left."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('wallet_sale'))"))
    last = db.scalar(select(WalletSale.id).where(WalletSale.voided_at.is_(None))
                     .order_by(WalletSale.id.desc()).limit(1))
    if sale.voided_at is not None or sale.id != last:
        raise SaleError("only the last entry can be undone")
    sale.voided_at, sale.void_reason = utcnow(), reason.strip() or "undone"
    audit.record(db, ctx, "void", "wallet_sale", sale.id, None, {"reason": sale.void_reason})
    db.flush()


def side_projects(db: Session, kind: str) -> set[int]:
    """The projects of one side of the panel (graphics cards or ASIC)."""
    return set(db.scalars(select(Project.id).where(Project.kind == kind)))


def holdings(db: Session, pos: Position | None = None, kind: str | None = None
             ) -> dict[str, Any]:
    """The coins not sold yet, for display: what they were booked at, what they are worth at
    today's price (at book if a coin has no price), and the difference. Dollars are left out.
    `realised_usd` is what each partner's sold coins brought above their book. With `kind`, only
    that side's projects (the owner, 2026-12-13: the ASIC's BCH has no place among the cards)."""
    pos = pos if pos is not None else position(db)
    side = side_projects(db, kind) if kind else None
    unsold = {k: v for k, v in pos.units.items() if k[2] != "USD" and v > 0
              and (side is None or k[1] in side)}
    rate = prices(db, {k[2] for k in unsold})
    names = dict(db.execute(select(Partner.id, Partner.name)).all())
    realised: dict[int, Decimal] = defaultdict(Decimal)
    for (partner_id, project_id), value in differences(db, pos).items():
        if side is None or project_id in side:
            realised[partner_id] += value
    rows: dict[int, dict[str, Any]] = {pid: {
        "id": pid, "name": names.get(pid, str(pid)), "coins": defaultdict(Decimal),
        "book_usd": ZERO, "now_usd": ZERO, "difference_usd": ZERO, "realised_usd": value}
        for pid, value in realised.items()}
    units: dict[str, Decimal] = defaultdict(Decimal)
    book: dict[str, Decimal] = defaultdict(Decimal)
    for key, amount in unsold.items():
        partner_id, _project, currency = key
        units[currency] += amount
        book[currency] += pos.book[key]
        if partner_id is None:
            continue
        row = rows.setdefault(partner_id, {
            "id": partner_id, "name": names.get(partner_id, str(partner_id)),
            "coins": defaultdict(Decimal), "book_usd": ZERO, "now_usd": ZERO,
            "difference_usd": ZERO, "realised_usd": ZERO})
        row["coins"][currency] += amount
        row["book_usd"] += pos.book[key]
        row["now_usd"] += amount * rate[currency] if currency in rate else pos.book[key]
    partners = [rows[pid] for pid in sorted(rows)]
    for row in partners:
        row["coins"] = {c: v.quantize(COIN_PLACES) for c, v in sorted(row["coins"].items())}
    _to_cents(partners, ("book_usd", "now_usd", "realised_usd"))
    for row in partners:
        row["difference_usd"] = row["now_usd"] - row["book_usd"]
    totals = {k: sum((r[k] for r in partners), ZERO)
              for k in ("book_usd", "now_usd", "difference_usd", "realised_usd")}
    balances, _snap = wallet_reading(db)
    return {
        "partners": partners,
        "prices": {c: {"avg_arrival": book[c] / units[c], "now": rate.get(c)}
                   for c in sorted(units)},
        "totals": totals,
        # Coins held outside the Clore wallet (Pearl paid to the owner's own wallet, the ASIC's
        # BCH): the panel can't see them leave, so their sale is entered by hand.
        "outside": sorted({k[2] for k in unsold} - set(balances)),
        "sales": side_sales(db, side),
    }


def side_sales(db: Session, side: set[int] | None, limit: int = 12) -> list[dict[str, Any]]:
    """The latest sales still standing that touched this side's projects: the coins, what they
    were booked at, what they brought, and whether the panel entered it at the market price."""
    sales = db.scalars(select(WalletSale).where(WalletSale.voided_at.is_(None))
                       .order_by(WalletSale.id.desc()).limit(limit * 4)).all()
    parts: dict[int, list[WalletSalePart]] = defaultdict(list)
    for p in db.scalars(select(WalletSalePart).where(
            WalletSalePart.sale_id.in_([s.id for s in sales] or [-1]))):
        if side is None or p.project_id in side:
            parts[p.sale_id].append(p)
    out = []
    for sale in sales:
        mine = parts.get(sale.id)
        if not mine or len(out) >= limit:
            continue
        coins: dict[str, Decimal] = defaultdict(Decimal)
        for p in mine:
            if p.currency != "USD":
                coins[p.currency] += p.units
        book = cents(sum((p.book_usd for p in mine), ZERO))
        got = cents(sum((p.proceeds_usd for p in mine), ZERO))
        out.append({"id": sale.id, "sold_on": sale.sold_on, "left_at": sale.left_at,
                    "auto": sale.auto, "amount": sale.amount, "currency": sale.currency,
                    "coins": {c: v.quantize(COIN_PLACES) for c, v in sorted(coins.items())},
                    "book_usd": book, "proceeds_usd": got, "difference_usd": got - book})
    return [s for s in out if s["coins"]]


def overview(db: Session, balances: dict[str, Decimal],
             pos: Position | None = None) -> dict[str, Any]:
    """For the wallet page: each partner's unsold coins, what they are worth now and the
    difference (display only), what sales brought, and the entries."""
    pos = pos if pos is not None else position(db)
    rate = prices(db, {k[2] for k in pos.units})
    partners = holdings(db, pos)["partners"]
    sales = db.scalars(select(WalletSale).order_by(WalletSale.id.desc()).limit(50)).all()
    open_ids = [s.id for s in sales if s.voided_at is None]
    parts: dict[int, dict[Key, tuple[Decimal, Decimal, Decimal]]] = defaultdict(dict)
    for p in db.scalars(select(WalletSalePart).where(
            WalletSalePart.sale_id.in_([s.id for s in sales] or [-1]))):
        parts[p.sale_id][(p.partner_id, p.project_id, p.currency)] = (
            p.units, p.book_usd, p.proceeds_usd)
    return {
        "partners": partners,
        "pending": pending(db, pos, balances) if balances else {},
        "no_price": sorted({k[2] for k, v in pos.units.items() if v > 0} - set(rate)),
        "sales": [
            {"id": s.id, "sold_on": s.sold_on, "created_at": s.created_at, "amount": s.amount,
             "currency": s.currency, "usd_amount": s.usd_amount, "market_usd": s.market_usd,
             "undone": s.voided_at is not None, "auto": s.auto, "left_at": s.left_at,
             "coin": s.coin, "units": s.units,
             # An entry the panel made comes back at the next reading: correct its amount instead.
             "can_undo": bool(open_ids) and s.id == open_ids[0] and not s.auto,
             "partners": _by_partner(db, parts[s.id])}
            for s in sales
        ],
    }



# ------------------------------------------------------------ coins counted as they leave


def _withdrawals(db: Session, since: datetime | None) -> list[tuple[datetime, str, Decimal]]:
    """[(moment, coin, how many left)]: each fall of a coin's balance between two readings of the
    Clore wallet after `since`. Rental credits between the two readings hide part of a withdrawal;
    `auto_record` scales the falls to what is really gone."""
    from app.services import sync  # sync imports this package's users

    q = select(PlatformSnapshot).where(PlatformSnapshot.endpoint == "wallets")
    before = None
    if since is not None:
        before = db.scalars(q.where(PlatformSnapshot.captured_at <= since)
                            .order_by(desc(PlatformSnapshot.captured_at)).limit(1)).first()
        q = q.where(PlatformSnapshot.captured_at > since)
    out: list[tuple[datetime, str, Decimal]] = []
    prev = sync._wallet_balances(before.payload) if before else None  # noqa: SLF001
    for snap in db.scalars(q.order_by(PlatformSnapshot.captured_at)):
        now = sync._wallet_balances(snap.payload)  # noqa: SLF001
        if prev is not None:
            for coin, had in prev.items():
                if coin in now and now[coin] < had:
                    out.append((snap.captured_at, coin, had - now[coin]))
        prev = now
    return out


def _parts(pos: Position, have: dict[Key, Decimal], units: Decimal, total: Decimal
           ) -> dict[Key, tuple[Decimal, Decimal, Decimal]]:
    """{key: (units, book, proceeds)}: each holder gives up the same part of what they hold."""
    taken_by = allocate(units.quantize(UNIT), have, quantum=UNIT)
    paid = allocate(total, taken_by, quantum=STORE_QUANTUM)
    out = {}
    for key, taken in taken_by.items():
        part = min(taken / have[key], Decimal(1))
        out[key] = (taken, (pos.book[key] * part).quantize(STORE_QUANTUM), paid[key])
    return out


def _store(db: Session, ctx: AuditContext, pos: Position, sale: WalletSale,
           parts: dict[Key, tuple[Decimal, Decimal, Decimal]]) -> WalletSale:
    db.add(sale)
    db.flush()
    for (partner_id, project_id, coin), (units, book, paid) in parts.items():
        db.add(WalletSalePart(sale_id=sale.id, partner_id=partner_id, project_id=project_id,
                              currency=coin, units=units, book_usd=book, proceeds_usd=paid))
        # The position moves with it, so the next entry of the same pass divides what is left.
        key = (partner_id, project_id, coin)
        pos.units[key] -= units
        pos.book[key] -= book
        pos.proceeds[key] += paid
        pos.sold[coin] += units
    db.flush()
    audit.record(db, ctx, "create", "wallet_sale", sale.id, None, {
        "amount": str(sale.amount), "currency": sale.currency, "usd": str(sale.usd_amount),
        "auto": sale.auto, "coin": sale.coin, "units": str(sale.units) if sale.units else None})
    return sale


def auto_record(db: Session, ctx: AuditContext) -> list[WalletSale]:
    """Coins that left the Clore wallet are sold coins (the owner, 2026-12-13): each withdrawal is
    entered when it is seen, at the coin's market price at the moment it left, each partner giving
    up the same part of what they hold. The owner can put in what it really brought
    (`set_amount`). Run at every sync; does nothing when nothing left."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('wallet_sale'))"))
    balances, snap = wallet_reading(db)
    if snap is None:
        return []
    pos = position(db)
    gone = pending(db, pos, balances)
    if not gone:
        return []
    last = db.scalars(select(WalletSale).where(WalletSale.voided_at.is_(None))
                      .order_by(WalletSale.id.desc()).limit(1)).first()
    since = (last.left_at or last.created_at) if last else None
    events = _withdrawals(db, since)
    made = []
    for coin, amount in sorted(gone.items()):
        falls = [(at, a) for at, c, a in events if c == coin] or [(snap.captured_at, amount)]
        seen = sum((a for _at, a in falls), ZERO)
        left = amount
        for i, (at, fall) in enumerate(falls):
            units = left if i == len(falls) - 1 else (amount * fall / seen).quantize(COIN_PLACES)
            left -= units
            have = {k: v for k, v in pos.units.items() if k[2] == coin and v > 0}
            worth = (cfg_service.to_usd(db, units, coin, at)
                     or cfg_service.to_usd(db, units, coin, utcnow()))
            if units <= 0 or not have or worth is None:
                continue
            total = worth[0].quantize(STORE_QUANTUM)
            if total <= 0:
                continue
            sale = WalletSale(sold_on=accounting.business_day(db, at), amount=total,
                              currency="USD", usd_amount=total, market_usd=total, auto=True,
                              left_at=at, coin=coin, units=units, created_by=None)
            made.append(_store(db, ctx, pos, sale, _parts(pos, have, units, total)))
    return made


def set_amount(db: Session, ctx: AuditContext, sale: WalletSale, amount: Decimal,
               currency: str) -> WalletSale:
    """What a sale really brought, entered later (any entry, the panel's or the owner's): each
    partner's part of it keeps its share of the sale; only the dollars change."""
    if sale.voided_at is not None:
        raise SaleError("that entry was undone")
    total = _usd(db, amount, currency)
    if total <= 0:
        raise SaleError("enter how much it brought")
    parts = list(db.scalars(select(WalletSalePart).where(WalletSalePart.sale_id == sale.id)))
    weights = {p.id: p.proceeds_usd for p in parts if p.proceeds_usd > 0} or {
        p.id: p.book_usd or Decimal(1) for p in parts}
    paid = allocate(total, weights, quantum=STORE_QUANTUM)
    before = {"amount": str(sale.amount), "currency": sale.currency, "auto": sale.auto}
    for p in parts:
        p.proceeds_usd = paid.get(p.id, ZERO)
    sale.amount, sale.currency, sale.usd_amount, sale.auto = amount, currency, total, False
    db.flush()
    audit.record(db, ctx, "update", "wallet_sale", sale.id, before,
                 {"amount": str(amount), "currency": currency, "usd": str(total)})
    return sale


def record_units(db: Session, ctx: AuditContext, kind: str, coin: str, units: Decimal,
                 amount: Decimal, currency: str, sold_on: date | None = None) -> WalletSale:
    """A sale of coins held outside the Clore wallet (Pearl paid out by the pool, the ASIC's BCH):
    how many were sold and what they brought. Each partner of that side gives up the same part of
    what they hold of the coin."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('wallet_sale'))"))
    coin = coin.strip().upper()
    balances, _snap = wallet_reading(db)
    if coin in balances:
        raise SaleError(f"{coin} is in the Clore wallet: it is counted when it leaves it")
    pos = position(db)
    side = side_projects(db, kind)
    have = {k: v for k, v in pos.units.items() if k[2] == coin and v > 0 and k[1] in side}
    held = sum(have.values(), ZERO)
    if not have:
        raise SaleError(f"nobody has {coin} left to sell")
    if units <= 0 or units > held + COIN_PLACES:
        raise SaleError(f"only {held.quantize(COIN_PLACES)} {coin} are held")
    total = _usd(db, amount, currency, sold_on)
    if total <= 0:
        raise SaleError("enter how much it brought")
    at = _day_end(db, sold_on)
    worth = cfg_service.to_usd(db, Decimal(1), coin, at) if sold_on else None
    market = worth[0] if worth else prices(db, {coin}).get(coin)  # that day's price, else today's
    sale = WalletSale(sold_on=sold_on or accounting.business_today(db), amount=amount,
                      currency=currency, usd_amount=total,
                      market_usd=(min(units, held) * market).quantize(STORE_QUANTUM)
                      if market else total,
                      auto=False, coin=coin, units=min(units, held), created_by=ctx.user_id)
    return _store(db, ctx, pos, sale, _parts(pos, have, min(units, held), total))

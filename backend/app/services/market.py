"""The GPU rental market, card by card: what each marketplace asks, how much of it is rented, and
what a card would earn here after the platform's cut and this panel's electricity price.

Read once an hour from public listings (integrations/market.py) and kept, so the averages and the
history are the panel's own readings. Nothing is filled in: a card a platform doesn't list simply
has no figure there, and a platform that doesn't publish its cut says so.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.integrations import market as api
from app.integrations.base import IntegrationError
from app.models import Device, MarketCardPrice, MarketSample, Rental
from app.models.common import RentalStatus
from app.services import accounting, project
from app.services import settings as cfg_service
from app.services.gpu_catalog import BY_KEY, CARDS, Card, by_platform_name, nosana_card
from app.services.gpu_prices import AS_OF, USED

EVERY = timedelta(minutes=55)
# RunPod isn't read: its cards are all taken, so its lowest price says nothing about the market
# (the owner, 2026-11-05).
PLATFORMS = ("clore", "vast", "akash", "simplepod", "nosana", "verda")
# Where this rig could be listed. Verda is a provider: only a renter's price.
HOST_PLATFORMS = ("clore", "vast", "akash", "simplepod", "nosana")
DEMAND_WINDOW = timedelta(days=7)
HISTORY_DAYS = 30
CLORE_FEE_PERCENT = Decimal(10)  # Clore's documented base on-demand fee, when nothing is measured
DAYS_IN_MONTH = 30
# The share of the time a card is counted as rented in every money figure: the owner's choice
# (2026-11-05), the same for every card. The shares measured on the platforms are still shown.
RUN_PERCENT = Decimal(90)
CLORE_MIN_CARDS = 10
# A complete server: the card at its full power and nothing around it holding it back. Many Clore
# listings are cheap because the card is limited (125 of 180 4090 servers on 2026-11-05), the PCIe
# link is a riser's, or the RAM, disk or network is short, and their price isn't a card's price.
FULL_POWER_SHARE = Decimal("0.9")  # of the card's rated power
FULL_THREADS_PER_CARD = 4
FULL_RAM_MIN_GB = 16  # per card, and at least 90% of the card's own memory
FULL_PCIE_GBS = 8  # PCIe 3.0 x8 or 4.0 x4
FULL_DISK_GB = 100
FULL_NET_MBPS = 100
FULL_RELIABILITY = Decimal("0.9")
# The price: a little under the cheapest complete server free to rent now, as a new listing would
# be priced to be taken first (the owner's rule, 2026-11-05).
UNDERCUT_PERCENT = Decimal(
    5
)  # fewer cards of a kind on Clore and the other platforms' figures are used
Q6 = Decimal("0.000001")
ONE = Decimal("0.1")

# A fair price per platform (the owner's rule, 2026-11-29): each platform's listings on their own.
# Listings far from the platform's own middle are dropped (a host asking $50 a day for a 3080 Ti
# that nobody rents, or $0.01 for a 4090), then the reasonable low and high are taken (the 10th
# and 90th percentiles once there are ten, else the lowest and highest kept) and the price is
# halfway between them. A platform whose reasonable range is still wider than WIDE_RATIO is
# flagged: its figure may be wrong. Platforms are then compared the same way: one whose fair
# price is more than WIDE_RATIO away from the middle of the others is left out of the figures.
BAND = Decimal(3)  # kept: within a third and three times the platform's middle price
FENCE = 1.5  # and inside the quartiles' fences (on a log scale)
WIDE_RATIO = Decimal("2.5")

# What a host keeps on each platform, as far as each platform says.
#  "clore": the owner's measured cut, else Clore's published base fee.
#  "host_price": the platform sends the host's own price (Vast's dph_base: since June 2024 it says
#   hosts earn the price they set and its cut is added for the renter), or its pay to hosts
#   (Nosana's usd_reward_per_hour).
#  "unknown": nothing published that can be checked; the owner's cut is used and marked so.
TERMS = {
    "clore": "clore",
    "vast": "host_price",
    "nosana": "host_price",
    "akash": "unknown",
    "simplepod": "unknown",
    "verda": "provider",
}


def _quantile(values: list[Decimal], q: Decimal) -> Decimal:
    """Linear between the two nearest, as in a spreadsheet's PERCENTILE.INC."""
    position = (len(values) - 1) * q
    low = int(position)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (position - low)


def _median(values: list[Decimal]) -> Decimal | None:
    return _quantile(sorted(values), Decimal("0.5")).quantize(Q6) if values else None


def fair_band(prices: list[Decimal]) -> dict[str, Any] | None:
    """The fair price of one platform's listings (see BAND): low, high, price halfway, how many
    listings were kept and dropped, and whether the kept range is still too wide."""
    values = sorted(p for p in prices if p is not None and p > 0)
    if not values:
        return None
    middle = _quantile(values, Decimal("0.5"))
    kept = [p for p in values if middle / BAND <= p <= middle * BAND]
    if len(kept) >= 4:
        logs = [math.log(float(p)) for p in kept]  # sorted, as `kept` is
        scale = [Decimal(x) for x in logs]
        q1, q3 = (float(_quantile(scale, Decimal(q))) for q in ("0.25", "0.75"))
        spread = max((q3 - q1) * FENCE, math.log(2))  # never tighter than twice the quartiles
        kept = [p for p, x in zip(kept, logs, strict=True) if q1 - spread <= x <= q3 + spread]
    many = len(kept) >= 10
    low = _quantile(kept, Decimal("0.1")) if many else kept[0]
    high = _quantile(kept, Decimal("0.9")) if many else kept[-1]
    return {"low": low.quantize(Q6), "high": high.quantize(Q6),
            "price": ((low + high) / 2).quantize(Q6), "kept": len(kept),
            "dropped": len(values) - len(kept), "wide": high > low * WIDE_RATIO}


def _fair_json(band: dict[str, Any] | None) -> dict[str, Any] | None:
    return {k: str(v) if isinstance(v, Decimal) else v for k, v in band.items()} if band else None


def fair_of(s: MarketSample | None) -> dict[str, Any] | None:
    """A reading's fair price: as worked out from its listings when it was read, else (an older
    reading, or a platform that sends only its low, middle and high) from the figures kept: the
    middle half when known, else the middle with the low and high held within BAND of it."""
    if s is None:
        return None
    stored = (s.extra or {}).get("fair")
    if stored:
        return {**stored, **{k: Decimal(stored[k]) for k in ("low", "high", "price")}}
    if s.price_p25 is not None and s.price_p75 is not None:
        low, high = s.price_p25, s.price_p75
    elif s.price_median is not None:
        middle = s.price_median
        low = max(s.price_min or middle, middle / BAND)
        high = min(s.price_max or middle, middle * BAND)
    else:
        return None
    return {"low": low.quantize(Q6), "high": high.quantize(Q6),
            "price": ((low + high) / 2).quantize(Q6), "kept": None, "dropped": None,
            "wide": high > low * WIDE_RATIO}


def _within(price: Decimal | None, band: dict[str, Any] | None) -> bool:
    return price is not None and band is not None and band["low"] <= price <= band["high"]


def compare_platforms(prices: dict[str, Decimal]) -> tuple[dict[str, Decimal], set[str]]:
    """(the platforms kept, the ones left out): with three or more, one whose fair price is more
    than WIDE_RATIO away from the middle of all of them is left out."""
    if len(prices) < 3:
        return dict(prices), set()
    middle = _quantile(sorted(prices.values()), Decimal("0.5"))
    out = {p for p, v in prices.items() if v > middle * WIDE_RATIO or v * WIDE_RATIO < middle}
    return {p: v for p, v in prices.items() if p not in out}, out


def complete(m: api.Machine | None, gpus: int, card: Card) -> bool:
    """The card at full power, and enough CPU, RAM, PCIe, disk, network and uptime around it."""
    if m is None:
        return False
    vram = Decimal(card.vram_gb.split("/")[0])  # "16/32": two sizes sold, the smaller counts
    ram_needed = max(Decimal(FULL_RAM_MIN_GB), vram * Decimal("0.9")) * gpus
    return bool(
        m.power_w is not None
        and m.power_w >= card.tdp_w * FULL_POWER_SHARE
        and m.threads is not None
        and m.threads >= FULL_THREADS_PER_CARD * gpus
        and m.ram_gb is not None
        and m.ram_gb >= ram_needed
        and m.pcie_gbs is not None
        and m.pcie_gbs >= FULL_PCIE_GBS
        and m.disk_gb is not None
        and m.disk_gb >= FULL_DISK_GB
        and m.net_down_mbps is not None
        and m.net_down_mbps >= FULL_NET_MBPS
        and m.reliability is not None
        and m.reliability >= FULL_RELIABILITY
    )


def _full(offers: list[api.Offer], card: Card) -> dict[str, Any]:
    """The complete servers among the offers: how many, how many rented, and their prices an hour
    for one card (the cheapest free one, and the middle of the rented ones)."""
    full = [o for o in offers if complete(o.machine, o.gpus, card)]
    free = [o.hour_usd for o in full if not o.rented]
    rented = [o.hour_usd for o in full if o.rented]
    return {
        "servers": len(full),
        "rented": len(rented),
        "free_min": str(min(free).quantize(Q6)) if free else None,
        "rented_median": str(_median(rented)) if rented else None,
    }


def summarize(offers: list[api.Offer], card: Card | None = None) -> dict[str, Any]:
    """Prices are counted once per card, so an 8-card server weighs as eight cards."""
    prices = sorted(p for o in offers for p in [o.hour_usd] * o.gpus)
    rented = [p for o in offers if o.rented for p in [o.hour_usd] * o.gpus]
    hosts = [p for o in offers if o.host_usd is not None for p in [o.host_usd] * o.gpus]
    known = [o for o in offers if o.rented is not None]
    places = Counter(o.country for o in offers if o.country)
    stats: dict[str, Any] = {
        "offers": len(offers),
        "gpus": sum(o.gpus for o in offers),
        "rented_gpus": sum(o.gpus for o in known if o.rented) if known else None,
        "host_median": _median(hosts),
        "extra": {"countries": dict(places.most_common(6)), "fair": _fair_json(fair_band(prices))},
    }
    if card is not None and any(o.machine for o in offers):
        stats["extra"]["full"] = _full(offers, card)
    if prices:
        stats.update(
            price_min=prices[0],
            price_max=prices[-1],
            price_p25=_quantile(prices, Decimal("0.25")).quantize(Q6),
            price_median=_median(prices),
            price_p75=_quantile(prices, Decimal("0.75")).quantize(Q6),
            price_avg=(sum(prices, ZERO) / len(prices)).quantize(Q6),
            rented_median=_median(rented),
        )
    return stats


def last_collected(db: Session) -> datetime | None:
    return db.scalar(select(func.max(MarketSample.captured_at)))


def _group(offers: list[api.Offer]) -> dict[str, list[api.Offer]]:
    out: dict[str, list[api.Offer]] = defaultdict(list)
    for o in offers:
        out[o.card].append(o)
    return out


def collect(
    db: Session, http: httpx.Client, now: datetime, sleep: Any, force: bool = False
) -> dict[str, Any]:
    """One reading of every platform. Each platform fails alone; nothing is stored for it then."""
    last = last_collected(db)
    if not force and last and now - last < EVERY:
        return {"skipped": "read less than an hour ago"}
    result: dict[str, Any] = {}

    def store(platform: str, card: str, stats: dict[str, Any], capped: bool = False) -> None:
        db.add(MarketSample(platform=platform, card=card, captured_at=now, capped=capped, **stats))

    def clore() -> int:
        offers = api.clore_offers(http, by_platform_name("clore"), sleep)
        for card, rows in _group(offers).items():
            store("clore", card, summarize(rows, BY_KEY[card]))
        return len(offers)

    def vast() -> int:
        offers, capped = api.vast_offers(http, by_platform_name("vast"), sleep)
        for card, rows in _group(offers).items():
            store("vast", card, summarize(rows), card in capped)
        return len(offers)

    def simplepod() -> int:
        offers = api.simplepod_offers(http, by_platform_name("simplepod"), sleep)
        for card, rows in _group(offers).items():
            store("simplepod", card, summarize(rows))
        return len(offers)

    def akash() -> int:
        pools = api.akash_models(http, by_platform_name("akash"), sleep)
        by_card: dict[str, list[api.Pool]] = defaultdict(list)
        for p in pools:
            by_card[p.card].append(p)
        for card, rows in by_card.items():
            # Variants of one card (PCIe and SXM, two memory sizes): the larger stock's prices.
            main = max(rows, key=lambda r: r.gpus)
            in_use = [r.in_use for r in rows if r.in_use is not None]
            store(
                "akash",
                card,
                {
                    "offers": len(rows),
                    "gpus": sum(r.gpus for r in rows),
                    "rented_gpus": sum(in_use) if in_use else None,
                    "price_min": min((r.low for r in rows if r.low is not None), default=None),
                    "price_median": main.median,
                    "price_max": max((r.high for r in rows if r.high is not None), default=None),
                    "price_avg": main.avg,
                    "extra": {"kind": "providers' prices"},
                },
            )
        return len(pools)

    def nosana() -> int:
        pay = api.nosana_markets(http, nosana_card, sleep)
        for card, markets in pay.items():
            rewards = [m.host for m in markets]
            renters = sorted(m.renter for m in markets if m.renter is not None)
            store(
                "nosana",
                card,
                {
                    "offers": len(rewards),
                    "gpus": 0,
                    "rented_gpus": None,
                    "host_median": _median(rewards),
                    # What a job pays: the renter's side, for the rental calculator.
                    "price_min": renters[0] if renters else None,
                    "price_median": _median(renters),
                    "price_max": renters[-1] if renters else None,
                    "extra": {
                        "kind": "host pay",
                        "host_min": str(min(rewards)),
                        "host_max": str(max(rewards)),
                        "fair": _fair_json(fair_band(renters)),
                    },
                },
            )
        return sum(len(r) for r in pay.values())

    def verda() -> int:
        prices = api.verda_prices(http, by_platform_name("verda"), sleep)
        for card, each in prices.items():
            store(
                "verda",
                card,
                {
                    "offers": len(each),
                    "gpus": 0,
                    "rented_gpus": None,
                    "price_min": min(each),
                    "price_median": _median(each),
                    "price_max": max(each),
                    "extra": {"kind": "list price", "fair": _fair_json(fair_band(list(each)))},
                },
            )
        return sum(len(v) for v in prices.values())

    for name, read in (
        ("clore", clore),
        ("vast", vast),
        ("akash", akash),
        ("simplepod", simplepod),
        ("nosana", nosana),
        ("verda", verda),
    ):
        try:
            result[name] = read()
        except IntegrationError as exc:
            result[name] = f"{exc.kind}: {exc}"
    db.flush()
    return result


# ---------------------------------------------------------------- reading it back


def _latest(db: Session) -> dict[tuple[str, str], MarketSample]:
    """The newest reading of each card on each platform, up to a day old."""
    last = last_collected(db)
    if last is None:
        return {}
    newest = (
        select(
            MarketSample.platform, MarketSample.card, func.max(MarketSample.captured_at).label("at")
        )
        .where(MarketSample.captured_at >= last - timedelta(days=1))
        .group_by(MarketSample.platform, MarketSample.card)
        .subquery()
    )
    rows = db.scalars(
        select(MarketSample).join(
            newest,
            (MarketSample.platform == newest.c.platform)
            & (MarketSample.card == newest.c.card)
            & (MarketSample.captured_at == newest.c.at),
        )
    )
    return {(r.platform, r.card): r for r in rows}


def _demand(db: Session, now: datetime) -> dict[tuple[str, str], tuple[int, int]]:
    """{(platform, card): (cards rented, cards)} summed over the last week of readings, for the
    platforms that say what is rented."""
    rows = db.execute(
        select(
            MarketSample.platform,
            MarketSample.card,
            func.sum(MarketSample.rented_gpus),
            func.sum(MarketSample.gpus),
        )
        .where(
            MarketSample.captured_at >= now - DEMAND_WINDOW, MarketSample.rented_gpus.is_not(None)
        )
        .group_by(MarketSample.platform, MarketSample.card)
    )
    return {(p, c): (int(r), int(g)) for p, c, r, g in rows if g}


def _share(rented: int, cards: int) -> Decimal:
    return (Decimal(rented) / Decimal(cards) * 100).quantize(ONE)


def fee(db: Session) -> tuple[Decimal, str]:
    """(percent, basis): the cut measured on the owner's running Clore rental, else Clore's
    documented base fee."""
    rental = db.scalars(
        select(Rental)
        .where(Rental.status == RentalStatus.ACTIVE)
        .order_by(Rental.started_at.desc())
    ).first()
    if rental is not None:
        price = project.rental_money(db, rental)["usd_per_day"]
        got = project.rental_received(db, rental)["received_per_day_usd"]
        if price and got and 0 < got <= price:
            return ((1 - got / price) * 100).quantize(ONE), "measured"
    return CLORE_FEE_PERCENT, "documented"


def tariff_usd(db: Session) -> Decimal | None:
    row = cfg_service.tariff_on(db, accounting.business_today(db), "gpu")
    return row.usd_per_kwh if row else None


def _money(v: Decimal) -> Decimal:
    return v.quantize(Q6, rounding=ROUND_HALF_UP)


def economics(
    hour_price: Decimal | None,
    tdp_w: int,
    occupancy: Decimal | None,
    fee_percent: Decimal,
    tariff: Decimal | None,
    buy_usd: Decimal | None,
) -> dict[str, Any] | None:
    """Per hour a card is rented: price less the platform's cut, less the power it draws then.
    Averaged over the clock at `occupancy` percent rented. Idle draw isn't counted."""
    if hour_price is None or occupancy is None or tariff is None:
        return None
    share = occupancy / 100
    gross = hour_price * share
    cut = gross * fee_percent / 100
    power = Decimal(tdp_w) / 1000 * tariff * share
    net = gross - cut - power
    month = net * 24 * DAYS_IN_MONTH
    return {
        "hour": {
            "gross": _money(gross),
            "fee": _money(cut),
            "electricity": _money(power),
            "net": _money(net),
        },
        "day": _money(net * 24),
        "month": _money(month),
        "kwh_per_day": (Decimal(tdp_w) / 1000 * 24 * share).quantize(Decimal("0.01")),
        "roi_months": (buy_usd / month).quantize(ONE) if buy_usd and month > 0 else None,
    }


def _owned(db: Session) -> set[str]:
    """Cards the owner runs here, matched by name: 'Rig 3060' is a 3060, never a 3060 Ti."""
    names = [d.name.upper() for d in db.scalars(select(Device).where(Device.archived_at.is_(None)))]
    out = set()
    for card in sorted(CARDS, key=lambda c: -len(c.name)):
        model = card.name.upper().replace("RTX ", "")
        for name in names:
            at = name.find(model)
            rest = name[at + len(model) :] if at >= 0 else ""
            if at >= 0 and not rest.strip().startswith(("TI", "SUPER")):
                out.add(card.key)
    return out


def _platform_view(
    platform: str,
    s: MarketSample | None,
    week: tuple[int, int] | None,
    fee_percent: Decimal,
    fee_basis: str,
    tariff: Decimal | None,
    tdp_w: int,
) -> dict[str, Any] | None:
    """One platform's figures for one card, with what a host would take home there. What renters
    pay there is its fair price; on Clore, the middle of what rented cards fetch when that falls
    inside Clore's fair range (it is what renters really pay)."""
    if s is None:
        return None
    band = fair_of(s)
    renters = band["price"] if band else None
    if platform == "clore" and _within(s.rented_median, band):
        renters = s.rented_median
    terms = TERMS[platform]
    if platform == "nosana":
        renters = None  # this page is the host's side: Nosana says what it pays, used below
    if terms == "provider":
        earn, cut, cut_basis = None, None, None
    elif terms == "host_price":
        earn, cut, cut_basis = s.host_median, None, "host_price"
    elif renters is None:
        earn, cut, cut_basis = None, None, None
    else:
        cut = fee_percent  # the owner's Clore cut stands in where a platform publishes none
        cut_basis = fee_basis if terms == "clore" else "assumed"
        earn = _money(renters * (1 - cut / 100))
    occupancy = _share(*week) if week else None
    use = RUN_PERCENT
    power = Decimal(tdp_w) / 1000 * tariff if tariff is not None else None
    return {
        "offers": s.offers,
        "gpus": s.gpus,
        "rented_gpus": s.rented_gpus,
        "demand_percent": _share(s.rented_gpus, s.gpus)
        if s.rented_gpus is not None and s.gpus
        else None,
        "demand_week_percent": occupancy,
        "min": s.price_min,
        "p25": s.price_p25,
        "median": s.price_median,
        "p75": s.price_p75,
        "max": s.price_max,
        "avg": s.price_avg,
        "rented_median": s.rented_median,
        # The fair range (see BAND): what the figures here rest on.
        "fair": {"low": band["low"], "high": band["high"], "price": band["price"],
                 "kept": band["kept"], "dropped": band["dropped"], "wide": band["wide"]}
        if band else None,
        "renters_pay": renters,
        "fee_percent": cut,
        "fee_basis": cut_basis,
        "you_earn": earn,
        "earn_day_full": _money(earn * 24) if earn is not None else None,
        # A day at the share of time counted as rented, less power.
        "net_day": _money((earn - power) * 24 * use / 100)
        if earn is not None and power is not None and use is not None
        else None,
        "occupancy_used": use,
        "host": {"min": (s.extra or {}).get("host_min"), "max": (s.extra or {}).get("host_max")}
        if platform == "nosana"
        else None,
        "capped": s.capped,
        "countries": (s.extra or {}).get("countries", {}),
        "read_at": s.captured_at,
    }


def card_view(
    db: Session,
    card: Card,
    latest: dict[tuple[str, str], MarketSample],
    demand: dict[tuple[str, str], tuple[int, int]],
    prices: dict[str, MarketCardPrice],
    owned: set[str],
    fee_percent: Decimal,
    fee_basis: str,
    tariff: Decimal | None,
) -> dict[str, Any]:
    weeks = {p: demand.get((p, card.key)) for p in HOST_PLATFORMS}
    known = [w for w in weeks.values() if w]
    # Across the platforms that say: every card they list counts once.
    across = _share(sum(r for r, _g in known), sum(g for _r, g in known)) if known else None
    clore_now = latest.get(("clore", card.key))
    clore_week = weeks["clore"]
    # The headline is Clore's wherever Clore rents the card: it is where this rig is listed, the
    # owner's cut is measured there, and it is the one large market that says which cards are
    # rented and at what price. Other platforms' asking prices are what sits unrented (Vast) or a
    # few dozen data-centre cards (SimplePod, Akash), and a median of
    # those put the 4090 at twice what articles and hosts' own reports give (checked 2026-11-05).
    # A handful of cards on Clore says little (one H100 NVL server rented at a third of the others).
    on_clore = bool(
        clore_now and clore_now.rented_median and clore_now.gpus >= CLORE_MIN_CARDS and clore_week
    )
    full = ((clore_now.extra or {}).get("full") if clore_now else None) or {}
    clore_band = fair_of(clore_now)
    # Clore's own figures count only inside its fair range: an unrented server priced at $50 a
    # day isn't what a card fetches.
    free_min = Decimal(full["free_min"]) if full.get("free_min") else None
    free_min = free_min if _within(free_min, clore_band) else None
    full_rented = Decimal(full["rented_median"]) if full.get("rented_median") else None
    full_rented = full_rented if _within(full_rented, clore_band) else None
    on_clore = on_clore and _within(clore_now.rented_median if clore_now else None, clore_band)
    # Best first: a little under the cheapest complete server free now; the middle of the
    # complete ones rented, when none is free; the middle of all rented ones; the other platforms.
    basis = (
        "clore_full"
        if free_min is not None
        else "clore_full_rented"
        if full_rented is not None
        else "clore"
        if on_clore
        else "market"
    )
    from_clore = basis != "market" and bool(clore_week)
    occupancy = _share(*clore_week) if from_clore and clore_week else across
    platforms = {
        p: _platform_view(
            p,
            latest.get((p, card.key)),
            weeks.get(p),
            fee_percent,
            fee_basis,
            tariff,
            card.tdp_w,
        )
        for p in PLATFORMS
    }
    # What this rig could ask: the platforms it could be listed on, each at its fair price, less
    # any platform far from the others.
    asked_by, left_out = compare_platforms({
        p: v["renters_pay"] for p, v in platforms.items()
        if p in HOST_PLATFORMS and v and v["renters_pay"] is not None})
    for p in left_out:
        platforms[p]["left_out"] = True
    asked = list(asked_by.values())
    # Elsewhere, the middle of what renters pay on each platform, one vote each.
    price = (
        _money(free_min * (1 - UNDERCUT_PERCENT / 100))
        if basis == "clore_full" and free_min is not None
        else full_rented
        if basis == "clore_full_rented"
        else clore_now.rented_median
        if basis == "clore" and clore_now
        else _median(asked)
    )
    # Never above the reasonable high of the platforms kept.
    highs = [platforms[p]["fair"]["high"] for p in asked_by if platforms[p]["fair"]]
    if price is not None and highs and price > max(highs):
        price, basis = _median(asked), "market"
    lows = asked
    best = max(
        ((p, v) for p, v in platforms.items() if v and v["net_day"] is not None),
        key=lambda pv: pv[1]["net_day"],
        default=(None, None),
    )[0]
    own = prices.get(card.key)
    used = USED.get(card.key)
    buy, buy_basis = (
        (own.usd, "owner")
        if own
        else (Decimal(used.usd), used.basis)
        if used
        else (Decimal(card.msrp_usd), "msrp")
        if card.msrp_usd
        else (None, None)
    )
    return {
        "key": card.key,
        "name": card.name,
        "generation": card.generation,
        "vram_gb": card.vram_gb,
        "tdp_w": card.tdp_w,
        "msrp_usd": card.msrp_usd,
        "launched": card.launched,
        "buy_usd": buy,
        "buy_basis": buy_basis,
        "used": {
            "usd": used.usd,
            "low": used.low,
            "high": used.high,
            "sales": used.sales,
            "basis": used.basis,
            "source": used.source,
            "as_of": AS_OF,
        }
        if used
        else None,
        "price": price,
        "price_low": min(lows) if lows else None,
        "price_high": max(lows) if lows else None,
        "platform_count": len(asked),
        "left_out": sorted(left_out),
        # Where the price comes from: see `basis` above.
        "basis": basis if price is not None else None,
        "full": {
            "servers": full.get("servers", 0),
            "rented": full.get("rented", 0),
            "free_min": free_min,
            "rented_median": full_rented,
            "undercut_percent": UNDERCUT_PERCENT,
        }
        if full
        else None,
        "market_price": _median(asked),
        "market_demand_percent": across,
        "demand_percent": occupancy,
        # Cards behind the share, in the newest reading (the week's sum counts each one per hour).
        "demand_cards": clore_now.gpus
        if from_clore and clore_now
        else sum(
            s.gpus for p, w in weeks.items() if w and (s := latest.get((p, card.key))) is not None
        ),
        "demand_platforms": ["clore"] if from_clore else [p for p, w in weeks.items() if w],
        "offers": sum(v["offers"] for v in platforms.values() if v),
        "owned": card.key in owned,
        "best_platform": best,
        "platforms": platforms,
        "run_percent": RUN_PERCENT,
        "economics": economics(price, card.tdp_w, RUN_PERCENT, fee_percent, tariff, buy),
    }


def _context(db: Session, now: datetime) -> dict[str, Any]:
    fee_percent, fee_basis = fee(db)
    return {
        "latest": _latest(db),
        "demand": _demand(db, now),
        "prices": {p.card: p for p in db.scalars(select(MarketCardPrice))},
        "owned": _owned(db),
        "fee_percent": fee_percent,
        "fee_basis": fee_basis,
        "tariff": tariff_usd(db),
    }


def _terms(ctx: dict[str, Any], db: Session) -> dict[str, Any]:
    return {
        "collected_at": last_collected(db),
        "fee_percent": ctx["fee_percent"],
        "fee_basis": ctx["fee_basis"],
        "tariff_usd_per_kwh": ctx["tariff"],
    }


def market(db: Session, now: datetime) -> dict[str, Any]:
    ctx = _context(db, now)
    return {**_terms(ctx, db), "cards": [card_view(db, c, **ctx) for c in CARDS]}


RENTAL_GROUPS = ("consumer", "datacenter")


def rental(db: Session, now: datetime) -> dict[str, Any]:
    """What renting a card costs, from the panel's own hourly readings: each platform's fair price
    an hour (see BAND: outlying listings dropped, halfway between the reasonable low and high),
    the middle of the platforms kept ("typical"), and the lowest of them. A platform far from the
    others is listed but left out of both. Only cards that some platform prices now. Clore and
    Vast send every listing; Akash and SimplePod their providers' prices; Nosana what a job pays;
    Verda its list."""
    latest = _latest(db)
    bhd = cfg_service.fx_rate_at(db, "BHD", "USD", now)
    cards = []
    for card in CARDS:
        rows = []
        for platform in PLATFORMS:
            s = latest.get((platform, card.key))
            band = fair_of(s)
            if s is None or band is None:
                continue
            rows.append({
                "platform": platform,
                # The fair price (see BAND), between the reasonable low and high.
                "median": band["price"],
                "low": band["low"],
                "high": band["high"],
                "raw_low": s.price_min,
                "raw_high": s.price_max,
                "dropped": band["dropped"],
                "wide": band["wide"],
                "listings": s.offers,
                "cards": s.gpus or None,
                "kind": "list" if TERMS[platform] == "provider" else "market",
                "read_at": s.captured_at,
            })
        if not rows:
            continue
        kept, left_out = compare_platforms({r["platform"]: r["median"] for r in rows})
        for r in rows:
            r["left_out"] = r["platform"] in left_out
        rows.sort(key=lambda r: (r["left_out"], r["median"], r["platform"]))
        lowest = min(kept.items(), key=lambda kv: (kv[1], kv[0]))
        cards.append({
            "key": card.key,
            "name": card.name,
            "vram_gb": card.vram_gb,
            "group": "datacenter" if card.server or card.generation == "pro" else "consumer",
            # The middle of the platforms kept, one vote each; the lowest of them.
            "typical": _median(list(kept.values())),
            "lowest": lowest[1],
            "lowest_platform": lowest[0],
            "platforms": rows,
        })
    return {
        "collected_at": last_collected(db),
        "usd_per_bhd": bhd.rate if bhd else None,
        "bhd_as_of": bhd.as_of if bhd else None,
        "cards": cards,
    }


def history(db: Session, card: str, now: datetime) -> list[dict[str, Any]]:
    """Per day and platform: the lowest and highest asked, the median's average, and the share
    rented where the platform says."""
    rows = db.scalars(
        select(MarketSample)
        .where(
            MarketSample.card == card,
            MarketSample.platform.in_(PLATFORMS),
            MarketSample.captured_at >= now - timedelta(days=HISTORY_DAYS),
        )
        .order_by(MarketSample.captured_at)
    )
    days: dict[tuple[date, str], list[MarketSample]] = defaultdict(list)
    for r in rows:
        days[(r.captured_at.date(), r.platform)].append(r)
    out = []
    for (day, platform), samples in sorted(days.items()):
        medians = [m for s in samples if (m := s.price_median or s.host_median) is not None]
        rented = [(s.rented_gpus, s.gpus) for s in samples if s.rented_gpus is not None and s.gpus]
        out.append(
            {
                "day": day,
                "platform": platform,
                "min": min((s.price_min for s in samples if s.price_min is not None), default=None),
                "median": (sum(medians, ZERO) / len(medians)).quantize(Q6) if medians else None,
                "max": max((s.price_max for s in samples if s.price_max is not None), default=None),
                "demand_percent": _share(sum(r for r, _g in rented), sum(g for _r, g in rented))
                if rented
                else None,
                "readings": len(samples),
            }
        )
    return out


def detail(db: Session, key: str, now: datetime) -> dict[str, Any] | None:
    card = BY_KEY.get(key)
    if card is None:
        return None
    ctx = _context(db, now)
    return {**card_view(db, card, **ctx), **_terms(ctx, db), "history": history(db, key, now)}

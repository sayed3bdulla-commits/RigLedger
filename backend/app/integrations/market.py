"""Public marketplace listings, read without any key (checked live on 2026-11-05):

- Clore.ai `GET /v1/marketplace`: every server listed, rented or not, with its price per day and
  its cards, and which are rented.
- Vast.ai `GET /api/v0/bundles/?q=...`: offers that can be rented now, one card name per query.
  Without a key it sends at most 64 offers per query.
- Akash console `GET /v1/gpu-prices`: per card model, providers' lowest, median and highest price
  an hour and how many of the cards are free, so how many are in use.
- Nosana `GET /api/markets` (the API its dashboard reads): what each market pays a host an hour,
  and in NOS what a job pays and what the host gets a second; the renter's price is the host's
  pay times that ratio (1.1 on 2026-11-25: its 10% network fee).
- SimplePod `GET /instances/market/list`: every listing, with its price and how many of its
  cards are rented.

- Verda (formerly DataCrunch) `GET /v1/instance-types`: its public price list, per instance, on
  demand. A cloud provider, not a marketplace: no host can list cards there, so its prices are
  what a renter pays elsewhere, never what this rig could earn.

RunPod isn't read: its cards are all taken, so its lowest price says nothing. TensorDock's
marketplace answers only with an account, and OctaSpace and Salad publish no listing
that can be read, so they aren't read.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

import httpx

from app.integrations.base import IntegrationError, request_json

CLORE_URL = "https://api.clore.ai/v1/marketplace"
VAST_URL = "https://console.vast.ai/api/v0/bundles/"
VAST_LIMIT = 64
VAST_INTERVAL = 1.5
AKASH_URL = "https://console-api.akash.network/v1/gpu-prices"
NOSANA_URL = "https://dashboard.k8s.prd.nos.ci/api/markets"
SIMPLEPOD_URL = "https://api.simplepod.ai/instances/market/list"
SIMPLEPOD_PAGE = 1000
VERDA_URL = "https://api.verda.com/v1/instance-types"


@dataclass(frozen=True)
class Machine:
    """What Clore says about the server around the cards, per server (not per card)."""

    power_w: int | None  # the lowest power limit set on its cards
    threads: int | None
    ram_gb: Decimal | None
    pcie_gbs: Decimal | None  # one card's PCIe link, GB/s
    disk_gb: Decimal | None
    net_down_mbps: Decimal | None
    reliability: Decimal | None


@dataclass(frozen=True)
class Offer:
    card: str
    gpus: int
    hour_usd: Decimal  # per card
    rented: bool | None
    country: str | None
    host_usd: Decimal | None = None  # per card, what the host gets, where the platform says
    machine: Machine | None = None


# GB/s per lane by PCIe generation.
_LANE = {1: Decimal("0.25"), 2: Decimal("0.5"), 3: Decimal(1), 4: Decimal(2), 5: Decimal(4)}


def _machine(s: dict[str, Any]) -> Machine:
    spec = s.get("specs") or {}
    limits = [p for p in spec.get("pl") or [] if isinstance(p, (int, float))]
    cpus = str(spec.get("cpus") or "").partition("/")[2]
    disk = re.search(r"([\d.]+)\s*GB\s*$", str(spec.get("disk") or ""))
    rev, width = spec.get("pcie_rev"), spec.get("pcie_width")
    return Machine(
        power_w=int(min(limits)) if limits else None,
        threads=int(cpus) if cpus.isdigit() else None,
        ram_gb=_decimal(spec.get("ram")),
        pcie_gbs=_LANE[rev] * width if rev in _LANE and isinstance(width, int) else None,
        disk_gb=_decimal(disk.group(1)) if disk else None,
        net_down_mbps=_decimal((spec.get("net") or {}).get("down")),
        reliability=_decimal(s.get("reliability")),
    )


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = Decimal(str(value))
    except InvalidOperation:
        return None
    return out if out.is_finite() and out > 0 else None


def _get(http: httpx.Client, url: str, what: str, sleep: Callable[[float], None], **kw: Any) -> Any:
    status, data = request_json(http, kw.pop("method", "GET"), url, sleep=sleep, **kw)
    if status != 200:
        raise IntegrationError("bad_response", f"{what}: HTTP {status}")
    return data


def clore_offers(
    http: httpx.Client, names: dict[str, str], sleep: Callable[[float], None] = time.sleep
) -> list[Offer]:
    """Servers whose cards are all one known card. A mixed server says nothing about either."""
    data = _get(http, CLORE_URL, "Clore marketplace", sleep)
    servers = data.get("servers") if isinstance(data, dict) else None
    if not isinstance(servers, list):
        raise IntegrationError("bad_response", "Clore marketplace: no servers list")
    out = []
    for s in servers:
        if not isinstance(s, dict):
            continue
        cards = s.get("gpu_array")
        if not isinstance(cards, list) or not cards or len(set(cards)) != 1:
            continue
        card = names.get(str(cards[0]))
        usd = (s.get("price") or {}).get("usd") or {}
        # The same listing priced in USD, or in CLORE or BTC shown in dollars by Clore itself.
        per_day = next(
            (
                p
                for k in ("on_demand_usd", "on_demand_clore", "on_demand_btc")
                if (p := _decimal(usd.get(k))) is not None
            ),
            None,
        )
        if card is None or per_day is None:
            continue
        net = (s.get("specs") or {}).get("net") or {}
        out.append(
            Offer(
                card,
                len(cards),
                per_day / len(cards) / 24,
                bool(s.get("rented")),
                str(net.get("cc")) if net.get("cc") else None,
                machine=_machine(s),
            )
        )
    return out


def vast_offers(
    http: httpx.Client, names: dict[str, str], sleep: Callable[[float], None] = time.sleep
) -> tuple[list[Offer], set[str]]:
    """(offers, cards for which Vast sent its maximum)."""
    out, capped = [], set()
    for i, (name, card) in enumerate(names.items()):
        if i:
            sleep(VAST_INTERVAL)
        q = json.dumps(
            {
                "rentable": {"eq": True},
                "type": "on-demand",
                "gpu_name": {"eq": name},
                "limit": VAST_LIMIT,
            }
        )
        data = _get(http, f"{VAST_URL}?q={quote(q)}", "Vast search", sleep)
        offers = data.get("offers") if isinstance(data, dict) else None
        if not isinstance(offers, list):
            raise IntegrationError("bad_response", "Vast search: no offers list")
        if len(offers) >= VAST_LIMIT:
            capped.add(card)
        for o in offers:
            if not isinstance(o, dict):
                continue
            gpus, price = o.get("num_gpus"), _decimal(o.get("dph_total"))
            if not isinstance(gpus, int) or gpus <= 0 or price is None:
                continue
            place = str(o.get("geolocation") or "").rpartition(",")[2].strip() or None
            # dph_base is the host's own price: since June 2024 Vast says it's what hosts earn,
            # its own cut being added on the renter's side.
            base = _decimal(o.get("dph_base"))
            out.append(Offer(card, gpus, price / gpus, None, place, base / gpus if base else None))
    return out, capped


@dataclass(frozen=True)
class Pool:
    """A platform's own summary of one card, where it sends no single offers."""

    card: str
    gpus: int
    in_use: int | None
    low: Decimal | None
    median: Decimal | None
    high: Decimal | None
    avg: Decimal | None = None


def akash_models(
    http: httpx.Client, names: dict[str, str], sleep: Callable[[float], None] = time.sleep
) -> list[Pool]:
    data = _get(http, AKASH_URL, "Akash GPU prices", sleep)
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        raise IntegrationError("bad_response", "Akash GPU prices: no models")
    out = []
    for m in models:
        if not isinstance(m, dict) or (card := names.get(str(m.get("model", "")).lower())) is None:
            continue
        avail, price = m.get("availability") or {}, m.get("price") or {}
        total, free = avail.get("total"), avail.get("available")
        if not isinstance(total, int) or total <= 0:
            continue
        out.append(
            Pool(
                card,
                total,
                total - free if isinstance(free, int) else None,
                _decimal(price.get("min")),
                _decimal(price.get("med")),
                _decimal(price.get("max")),
                _decimal(price.get("avg")),
            )
        )
    return out


@dataclass(frozen=True)
class NosanaPay:
    host: Decimal  # what a host is paid an hour, USD
    renter: Decimal | None  # what the job pays an hour, USD: the host's pay plus Nosana's fee


def nosana_markets(
    http: httpx.Client,
    card_of: Callable[[str], str | None],
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, list[NosanaPay]]:
    """{card: what its markets pay}. Premium and community markets both count. The renter's price
    comes from Nosana's own two NOS figures, so it follows whatever fee it charges."""
    data = _get(http, NOSANA_URL, "Nosana markets", sleep)
    if not isinstance(data, list):
        raise IntegrationError("bad_response", "Nosana markets: not a list")
    out: dict[str, list[NosanaPay]] = {}
    for m in data:
        if not isinstance(m, dict) or (card := card_of(str(m.get("slug", "")))) is None:
            continue
        pay = _decimal(m.get("usd_reward_per_hour"))
        if pay is None:
            continue
        job, host = _decimal(m.get("nos_job_price_per_second")), _decimal(
            m.get("nos_reward_per_second"))
        out.setdefault(card, []).append(NosanaPay(pay, pay * job / host if job and host else None))
    return out


VERDA_GPU = re.compile(r"^(\d+)x (.+?)\s*$")


def verda_prices(
    http: httpx.Client, names: dict[str, str], sleep: Callable[[float], None] = time.sleep
) -> dict[str, list[Decimal]]:
    """{card: on-demand price for one card an hour, one per instance size}. Confidential-computing
    instances (CC) are a different product and are left out, as are CPU-only ones."""
    data = _get(http, VERDA_URL, "Verda instance types", sleep)
    if not isinstance(data, list):
        raise IntegrationError("bad_response", "Verda instance types: not a list")
    out: dict[str, list[Decimal]] = {}
    for t in data:
        if not isinstance(t, dict) or str(t.get("currency", "usd")).lower() != "usd":
            continue
        found = VERDA_GPU.match(str((t.get("gpu") or {}).get("description") or ""))
        price = _decimal(t.get("price_per_hour"))
        if not found or price is None or " CC " in f" {found.group(2)} ":
            continue
        card = names.get(found.group(2))
        if card is not None:
            out.setdefault(card, []).append(price / int(found.group(1)))
    return out


def simplepod_offers(
    http: httpx.Client, names: dict[str, str], sleep: Callable[[float], None] = time.sleep
) -> list[Offer]:
    """Each rig's cards, rented or free, at its price per card. SimplePod lists one rig several
    ways (one card, two, eight), each with its own count of instances and of those rented, and
    `pricePerGpu` is the price of the whole instance: so the price is divided by the instance's
    cards, and a rig's cards are counted once. A listing of MIG slices isn't a card."""
    data = _get(http, f"{SIMPLEPOD_URL}?itemsPerPage={SIMPLEPOD_PAGE}", "SimplePod market", sleep)
    if not isinstance(data, list):
        raise IntegrationError("bad_response", "SimplePod market: not a list")
    rigs: dict[Any, dict[str, Any]] = {}
    for o in data:
        if not isinstance(o, dict) or (card := names.get(str(o.get("gpuModel")))) is None:
            continue
        price, per, rented = (
            _decimal(o.get("pricePerGpu")),
            o.get("gpuCount"),
            o.get("rentedDemandCount"),
        )
        rig = o.get("rig") or {}
        size = rig.get("gpuCount")
        if (
            price is None
            or not isinstance(per, int)
            or per <= 0
            or not isinstance(size, int)
            or size <= 0
        ):
            continue
        r = rigs.setdefault(
            rig.get("id") or id(o),
            {"card": card, "cards": size, "rented": [], "prices": [], "place": rig.get("country")},
        )
        r["prices"].append(price / per)
        if isinstance(rented, int) and rented > 0:
            r["rented"].append((rented * per, price / per))
    out = []
    for r in rigs.values():
        rented_cards, free_price = 0, min(r["prices"])
        for cards, each in r["rented"]:
            cards = min(cards, r["cards"] - rented_cards)
            if cards > 0:
                out.append(Offer(r["card"], cards, each, True, r["place"]))
                rented_cards += cards
        if r["cards"] - rented_cards > 0:
            out.append(Offer(r["card"], r["cards"] - rented_cards, free_price, False, r["place"]))
    return out

"""Coin -> USD prices from CoinGecko's public API. Every stored rate records this source."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx

from app.integrations.base import IntegrationError, request_json

BASE = "https://api.coingecko.com/api/v3"
SOURCE = "coingecko"
# Our currency code -> CoinGecko id. An account can add others with config.price_id.
COIN_IDS = {
    "CLORE": "clore-ai",
    "BTC": "bitcoin",
    "DGB": "digibyte",
    "QUAI": "quai-network",
    "ETC": "ethereum-classic",
    "RVN": "ravencoin",
    "KAS": "kaspa",
    "ERG": "ergo",
    "XMR": "monero",
    "ALPH": "alephium",
    "CFX": "conflux-token",
    "NEXA": "nexacoin",
    "ZEC": "zcash",
    "LTC": "litecoin",
    "BCH": "bitcoin-cash",
    "BSV": "bitcoin-cash-sv",
    "ALEO": "aleo",
    "XEC": "ecash",
    "FB": "fractal-bitcoin",
    "PRL": "pearl-2",  # listed with Pearl Research Labs' own site and repository
    "USDT": "tether",
    "USDC": "usd-coin",
}


def current(http: httpx.Client, ids: dict[str, str]) -> dict[str, Decimal]:
    """{currency: USD price}; a coin the source doesn't price is simply absent."""
    if not ids:
        return {}
    status, data = request_json(
        http,
        "GET",
        f"{BASE}/simple/price",
        params={"ids": ",".join(sorted(set(ids.values()))), "vs_currencies": "usd"},
    )
    if status != 200 or not isinstance(data, dict):
        raise IntegrationError("bad_response", f"CoinGecko price: HTTP {status}")
    out: dict[str, Decimal] = {}
    for code, coin_id in ids.items():
        usd = (data.get(coin_id) or {}).get("usd")
        if usd is not None and not isinstance(usd, bool) and Decimal(str(usd)) > 0:
            out[code] = Decimal(str(usd))
    return out


def live(http: httpx.Client, codes: list[str]) -> dict[str, dict[str, Any]]:
    """The source's own figures at full precision: price, its 24-hour change and when it last
    updated them. A coin the source doesn't answer for is absent."""
    ids = {code: COIN_IDS[code] for code in codes}
    status, data = request_json(
        http,
        "GET",
        f"{BASE}/simple/price",
        params={
            "ids": ",".join(ids.values()),
            "vs_currencies": "usd",
            "include_24hr_change": "true",
            "include_last_updated_at": "true",
            "precision": "full",
        },
    )
    if status != 200 or not isinstance(data, dict):
        raise IntegrationError("bad_response", f"CoinGecko price: HTTP {status}")
    out: dict[str, dict[str, Any]] = {}
    for code, coin_id in ids.items():
        entry = data.get(coin_id)
        usd = entry.get("usd") if isinstance(entry, dict) else None
        if usd is None or isinstance(usd, bool) or Decimal(str(usd)) <= 0:
            continue
        change, at = entry.get("usd_24h_change"), entry.get("last_updated_at")
        out[code] = {
            "usd": Decimal(str(usd)),
            "change_24h": Decimal(str(change)) if change is not None else None,
            "as_of": datetime.fromtimestamp(at, tz=UTC) if at else None,
        }
    return out


def daily_history(
    http: httpx.Client, coin_id: str, days: int, sleep: Callable[[float], None] = time.sleep
) -> list[tuple[datetime, Decimal]]:
    status, data = request_json(
        http,
        "GET",
        f"{BASE}/coins/{coin_id}/market_chart",
        sleep=sleep,
        params={"vs_currency": "usd", "days": days, "interval": "daily"},
    )
    if status != 200 or not isinstance(data, dict):
        raise IntegrationError("bad_response", f"CoinGecko history: HTTP {status}")
    return [_point(p) for p in data.get("prices") or [] if _valid(p)]


def _valid(point: Any) -> bool:
    return (
        isinstance(point, list)
        and len(point) == 2
        and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in point)
        and point[1] > 0
    )


def _point(point: list[float]) -> tuple[datetime, Decimal]:
    return datetime.fromtimestamp(point[0] / 1000, tz=UTC), Decimal(str(point[1]))

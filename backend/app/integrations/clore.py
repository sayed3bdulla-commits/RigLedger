"""Clore.ai host API (docs/INTEGRATIONS_RESEARCH.md). Read-only: only GET endpoints are used.

Prices are PER DAY. The API has no host earnings history, so nothing here is actual revenue.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.integrations.base import IntegrationError, request_json
from app.models.common import RentalType

BASE = "https://api.clore.ai/v1"
MIN_INTERVAL = 1.1  # documented limit: 1 request/second per key
RATE_LIMIT_RETRIES = 3

# Clore's wallet/currency names -> our currency codes.
CURRENCIES = {
    "clore-blockchain": "CLORE",
    "clore": "CLORE",
    "bitcoin": "BTC",
    "btc": "BTC",
    "usd": "USD",
    "usd-blockchain": "USD",
    "usdt": "USDT",
    "usdc": "USDC",
}
RENTAL_TYPES = {
    1: RentalType.SPOT,
    2: RentalType.ON_DEMAND,
    3: RentalType.FIXED_USD,
    "spot": RentalType.SPOT,
    "on_demand": RentalType.ON_DEMAND,
    "on-demand": RentalType.ON_DEMAND,
    "ondemand": RentalType.ON_DEMAND,
    "fixed": RentalType.FIXED_USD,
    "fixed_usd": RentalType.FIXED_USD,
}


def currency_code(name: str) -> str:
    return CURRENCIES.get(name.strip().lower(), name.strip().upper())


def ms_to_datetime(value: Any) -> datetime | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
        return None
    return datetime.fromtimestamp(value / 1000, tz=UTC)


def to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


@dataclass(frozen=True)
class Tenant:
    rental_type: RentalType
    currency: str
    price_per_day: Decimal
    gpu_count: int | None
    ends_at: datetime | None


@dataclass
class ServerState:
    name: str
    online: bool | None
    is_rented: bool
    rented_gpus: int | None
    total_gpus: int | None
    ends_at: datetime | None
    price_per_day: dict[str, str]
    tenants: list[Tenant] = field(default_factory=list)


class CloreClient:
    def __init__(
        self, http: httpx.Client, api_key: str, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self.http, self.api_key, self.sleep = http, api_key, sleep
        self._last_call: float | None = None

    def _get(self, path: str, body: dict[str, Any] | None = None) -> Any:
        for _ in range(RATE_LIMIT_RETRIES):
            if self._last_call is not None:
                self.sleep(MIN_INTERVAL)
            self._last_call = time.monotonic()
            status, data = request_json(
                self.http,
                "GET",
                f"{BASE}/{path}",
                sleep=self.sleep,
                headers={"auth": self.api_key},
                json=body,
            )
            code = data.get("code") if isinstance(data, dict) else None
            if code == 0:
                return data
            if code == 3 or status in (401, 403):
                raise IntegrationError("auth", "Clore refused the API key (code 3)")
            if code == 5 or status == 429:
                self.sleep(MIN_INTERVAL * 3)
                continue
            raise IntegrationError("bad_response", f"Clore {path}: HTTP {status}, code {code}")
        raise IntegrationError("rate_limited", f"Clore {path}: still rate limited")

    def my_servers(self) -> Any:
        return self._get("my_servers")

    def server_config(self, name: str) -> Any:
        return self._get("server_config", {"server_name": name})

    def wallets(self) -> Any:
        return self._get("wallets")


def parse_tenant(raw: dict[str, Any]) -> Tenant | None:
    price = to_decimal(raw.get("price"))
    currency = raw.get("currency")
    if price is None or not isinstance(currency, str):
        return None
    kind = raw.get("rental_type")
    return Tenant(
        RENTAL_TYPES.get(kind.lower() if isinstance(kind, str) else kind, RentalType.UNKNOWN),
        currency_code(currency),
        price,
        raw.get("gpu_count") if isinstance(raw.get("gpu_count"), int) else None,
        ms_to_datetime(raw.get("remaining_time")),
    )


def parse_server(raw: dict[str, Any], config: dict[str, Any] | None = None) -> ServerState:
    """`config` is the server_config payload when one was fetched (rented servers only)."""
    if not isinstance(raw.get("name"), str):
        raise IntegrationError("bad_response", "Clore my_servers: server without a name")
    cfg = (config or {}).get("config") or {}
    state = raw.get("rental_state", cfg.get("rental_state"))
    rented_gpus = raw.get("rented_gpus", cfg.get("rented_gpus"))
    is_rented = state in ("partial", "full") or (isinstance(rented_gpus, int) and rented_gpus > 0)
    tenants = [
        t for t in (parse_tenant(x) for x in cfg.get("tenants") or [] if isinstance(x, dict)) if t
    ]
    if is_rented and not tenants:
        # Older orders may carry only the aggregate price.
        for name, value in (raw.get("rented_price_by_currency") or {}).items():
            price = to_decimal(value)
            if price is not None:
                tenants.append(
                    Tenant(
                        RentalType.UNKNOWN,
                        currency_code(name),
                        price,
                        rented_gpus if isinstance(rented_gpus, int) else None,
                        ms_to_datetime(raw.get("remaining_time")),
                    )
                )
    pricing = raw.get("pricing") if isinstance(raw.get("pricing"), dict) else {}
    online = raw.get("online")
    return ServerState(
        name=raw["name"],
        online=online if isinstance(online, bool) else None,
        is_rented=is_rented,
        rented_gpus=rented_gpus if isinstance(rented_gpus, int) else None,
        total_gpus=raw.get("total_gpus") if isinstance(raw.get("total_gpus"), int) else None,
        ends_at=ms_to_datetime(raw.get("remaining_time")),
        price_per_day={
            currency_code(k): str(v) for k, v in pricing.items() if to_decimal(v) is not None
        },
        tenants=tenants,
    )

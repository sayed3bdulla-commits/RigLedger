"""Kryptex pool API (https://pool.kryptex.com/openapi.yaml): public, keyed by coin + address.

The site bans addresses that make many refused requests, so a refusal stops the whole run and
the account backs off (services/sync.py). Calls are spaced and only a few are made per hour.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

import httpx

from app.integrations.base import IntegrationError, request_json

BASE = "https://pool.kryptex.com"
MIN_INTERVAL = 1.5
MAX_PAYOUT_PAGES = 5
MILLISECONDS_FROM = 100_000_000_000  # as seconds this would be the year 5138
HASHRATE_UNIT = "H/s"  # checked against the same worker's TH/s on Kryptex's own dashboard


def to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _from_epoch(value: float) -> datetime:
    """The live API sends milliseconds for last_share although the spec only says integer."""
    return datetime.fromtimestamp(value / 1000 if value >= MILLISECONDS_FROM else value, tz=UTC)


def hashrate_of(worker: dict[str, Any]) -> Decimal | None:
    """H/s. The live API has avg_hashrate_30m, as text, and no `hashrate` field."""
    return to_decimal(worker.get("avg_hashrate_30m", worker.get("hashrate")))


def reward_day(point: dict[str, Any]) -> date | None:
    """The live reward chart sends `timestamp`, in milliseconds at UTC midnight; `date` is kept for
    the shape the spec first suggested."""
    return parse_day(point.get("timestamp", point.get("date")))


def parse_day(value: Any) -> date | None:
    """Reward-chart dates: unix time or ISO text (the spec doesn't fix the format)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _from_epoch(value).date()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def parse_time(value: Any) -> datetime | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return _from_epoch(value)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


class KryptexClient:
    def __init__(
        self,
        http: httpx.Client,
        coin: str,
        address: str,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.http, self.sleep = http, sleep
        # Miners may leave the prefix off a BCH address, and the pool takes their shares either way,
        # but its API answers zeros without it (seen on the live API).
        if coin.lower() == "bch" and ":" not in address:
            address = f"bitcoincash:{address}"
        self.coin, self.address = quote(coin.lower(), safe=""), quote(address, safe="")
        self._called = False

    def _get(self, version: str, tail: str, **params: Any) -> Any:
        return self._fetch(f"{BASE}/{self.coin}/api/{version}/miner/{tail}", tail, params)

    def _fetch(self, url: str, tail: str, params: dict[str, Any]) -> Any:
        if self._called:
            self.sleep(MIN_INTERVAL)
        self._called = True
        status, data = request_json(self.http, "GET", url, sleep=self.sleep, params=params or None)
        if status in (401, 403, 404, 410, 429):
            raise IntegrationError("blocked", f"Kryptex refused the request: HTTP {status}")
        if status != 200:
            raise IntegrationError("bad_response", f"Kryptex {tail.split('/')[0]}: HTTP {status}")
        return data

    def pool_info(self) -> dict[str, Any]:
        """The coin's network as the pool sees it: net_hashrate, block_time, block_reward, fee."""
        data = self._fetch(f"{BASE}/{self.coin}/api/v1/pool/info", "pool/info", {})
        if not isinstance(data, dict):
            raise IntegrationError("bad_response", "Kryptex pool/info: not an object")
        return data

    def balance(self) -> Any:
        return self._get("v1", f"balance/{self.address}")

    def reward_chart(self) -> list[dict[str, Any]]:
        data = self._get("v1", f"reward-chart/{self.address}")
        if not isinstance(data, list):
            raise IntegrationError("bad_response", "Kryptex reward-chart: not a list")
        return [p for p in data if isinstance(p, dict)]

    def workers(self) -> list[dict[str, Any]]:
        data = self._get("v3", f"workers/{self.address}")
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise IntegrationError("bad_response", "Kryptex workers: no results")
        return [w for w in results if isinstance(w, dict)]

    def payouts(self, stop_at: set[str]) -> list[dict[str, Any]]:
        """Newest pages until a page holds only known ids, or the page cap."""
        out: list[dict[str, Any]] = []
        for page in range(1, MAX_PAYOUT_PAGES + 1):
            data = self._get("v1", f"payouts/{self.address}", page=page)
            results = data.get("results") if isinstance(data, dict) else None
            if not isinstance(results, list):
                raise IntegrationError("bad_response", "Kryptex payouts: no results")
            rows = [p for p in results if isinstance(p, dict)]
            out += rows
            if not rows or not data.get("next") or all(payout_id(p) in stop_at for p in rows):
                break
        return out


def payout_id(raw: dict[str, Any]) -> str:
    """The txid when present; otherwise date+amount, which a re-import reproduces exactly."""
    txid = raw.get("txid")
    return str(txid) if txid else f"{raw.get('date')}:{raw.get('received')}"


def pool_exists(http: httpx.Client, coin: str) -> bool | None:
    """Whether Kryptex runs a pool for `coin` (its short code, as in the pool's own address:
    `prl`, `xmr`): one read of its pool/info, never retried, so adding an account costs one call.
    False when Kryptex answers it has none (404, or 502 from its gateway: seen on 2026-12-02 for
    a code it doesn't know); None when it can't be told (no answer, or a refusal)."""
    try:
        resp = http.get(f"{BASE}/{quote(coin.lower(), safe='')}/api/v1/pool/info", timeout=10)
    except httpx.HTTPError:
        return None
    if resp.status_code == 200:
        return True
    if resp.status_code in (404, 502):
        return False
    return None

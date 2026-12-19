"""Shared HTTP behaviour for platform connectors: bounded retries on outages, none on refusals."""

from __future__ import annotations

import time
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

RETRY_DELAYS = (2.0, 8.0)  # seconds, after the first failed attempt
TIMEOUT = httpx.Timeout(20.0, connect=10.0)


class IntegrationError(Exception):
    """`kind`: auth (credentials refused), blocked (refused or banned by the site, don't hammer),
    rate_limited, unavailable (outage, retry later), bad_response (unexpected shape)."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def make_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        timeout=TIMEOUT,
        transport=transport,
        follow_redirects=False,
        headers={"User-Agent": "gpu-platform/0.1"},
    )


def request_json(
    http: httpx.Client,
    method: str,
    url: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
    delays: tuple[float, ...] = RETRY_DELAYS,
    **kwargs: Any,
) -> tuple[int, Any]:
    """(status, JSON). Retries timeouts and 5xx after each of `delays`. A refusal (4xx) is final:
    retrying would at best waste calls and at worst get the address banned."""
    last = "no attempt"
    for attempt, delay in enumerate((*delays, None)):
        try:
            resp = http.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            last = type(exc).__name__  # never str(exc): it can echo URLs and headers
        else:
            if resp.status_code < 500:
                return _parse(resp)
            last = f"HTTP {resp.status_code}"
        if delay is None:
            break
        _ = attempt
        sleep(delay)
    raise IntegrationError("unavailable", f"{url.split('?')[0]}: {last}")


def _parse(resp: httpx.Response) -> tuple[int, Any]:
    is_json = "json" in resp.headers.get("content-type", "")
    if not is_json:
        if resp.status_code in (401, 403, 429):
            raise IntegrationError("blocked", f"HTTP {resp.status_code} with a non-API page")
        raise IntegrationError("bad_response", f"HTTP {resp.status_code}, not JSON")
    try:
        return resp.status_code, resp.json()
    except ValueError as exc:
        raise IntegrationError("bad_response", f"HTTP {resp.status_code}, invalid JSON") from exc


def parse_decimal(value: Any) -> Decimal | None:
    """A number from a platform's JSON, exactly (through its text, so 0.1 stays 0.1); None for a
    missing value, a boolean or anything that isn't a number."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None

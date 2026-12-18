"""Salad's public GPU demand monitor, and matching our card models to its GPU names.

The panel never signs in to Salad and never reads an account endpoint (salad.md: Salad's chef terms
forbid automated use of the site, and the owner chose to stay clear of it). The only call is this
public list, which needs no login and carries nothing about the owner: for each GPU class, how busy
Salad's network is (`utilizationPct`, which can pass 100) and what a chef earns an hour on it
(`earningRates`, USD). It is read at most once an hour (services/salad.py keeps the history).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

import httpx

from app.core.money import to_decimal
from app.integrations.base import IntegrationError, request_json

DEMAND_URL = "https://app-api.salad.com/api/v2/demand-monitor/gpu"
TIERS = ("low", "mid", "high")


@dataclass(frozen=True)
class GpuDemand:
    """One GPU class as the demand monitor lists it. Rates are USD an hour."""

    name: str
    display_name: str | None
    tier: str | None
    tier_name: str | None
    utilization_pct: Decimal | None
    variant_names: tuple[str, ...]
    ram_gb: int | None
    avg: Decimal | None
    top25: Decimal | None
    min: Decimal | None
    max: Decimal | None


def _number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str | Decimal):
        return None
    try:
        return to_decimal(value)  # a float through its shortest text: 0.1 stays 0.1
    except (TypeError, ValueError, ArithmeticError):
        return None


def _text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    return value.strip()[:limit] or None


def parse(payload: Any) -> list[GpuDemand]:
    """The GPUs of one reply, in its order. A row without a name is skipped; a name seen twice
    keeps its first row. Nothing is clamped here (utilization can pass 100)."""
    if not isinstance(payload, list):
        raise IntegrationError("bad_response", "Salad demand monitor: not a list")
    out: list[GpuDemand] = []
    seen: set[str] = set()
    for item in payload:
        if not isinstance(item, dict):
            continue
        name = _text(item.get("name"), 128)
        if name is None or name in seen:
            continue
        seen.add(name)
        rates = item.get("earningRates") if isinstance(item.get("earningRates"), dict) else {}
        specs = item.get("recommendedSpecs")
        ram = _number(specs.get("ramGb")) if isinstance(specs, dict) else None
        variants = item.get("variantNames") if isinstance(item.get("variantNames"), list) else []
        tier = _text(item.get("demandTier"), 16)
        out.append(GpuDemand(
            name=name,
            display_name=_text(item.get("displayName"), 128),
            tier=tier.lower() if tier else None,
            tier_name=_text(item.get("demandTierName"), 32),
            utilization_pct=_number(item.get("utilizationPct")),
            variant_names=tuple(v.strip()[:128] for v in variants
                                if isinstance(v, str) and v.strip()),
            ram_gb=int(ram) if ram is not None and 0 <= ram < 10**4 else None,
            avg=_number(rates.get("avgEarningRate")),
            top25=_number(rates.get("top25PctEarningRate")),
            min=_number(rates.get("minEarningRate")),
            max=_number(rates.get("maxEarningRate")),
        ))
    return out


def fetch(http: httpx.Client, sleep: Callable[[float], None] = time.sleep) -> list[GpuDemand]:
    """One request for the public list, never repeated here: a failure waits for the next hour. A
    list with no GPU in it is a failure too."""
    status, payload = request_json(http, "GET", DEMAND_URL, sleep=sleep, delays=(),
                                   headers={"Accept": "application/json"})
    if status in (401, 403, 429):
        raise IntegrationError("blocked", f"Salad demand monitor: HTTP {status}")
    if status != 200:
        raise IntegrationError("bad_response", f"Salad demand monitor: HTTP {status}")
    rows = parse(payload)
    if not rows:
        raise IntegrationError("bad_response", "Salad demand monitor: empty list")
    return rows


# ---------------------------------------------------------------- our card models vs Salad's names

_SERIES = {"rtx", "gtx", "rx", "arc", "titan", "quadro", "tesla"}
# Words after the number that make another card, not another edition of one.
_VARIANTS = {"ti", "super", "xt", "xtx", "laptop", "mobile"}
_MEMORY = re.compile(r"\b\d+\s*g(?:i?b)?\b")
_NUMBER = re.compile(r"([a-z]*)(\d{3,})")


def model_key(name: str | None) -> tuple[str | None, str, tuple[str, ...]] | None:
    """What makes a card model what it is, whoever made the board: (series, number, variants).
    "NVIDIA GeForce RTX 4070 Ti SUPER" -> ("rtx", "4070", ("super", "ti")), "RTX 3090" ->
    ("rtx", "3090", ()), "NVIDIA RTX A5000" -> ("rtx", "a5000", ()). The memory size is left out
    (Salad lists one class for a card's memory sizes). None when the name has no model number."""
    text = _MEMORY.sub(" ", (name or "").casefold())
    tokens = re.findall(r"[a-z]*\d+|[a-z]+", text)
    for i, token in enumerate(tokens):
        found = _NUMBER.fullmatch(token)
        if found is None:
            continue
        prefix, digits = found.groups()
        if prefix in _SERIES:  # "rtx3090" written as one word
            series, number = prefix, digits
        else:
            series = tokens[i - 1] if i and tokens[i - 1] in _SERIES else None
            number = token  # "a5000" stays itself: not an RTX 5000
        variants: list[str] = []
        for word in tokens[i + 1:]:
            if word not in _VARIANTS:
                break
            variants.append(word)
        return series, number, tuple(sorted(set(variants)))
    return None


def same_key(a: tuple[str | None, str, tuple[str, ...]] | None,
             b: tuple[str | None, str, tuple[str, ...]] | None) -> bool:
    if a is None or b is None or a[1:] != b[1:]:
        return False
    return not (a[0] and b[0] and a[0] != b[0])


class Named(Protocol):
    name: str
    display_name: str | None
    variant_names: Any


def match[T: Named](our_name: str | None, rows: Iterable[T]) -> T | None:
    """The Salad GPU class our card model is: one whose own name (or display name) is the same
    model, else one that lists it among its variants ("RTX 4070 SUPER" is paid as the 4070).
    Laptop GPUs and Ti/SUPER cards are other models. None when nothing fits."""
    ours = model_key(our_name)
    if ours is None:
        return None
    rows = list(rows)
    for row in rows:
        if any(same_key(ours, model_key(n)) for n in (row.name, row.display_name) if n):
            return row
    for row in rows:
        if any(same_key(ours, model_key(n)) for n in (row.variant_names or []) if n):
            return row
    return None

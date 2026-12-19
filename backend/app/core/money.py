"""Exact money arithmetic.

All amounts are `Decimal`. Floats are never used for money: values coming from JSON
should be parsed with `parse_float=Decimal`; if a float slips through, `to_decimal`
converts it via its shortest repr so 0.1 becomes Decimal("0.1"), not 0.1000000000000000055...

Rounding happens only for display or at the final allocation step, and always through
an explicit `RoundingPolicy`.
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping
from decimal import (
    ROUND_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Decimal,
    InvalidOperation,
    localcontext,
)
from enum import StrEnum

# Internal precision for intermediate results (ratios, per-hour rates...).
INTERNAL_PRECISION = 34
# Quantum of the base currency (USD cents) used when allocating real money.
USD_QUANTUM = Decimal("0.01")
# What a coin amount column holds (Numeric(38, 18)). Round to this before subtracting, or the stored
# parts can differ from the stored result in the last digit.
COIN_QUANTUM = Decimal("0.000000000000000001")
ZERO = Decimal(0)


class RoundingPolicy(StrEnum):
    HALF_UP = "half_up"  # 2.345 -> 2.35 (commercial rounding)
    HALF_EVEN = "half_even"  # 2.345 -> 2.34 (banker's rounding)
    DOWN = "down"  # truncate toward zero

    @property
    def decimal_mode(self) -> str:
        return {
            RoundingPolicy.HALF_UP: ROUND_HALF_UP,
            RoundingPolicy.HALF_EVEN: ROUND_HALF_EVEN,
            RoundingPolicy.DOWN: ROUND_DOWN,
        }[self]


def to_decimal(value: Decimal | int | float | str | None) -> Decimal:
    """Convert to Decimal without binary-float artefacts. Rejects NaN/Infinity."""
    if value is None:
        raise ValueError("amount is required")
    if isinstance(value, bool):
        raise TypeError("bool is not a valid amount")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, float):
        result = Decimal(repr(value))
    elif isinstance(value, str):
        try:
            result = Decimal(value.strip())
        except InvalidOperation as exc:
            raise ValueError(f"not a number: {value!r}") from exc
    else:
        raise TypeError(f"unsupported amount type: {type(value).__name__}")
    if not result.is_finite():
        raise ValueError(f"amount must be finite, got {value!r}")
    return result


def fixed(amount: Decimal) -> str:
    """Fixed-point string for traces and exports: Decimal("0E-8") -> "0.00000000"."""
    return format(to_decimal(amount), "f")


def quantize(amount: Decimal, quantum: Decimal = USD_QUANTUM,
             policy: RoundingPolicy = RoundingPolicy.HALF_UP) -> Decimal:
    """Round `amount` to `quantum` (e.g. 0.01) using `policy`."""
    return to_decimal(amount).quantize(quantum, rounding=policy.decimal_mode)


def cents(amount: Decimal | int | float | str) -> Decimal:
    """A USD amount to the cent, half-up (2.345 -> 2.35, -2.345 -> -2.35): the one rounding every
    page, invoice, PDF and export shows, so an amount never gets two different cents."""
    return quantize(amount, USD_QUANTUM, RoundingPolicy.HALF_UP)


def divide(numerator: Decimal, denominator: Decimal) -> Decimal:
    """High-precision division for ratios; raises on division by zero."""
    if to_decimal(denominator) == 0:
        raise ZeroDivisionError("division by zero")
    with localcontext() as ctx:
        ctx.prec = INTERNAL_PRECISION
        return to_decimal(numerator) / to_decimal(denominator)


def shares_from_weights[K: Hashable](weights: Mapping[K, Decimal]) -> dict[K, Decimal]:
    """Normalise non-negative weights into exact ratios that sum to 1.

    Used for "ownership by contribution": 600/900/1000 -> 0.24/0.36/0.40.
    """
    if not weights:
        raise ValueError("at least one weight is required")
    clean = {k: to_decimal(v) for k, v in weights.items()}
    if any(v < 0 for v in clean.values()):
        raise ValueError("weights must be non-negative")
    total = sum(clean.values(), ZERO)
    if total == 0:
        raise ValueError("weights must not all be zero")
    return {k: divide(v, total) for k, v in clean.items()}


def percentages_from_contributions[K: Hashable](
    contributions: Mapping[K, Decimal],
) -> dict[K, Decimal]:
    """Partner % = contribution / total contributions of that asset * 100 (exact)."""
    with localcontext() as ctx:
        ctx.prec = INTERNAL_PRECISION
        return {k: r * 100 for k, r in shares_from_weights(contributions).items()}


def allocate[K: Hashable](
    total: Decimal,
    weights: Mapping[K, Decimal],
    quantum: Decimal = USD_QUANTUM,
) -> dict[K, Decimal]:
    """Split `total` by `weights` so the parts sum to exactly `total`.

    Largest-remainder method at `quantum`: every part is first truncated toward zero to
    the quantum, then the leftover quanta go one by one to the parts with the largest
    truncated remainder (ties broken by the order of `weights`, so results are stable).

    `total` must already be a multiple of `quantum` (quantize it first with the
    configured policy); this keeps the rounding decision explicit and auditable.
    Negative totals (losses) are allocated symmetrically.
    """
    total = to_decimal(total)
    quantum = to_decimal(quantum)
    if quantum <= 0:
        raise ValueError("quantum must be positive")
    if total % quantum != 0:
        raise ValueError(f"total {total} is not a multiple of quantum {quantum}")
    ratios = shares_from_weights(weights)

    sign = -1 if total < 0 else 1
    magnitude = abs(total)
    units_total = int(magnitude / quantum)

    with localcontext() as ctx:
        ctx.prec = INTERNAL_PRECISION
        exact_units = {k: ratio * units_total for k, ratio in ratios.items()}
    floor_units = {k: int(u) for k, u in exact_units.items()}  # int() truncates toward 0
    leftover = units_total - sum(floor_units.values())

    order = list(ratios.keys())
    by_remainder = sorted(
        order,
        key=lambda k: (-(exact_units[k] - floor_units[k]), order.index(k)),
    )
    for k in by_remainder[:leftover]:
        floor_units[k] += 1

    return {k: sign * floor_units[k] * quantum for k in order}

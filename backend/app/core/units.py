"""Hashrate units, performance-vs-reference, and price-period normalisation.

Hashrate units are not universal: SHA-256 ASICs report TH/s, most GPU algorithms
MH/s or GH/s, Equihash reports Sol/s and Cuckoo-family graphs/s. Units are grouped by
dimension and only convertible within the same dimension.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from app.core.money import ZERO, divide, to_decimal

_SI = {"": 0, "K": 1, "M": 2, "G": 3, "T": 4, "P": 5, "E": 6}


class HashDimension(StrEnum):
    HASHES = "H/s"
    SOLUTIONS = "Sol/s"
    GRAPHS = "G/s"


@dataclass(frozen=True)
class HashUnit:
    symbol: str
    dimension: HashDimension
    factor: Decimal  # multiplier to the dimension's base unit


def _build_units() -> dict[str, HashUnit]:
    units: dict[str, HashUnit] = {}
    for prefix, power in _SI.items():
        f = Decimal(1000) ** power
        units[f"{prefix}H/s"] = HashUnit(f"{prefix}H/s", HashDimension.HASHES, f)
        units[f"{prefix}Sol/s"] = HashUnit(f"{prefix}Sol/s", HashDimension.SOLUTIONS, f)
        # Graph-rate unit is written "G/s" (graphs per second); prefixed forms like "KG/s"
        # are avoided because "G" is ambiguous with giga.
    units["G/s"] = HashUnit("G/s", HashDimension.GRAPHS, Decimal(1))
    return units


UNITS: dict[str, HashUnit] = _build_units()

# Typical display unit per algorithm. A device can override it; this is only a default so
# that an RTX card mining kawpow is not shown in TH/s.
ALGORITHM_DEFAULT_UNIT: dict[str, str] = {
    "sha256": "TH/s",
    "pearlhash": "TH/s",
    "scrypt": "GH/s",
    "kawpow": "MH/s",
    "etchash": "MH/s",
    "ethash": "MH/s",
    "autolykos2": "MH/s",
    "kheavyhash": "GH/s",
    "octopus": "MH/s",
    "blake3": "GH/s",
    "karlsenhash": "MH/s",
    "fishhash": "MH/s",
    "randomx": "KH/s",
    "equihash125_4": "Sol/s",
    "equihash144_5": "Sol/s",
    "cuckatoo32": "G/s",
}


def get_unit(symbol: str) -> HashUnit:
    try:
        return UNITS[symbol]
    except KeyError:
        raise ValueError(f"unknown hashrate unit: {symbol!r}") from None


def default_unit_for_algorithm(algorithm: str) -> str | None:
    return ALGORITHM_DEFAULT_UNIT.get(algorithm.strip().lower())


def convert_hashrate(value: Decimal, from_unit: str, to_unit: str) -> Decimal:
    src, dst = get_unit(from_unit), get_unit(to_unit)
    if src.dimension != dst.dimension:
        raise ValueError(f"cannot convert {from_unit} to {to_unit}: different dimensions")
    value = to_decimal(value)
    if value < 0:
        raise ValueError("hashrate cannot be negative")
    return divide(value * src.factor, dst.factor)


class PerformanceStatus(StrEnum):
    ABOVE = "above_reference"
    AT = "at_reference"
    BELOW = "below_reference"


@dataclass(frozen=True)
class Performance:
    reference: Decimal
    actual: Decimal
    unit: str
    difference: Decimal  # actual - reference, in `unit`
    percent_of_reference: Decimal  # exact; round for display
    status: PerformanceStatus


def compare_to_reference(
    reference: Decimal,
    reference_unit: str,
    actual: Decimal,
    actual_unit: str,
    tolerance_percent: Decimal = Decimal("0"),
) -> Performance:
    """Compare actual vs reference hashrate, expressed in the reference unit.

    130 TH/s reference, 120 TH/s actual -> difference -10, 92.307..%, BELOW.
    `tolerance_percent` treats small deviations as AT (e.g. 2 => ±2%).
    """
    reference = to_decimal(reference)
    if reference <= 0:
        raise ValueError("reference hashrate must be positive")
    actual_in_ref = convert_hashrate(actual, actual_unit, reference_unit)
    pct = divide(actual_in_ref * 100, reference)
    deviation = pct - 100
    tol = to_decimal(tolerance_percent)
    if abs(deviation) <= tol:
        status = PerformanceStatus.AT
    elif deviation > 0:
        status = PerformanceStatus.ABOVE
    else:
        status = PerformanceStatus.BELOW
    return Performance(
        reference=reference,
        actual=actual_in_ref,
        unit=reference_unit,
        difference=actual_in_ref - reference,
        percent_of_reference=pct,
        status=status,
    )


class PricePeriod(StrEnum):
    HOUR = "hour"
    DAY = "day"


_HOURS_IN = {PricePeriod.HOUR: Decimal(1), PricePeriod.DAY: Decimal(24)}


def price_per_hour(price: Decimal, period: PricePeriod) -> Decimal:
    """Normalise a price to per-hour. Clore.ai publishes prices **per day**."""
    price = to_decimal(price)
    if price < 0:
        raise ValueError("price cannot be negative")
    return divide(price, _HOURS_IN[PricePeriod(period)])


def revenue_for_hours(price: Decimal, period: PricePeriod, hours: Decimal) -> Decimal:
    hours = to_decimal(hours)
    if hours < 0:
        raise ValueError("hours cannot be negative")
    if hours == 0:
        return ZERO
    return price_per_hour(price, period) * hours

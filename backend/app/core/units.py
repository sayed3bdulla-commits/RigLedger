"""Hashrate units, performance-vs-reference, and price-period normalisation.

Hashrate units are not universal: SHA-256 ASICs report TH/s, most GPU algorithms
MH/s or GH/s, Equihash reports Sol/s and Cuckoo-family graphs/s. Units are grouped by
dimension and only convertible within the same dimension.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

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



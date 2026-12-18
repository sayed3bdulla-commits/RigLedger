"""Electricity: energy (kWh) and cost.

energy_kWh = power_kW * running_hours
cost       = energy_kWh * tariff_USD_per_kWh
"""

from __future__ import annotations

from decimal import Decimal

from app.core.money import to_decimal


def energy_kwh(power_watts: Decimal, hours: Decimal) -> Decimal:
    power_watts, hours = to_decimal(power_watts), to_decimal(hours)
    if power_watts < 0:
        raise ValueError("power cannot be negative")
    if hours < 0:
        raise ValueError("hours cannot be negative")
    return power_watts / 1000 * hours


def electricity_cost(kwh: Decimal, tariff_per_kwh: Decimal) -> Decimal:
    kwh, tariff = to_decimal(kwh), to_decimal(tariff_per_kwh)
    if kwh < 0:
        raise ValueError("energy cannot be negative")
    if tariff < 0:
        raise ValueError("tariff cannot be negative")
    return kwh * tariff

"""When a card is working, from the agent's readings: the rule the books (electricity and work
hours, accounting._busy_intervals), Salad's busy hours and the devices page share."""

from __future__ import annotations

from decimal import Decimal

from app.models import DeviceRate, TelemetryReading

BUSY_UTILIZATION = 50  # % GPU load: a miner holds a card near 100%, an idle card sits near 0
BUSY_WATTS = 100  # W, for a sample without a load figure
IDLE_FACTOR = Decimal("1.5")


def busy_threshold_watts(rate: DeviceRate | None) -> Decimal:
    """max(BUSY_WATTS, 1.5 x the machine's stated idle watts)."""
    idle = rate.power_w_idle if rate and rate.power_w_idle else 0
    return max(Decimal(BUSY_WATTS), Decimal(idle) * IDLE_FACTOR)


def is_busy(sample: TelemetryReading, watts_threshold: Decimal) -> bool:
    """Loaded at BUSY_UTILIZATION % or more; a sample with no load figure counts when its watts
    are above the threshold."""
    if sample.utilization_percent is not None:
        return sample.utilization_percent >= BUSY_UTILIZATION
    return sample.power_w is not None and Decimal(sample.power_w) > watts_threshold

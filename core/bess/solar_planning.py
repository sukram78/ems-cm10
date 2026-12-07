"""Export reserves for planning, independent of physical min SOC.

Each period carries (battery-export floor, solar-export floor), in stored kWh.
Zero means no extra restriction. These are candidate constraints, never
settings sent to an inverter. Passive solar storage always remains available.
"""

import numpy as np

from .dp_constants import POWER_TOLERANCE_KW
from .settings import BatterySettings

EXPORT_RESERVE_SOC_POINTS = 5.0


def battery_export_floor(battery: BatterySettings) -> float:
    """Leave five capacity points for household load, capped at max SOC."""
    return min(
        battery.max_soe_kwh,
        battery.min_soe_kwh + battery.total_capacity * EXPORT_RESERVE_SOC_POINTS / 100,
    )


def build_solar_reserves(
    solar: list[float],
    load: list[float],
    dates: list[str],
    battery: BatterySettings,
    dt: float,
    charge_limits: list[float] | None = None,
) -> list[tuple[float, float]]:
    """Keep five SOC points above min SOC for all battery export.

    Before price-driven solar export, accumulate 20% SOC. Export must also leave enough energy to reach max SOC with later solar.
    The refill budget discounts chargeable solar by five capacity points;
    house deficits between solar periods are budgeted at discharge efficiency.
    Day boundaries come from price timestamps, so tomorrow's sun cannot impose
    today's reserve and DST never needs a fixed 96-period assumption.
    """
    n = len(solar)
    if (
        len(load) != n
        or len(dates) != n
        or (charge_limits is not None and len(charge_limits) != n)
    ):
        raise ValueError("Solar reserve inputs must have matching horizons")
    export_floor = battery_export_floor(battery)
    result = [(export_floor, 0.0)] * n
    morning = min(
        battery.max_soe_kwh, max(battery.min_soe_kwh, battery.total_capacity * 0.20)
    )
    margin = battery.total_capacity * 0.05
    start = 0
    while start < n:
        end = start + 1
        while end < n and dates[end] == dates[start]:
            end += 1
        gains = []
        for t in range(start, end):
            limit = battery.max_charge_power_kw
            if charge_limits is not None:
                limit = min(limit, charge_limits[t])
            surplus = solar[t] - load[t]
            gains.append(
                min(max(0.0, surplus), limit * dt) * battery.efficiency_charge
                - max(0.0, -surplus) / battery.efficiency_discharge
                - battery.awake_power_w / 1000 * dt
            )
        sunny = [i for i, gain in enumerate(gains) if gain > 0]
        if sunny:
            first, last = sunny[0], sunny[-1]
            required = battery.max_soe_kwh + margin
            for i in range(last, first - 1, -1):
                if gains[i] > 0:
                    floor = max(morning, min(battery.max_soe_kwh, required))
                    result[start + i] = (export_floor, floor)
                required = max(battery.min_soe_kwh, required - gains[i])
        start = end
    return result


def solar_reserve_allows(
    soe: float | np.ndarray,
    next_soe: float | np.ndarray,
    power: float | np.ndarray,
    reserve: tuple[float, float] | None,
    *,
    bypass: bool = False,
    net_load_kw: float = 0.0,
) -> np.ndarray:
    """Shared scalar/vector candidate mask; never forces grid charging.

    Battery export must leave the first floor; load-following discharge may
    use it down to physical min SOC. The solar-export floor retains the
    existing surplus-storage policy. Neither floor forces charging.
    """
    if reserve is None:
        return np.asarray(True)
    battery_floor, export_floor = reserve
    power = np.asarray(power)
    next_soe = np.asarray(next_soe)
    exports_battery = power < -max(0.0, net_load_kw) - POWER_TOLERANCE_KW
    allowed = (~exports_battery | (next_soe >= battery_floor - 1e-9)) & (
        (power >= -POWER_TOLERANCE_KW) | (next_soe >= export_floor - 1e-9)
    )
    if bypass:
        allowed = allowed & (np.asarray(next_soe) >= export_floor - 1e-9)
    return np.asarray(allowed, dtype=bool)

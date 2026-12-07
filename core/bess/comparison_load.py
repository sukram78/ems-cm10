"""Reporting-only correction for Growatt GEN4's loss-inclusive load balance."""

import math
from dataclasses import replace

from .models import EnergyData


def with_auxiliary_comparison_load(
    energy: EnergyData,
    awake_power_w: float,
    awake_minutes: float,
    observed_minutes: int,
) -> EnergyData:
    """Subtract once from raw load; unknown minutes are not declared asleep.

    Minute module-count observations are an estimate of awake duration, not proof of
    a physical meter boundary. No inferred AC/DC efficiency loss is added.
    """
    if not math.isfinite(awake_power_w) or awake_power_w < 0:
        raise ValueError("awake_power_w must be finite and nonnegative")
    if not 0 <= awake_minutes <= observed_minutes <= 15:
        raise ValueError("Invalid awake observation coverage")
    if observed_minutes == 0:
        return energy
    deduction = min(
        max(0.0, energy.home_consumption), awake_power_w / 1000 * awake_minutes / 60
    )
    return replace(
        energy,
        comparison_home_consumption=max(0.0, energy.home_consumption - deduction),
        comparison_auxiliary_kwh=deduction,
        comparison_observed_minutes=observed_minutes,
        comparison_awake_minutes=awake_minutes,
        comparison_basis=(
            "estimated_growatt_auxiliary"
            if observed_minutes == 15
            else "partial_growatt_auxiliary"
        ),
    )

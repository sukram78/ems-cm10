"""Energy-preserving smoothing on one calendar day's quarter-hour grid."""

import math


def smooth_consumption_day(values: list[float]) -> list[float]:
    """Apply 15/20/30/20/15 weights, reflecting endpoints (also for DST days)."""
    if any(not math.isfinite(v) or v < 0 for v in values):
        raise ValueError("Consumption forecast must contain finite non-negative values")
    n = len(values)
    if n < 2:
        return list(values)

    def reflected(index: int) -> float:
        index %= 2 * n
        return values[index if index < n else 2 * n - index - 1]

    return [
        sum(
            weight * reflected(i + offset)
            for offset, weight in (
                (-2, 0.15),
                (-1, 0.20),
                (0, 0.30),
                (1, 0.20),
                (2, 0.15),
            )
        )
        for i in range(n)
    ]

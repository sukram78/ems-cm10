"""Rolling in-memory buffer of live power-sensor samples, per period.

Sampled every minute (`SensorCollector.sample_live_power`) and consumed once
at each period boundary (`SensorCollector.collect_energy_data`) for diagnostics and estimating awake duration,
without depending on InfluxDB.
"""

import math
from datetime import timedelta

from . import time_utils


class PowerSampleBuffer:
    """Averages Watt samples per period and converts to kWh on consume."""

    MAX_BUCKET_AGE_PERIODS = 2

    def __init__(self) -> None:
        self._samples: dict[int, dict[str, list[float]]] = {}
        self._activity: dict[int, dict[int, float]] = {}

    def record(
        self,
        period: int,
        readings: dict[str, float],
        minute: int | None = None,
        awake_fraction: float | None = None,
    ) -> None:
        """Append one poll's readings (Watts) into this period's bucket."""
        bucket = self._samples.setdefault(period, {})
        for flow_name, watts in readings.items():
            bucket.setdefault(flow_name, []).append(watts)
        if minute is not None and 0 <= minute < 15:
            if (
                awake_fraction is not None
                and math.isfinite(awake_fraction)
                and 0 <= awake_fraction <= 1
            ):
                self._activity.setdefault(period, {})[minute] = awake_fraction
            else:
                self._activity.get(period, {}).pop(minute, None)
        self._prune(period)

    def activity(self, period: int) -> tuple[float, int]:
        """Full-pack-equivalent awake minutes and covered minutes, before consume."""
        samples = self._activity.get(period, {})
        return sum(samples.values()), len(samples)

    def consume(self, period: int) -> dict[str, float] | None:
        """Average and convert this period's samples to kWh, then clear it.

        Returns None if no samples were recorded for this period.
        """
        self._activity.pop(period, None)
        bucket = self._samples.pop(period, None)
        if not bucket:
            return None
        # No `if values` guard: `record` appends on the same call that creates
        # the list, so a flow present in the bucket always has >=1 sample.
        return {
            flow_name: (sum(values) / len(values)) * 0.25 / 1000.0
            for flow_name, values in bucket.items()
        }

    def _prune(self, current_period: int) -> None:
        # Across midnight use yesterday's actual length (92, 96 or 100),
        # so samples expire correctly on both clock-change days.
        stale = [
            period
            for period in self._samples
            if (
                current_period - period
                if period <= current_period
                else current_period
                + time_utils.get_period_count(time_utils.today() - timedelta(days=1))
                - period
            )
            > self.MAX_BUCKET_AGE_PERIODS
        ]
        for period in stale:
            del self._samples[period]
            self._activity.pop(period, None)

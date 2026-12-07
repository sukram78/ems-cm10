"""Reconstruct per-period sensor history from Home Assistant's recorder.

Drop-in replacement for the historical-read half of ``influxdb_helper``: same
return contract (``{"status", "data": {period: {sensor_key: value}}}``), same
15-minute period model, but sourced from HA's built-in recorder via
``GET /api/history/period`` instead of an external InfluxDB instance.

Every HA install has the recorder (default 10-day retention), so there is no
"configured?" gate — callers degrade on an empty/error result exactly as they
did on an InfluxDB miss.

Two entry points, mirroring ``influxdb_helper``:

* ``get_sensor_data_batch`` — the last value of each cumulative counter (kWh
  totals, SOC) at every 15-minute boundary of a day.
* ``get_power_sensor_data_batch`` — the mean of an instantaneous power (W)
  sensor within each 15-minute period, converted to kWh.

Used by SensorCollector and consumption forecasting.
"""

import logging
import math
from datetime import date, datetime, timedelta, tzinfo
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from core.bess import time_utils

if TYPE_CHECKING:  # avoid a runtime import cycle once PR 2 wires this in
    from core.bess.ha_api_controller import HomeAssistantAPIController

_LOGGER = logging.getLogger(__name__)

_Series = dict[str, list[tuple[datetime, float]]]


# Instantaneous-power readings above this (W) are treated as sensor glitches
# and dropped — mirrors influxdb_helper's guard against the output_power
# 429496663.7 (uint overflow) spikes.
_MAX_PLAUSIBLE_WATTS = 100000

_PERIODS_PER_DAY = 96
_PERIOD_SECONDS = 900


def _day_bounds(target_date: date | datetime) -> tuple[datetime, datetime]:
    """Return (start, end) datetimes spanning target_date in the local tz."""
    local_tz = time_utils.TIMEZONE
    if isinstance(target_date, datetime):
        target_date = target_date.date()
    start = datetime.combine(target_date, datetime.min.time()).replace(tzinfo=local_tz)
    end = datetime.combine(target_date, datetime.max.time()).replace(tzinfo=local_tz)
    return start, end


def _parse_timestamp(entry: dict, local_tz: tzinfo) -> datetime | None:
    """Extract a timezone-aware local datetime from a history entry."""
    raw = entry.get("last_changed") or entry.get("last_updated")
    if not raw:
        return None
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=ZoneInfo("UTC"))
    return ts.astimezone(local_tz)


def _fetch_series(
    controller: "HomeAssistantAPIController",
    entity_ids: list[str],
    start: datetime,
    end: datetime,
    *,
    preserve_invalid: bool = False,
) -> _Series:
    """Fetch and normalise recorder history into per-entity (ts, value) series.

    Returns a dict keyed by full entity id (``sensor.x``). Each value is a
    time-sorted list of ``(local_datetime, float)`` samples. Non-numeric
    states are skipped for power samples; cumulative reads preserve them as
    NaN markers so an outage breaks carry-forward. HA prepends the state
    as of ``start`` to every entity's list, so a sparse counter that has not
    changed today still yields one sample.
    """
    local_tz = time_utils.TIMEZONE
    start_iso = start.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")
    end_iso = end.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")

    raw = controller.get_history_period(entity_ids, start_iso, end_iso)

    series: dict[str, list[tuple[datetime, float]]] = {}
    for entity_history in raw or []:
        if not entity_history:
            continue
        # With minimal_response only the first entry carries entity_id.
        entity_id = entity_history[0].get("entity_id")
        if not entity_id:
            continue
        samples: list[tuple[datetime, float]] = []
        for entry in entity_history:
            state = str(entry.get("state", "")).strip()
            try:
                value = float(state)
            except ValueError:
                value = float("nan")
            if not math.isfinite(value) and not preserve_invalid:
                continue
            ts = _parse_timestamp(entry, local_tz)
            if ts is None:
                continue
            samples.append((ts, value))
        samples.sort(key=lambda s: s[0].timestamp())
        series[entity_id] = samples
        if not samples or not any(math.isfinite(v) for _, v in samples):
            _LOGGER.warning(
                "Recorder entity %s: %d raw rows, %d parsed timestamps, no numeric history",
                entity_id, len(entity_history), len(samples),
            )
    missing = sorted(set(entity_ids) - set(series))
    if missing:
        _LOGGER.warning("Recorder response omitted requested entities: %s", missing)
    return series


def _load_series(
    controller: "HomeAssistantAPIController",
    names: list[str],
    target_date: date | datetime,
    *,
    preserve_invalid: bool = False,
) -> tuple[_Series, datetime] | dict:
    """Shared preamble for both batch entry points.

    Returns ``(series, day_start)`` on success, or a ready-to-return
    ``{"status": "error", "message": ...}`` dict for an empty sensor list, a
    fetch exception, or a window with no recorder data.
    """
    if not names:
        return {"status": "error", "message": "No sensors configured"}

    start, end = _day_bounds(target_date)
    entity_ids = [f"sensor.{name}" for name in names]

    try:
        series = _fetch_series(
            controller, entity_ids, start, end, preserve_invalid=preserve_invalid
        )
    except Exception as e:  # mirror influxdb_helper's catch-all
        _LOGGER.error("Recorder history fetch failed: %s", e)
        return {"status": "error", "message": f"Recorder history error: {e!s}"}

    if not any(series.values()):
        return {
            "status": "error",
            "message": f"No recorder history for {start.date().isoformat()}",
        }

    return series, start


def get_sensor_data_batch(
    controller: "HomeAssistantAPIController",
    sensors_list: list[str],
    target_date: date | datetime,
) -> dict:
    """Last value of each cumulative sensor at all 96 period boundaries.

    Args:
        controller: an HomeAssistantAPIController exposing ``get_history_period``.
        sensors_list: entity IDs without the ``sensor.`` prefix.
        target_date: date (or datetime) to fetch.

    Returns:
        ``{"status": "success", "data": {period_int: {"sensor.x": float}}}`` or
        ``{"status": "error", "message": str}``. Periods with no data are
        omitted.
    """
    loaded = _load_series(controller, sensors_list, target_date, preserve_invalid=True)
    if isinstance(loaded, dict):
        return loaded
    series, start = loaded

    period_data: dict[int, dict[str, float]] = {}
    # A response fetched early today cannot establish future boundary values.
    completed = max(
        0, int((time_utils.now().timestamp() - start.timestamp()) // _PERIOD_SECONDS)
    )
    for period in range(min(time_utils.get_period_count(start.date()), completed)):
        period_end = time_utils.elapsed_add(
            start, timedelta(seconds=(period + 1) * _PERIOD_SECONDS - 1)
        )
        bucket: dict[str, float] = {}
        for entity_id, samples in series.items():
            last_value = None
            for ts, value in samples:
                if ts.timestamp() <= period_end.timestamp():
                    last_value = value
                else:
                    break
            if last_value is not None and math.isfinite(last_value):
                bucket[entity_id] = last_value
        if bucket:
            period_data[period] = bucket

    _LOGGER.info(
        "Recorder batch: %d/%d periods populated for %s (%d sensors)",
        len(period_data),
        _PERIODS_PER_DAY,
        start.date().isoformat(),
        len(sensors_list),
    )
    return {"status": "success", "data": period_data}


def _completed_periods(start: datetime) -> int:
    return min(
        time_utils.get_period_count(start.date()),
        max(0, int((time_utils.now().timestamp() - start.timestamp()) // 900)),
    )


def get_awake_module_history(
    controller, entity_id: str, total: int, target_date
) -> dict:
    """Replay module state at minute starts, matching live observation units.

    Unknown/invalid states break carry-forward. No state before the first
    observation is invented. Returned tuples are equivalent awake minutes,
    covered minutes; they are estimates, not measured loss energy.
    """
    if not entity_id.startswith("sensor.") or total <= 0:
        return {}
    loaded = _load_series(
        controller,
        [entity_id.removeprefix("sensor.")],
        target_date,
        preserve_invalid=True,
    )
    if isinstance(loaded, dict):
        return {}
    series, start = loaded
    samples = series.get(entity_id, [])
    cursor = 0
    value = float("nan")
    result = {}
    for period in range(_completed_periods(start)):
        awake, covered = 0.0, 0
        for minute in range(15):
            stamp = start.timestamp() + period * 900 + minute * 60
            while cursor < len(samples) and samples[cursor][0].timestamp() <= stamp:
                value = samples[cursor][1]
                cursor += 1
            if math.isfinite(value) and value.is_integer() and 0 <= value <= total:
                awake += value / total
                covered += 1
        result[period] = (awake, covered)
    return result


def get_power_sensor_data_batch(
    controller: "HomeAssistantAPIController",
    power_sensors: list[str],
    target_date: date | datetime,
) -> dict:
    """Integrate recorder states over elapsed time; expose only complete quarters.

    A state remains valid until the next state. Invalid values interrupt coverage.
    Partial energy is never scaled up to represent an unobserved full quarter.
    """
    loaded = _load_series(controller, power_sensors, target_date, preserve_invalid=True)
    if isinstance(loaded, dict):
        return loaded
    series, start = loaded
    count = _completed_periods(start)
    origin = start.timestamp()
    end = origin + count * 900
    period_data, coverage = {}, {}
    for entity_id, samples in series.items():
        energies = [0.0] * count
        seconds = [0.0] * count
        for idx, (stamp, value) in enumerate(samples):
            left = max(origin, stamp.timestamp())
            right = min(
                end, samples[idx + 1][0].timestamp() if idx + 1 < len(samples) else end
            )
            if not math.isfinite(value) or abs(value) > _MAX_PLAUSIBLE_WATTS:
                continue
            while left < right:
                period = int((left - origin) // 900)
                stop = min(right, origin + (period + 1) * 900)
                duration = stop - left
                energies[period] += value * duration / 3600000
                seconds[period] += duration
                left = stop
        for period in range(count):
            coverage.setdefault(period, {})[entity_id] = seconds[period]
            if seconds[period] >= 900 - 1e-6:
                period_data.setdefault(period, {})[entity_id] = energies[period]
    return {"status": "success", "data": period_data, "coverage_seconds": coverage}

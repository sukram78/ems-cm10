"""CM10 forecast cache and automatic shading correction, independent of HA."""

import json
import math
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HALF_HOUR = 1800
HISTORY_DAYS = 14
MAX_FORECAST_AGE = timedelta(hours=36)
DEFAULT_CACHE = Path("/data/solcast/state.json")
LOCAL_TZ = ZoneInfo(os.environ.get("TZ", "Europe/Stockholm"))


class SolarForecastUnavailable(ValueError):
    pass


def read_state(path):
    try:
        with Path(path).open(encoding="utf-8") as stream:
            data = json.load(stream)
        if data.get("schema") == 1:
            return data
    except (OSError, ValueError, AttributeError):
        pass
    return {"schema": 1}


def save_state(path, data):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(data, stream, allow_nan=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError("Solcast timestamp lacks an offset")
    return int(dt.timestamp())


def half_hours(day, tz=LOCAL_TZ):
    start = int(datetime.combine(day, time.min, tz).timestamp())
    end = int(datetime.combine(day + timedelta(days=1), time.min, tz).timestamp())
    return range(start, end, HALF_HOUR)


def standard_interval(period, tz):
    local = datetime.fromtimestamp(period, tz)
    dst_half_hours = int(local.dst().total_seconds() // HALF_HOUR)
    return max(0, local.hour * 2 + local.minute // 30 - dst_half_hours)


@dataclass(frozen=True)
class Dampening:
    factors: list[float]
    reference_kwh: list[float]
    trained_intervals: int

    def factor(self, interval, forecast_kw):
        base = self.factors[interval]
        reference = self.reference_kwh[interval]
        if base == 1 or reference <= 0 or forecast_kw <= 0:
            return base
        # A low forecast relative to a sunny half-hour implies more diffuse light.
        adjusted = round(base + (1 - base) * max(0, math.log(reference / (forecast_kw / 2))), 3)
        return 1.0 if adjusted >= 0.95 else adjusted


def fit_dampening(estimated_kw, measured_kwh, today, tz=LOCAL_TZ):
    """Solcast HA v4.5.2 default peak model and logarithmic adjustment.

    Model description: github.com/BJReplay/ha-solcast-solar#automated-dampening
    The historical estimates are mean kW. The measured counter deltas are kWh.
    """
    lower = half_hours(today - timedelta(days=HISTORY_DAYS), tz).start
    upper = half_hours(today, tz).start
    candidates = [[] for _ in range(48)]
    limited = {
        standard_interval(int(period), tz)
        for period, (_, curtailed) in measured_kwh.items()
        if lower <= int(period) < upper and curtailed
    }
    for period, expected in estimated_kw.items():
        instant = int(period)
        if lower <= instant < upper:
            actual, _ = measured_kwh.get(period, (None, False))
            candidates[standard_interval(instant, tz)].append((expected / 2, actual))
    reference = [round(max((expected for expected, _ in rows), default=0), 3) for rows in candidates]
    factors = [1.0] * 48
    trained = 0
    for interval, rows in enumerate(candidates):
        peak = reference[interval]
        if peak == 0 or interval in limited:
            continue
        generation = [
            round(actual, 3) for expected, actual in rows
            if expected > 0.9 * peak and actual is not None and actual > 0
        ]
        if len(generation) >= 2:
            trained += 1
            ratio = max(generation) / peak
            if ratio < 0.95:
                factors[interval] = round(ratio, 3)
    return Dampening(factors, reference, trained)


@dataclass(frozen=True)
class ForecastDay:
    quarterly_kwh: list[float]
    total_kwh: float
    peak_kw: float
    complete: bool


class DirectSolcast:
    def __init__(self, path=DEFAULT_CACHE, tz=LOCAL_TZ):
        self.path = Path(path)
        self.tz = tz

    def _forecast_day(self, day, now, data, model):
        series = data.get("forecast_kw", {})
        try:
            updated = datetime.fromisoformat(data["forecast_updated_at"])
            if not timedelta(minutes=-2) <= now - updated <= MAX_FORECAST_AGE:
                raise ValueError("expired")
        except (KeyError, ValueError, TypeError) as exc:
            raise SolarForecastUnavailable("Solcast-prognosen saknas eller är för gammal") from exc
        missing_after = int(now.timestamp()) // HALF_HOUR * HALF_HOUR
        corrected = []
        complete = True
        for instant in half_hours(day, self.tz):
            power = series.get(str(instant))
            if not isinstance(power, (int, float)) or not math.isfinite(power) or power < 0:
                complete = False
                if instant >= missing_after:
                    raise SolarForecastUnavailable(f"Solcast-prognosen är ofullständig för {day}")
                power = 0
            factor = model.factor(standard_interval(instant, self.tz), power)
            corrected.append(round(power * factor, 4))

        # Keep the existing EMS hourly shape while retaining the actual
        # half-hour peak for battery-saver decisions.
        quarterly = []
        for first, second in zip(corrected[::2], corrected[1::2], strict=True):
            quarterly.extend([(first + second) / 8] * 4)
        return ForecastDay(quarterly, sum(corrected) / 2, max(corrected), complete)

    def _model(self, data, now):
        return fit_dampening(data.get("estimated_kw", {}), data.get("measured_kwh", {}),
                             now.astimezone(self.tz).date(), self.tz)

    def day(self, day, now=None):
        now = now or datetime.now(UTC)
        data = read_state(self.path)
        return self._forecast_day(day, now, data, self._model(data, now))

    def status(self, now=None):
        now = now or datetime.now(UTC)
        data = read_state(self.path)
        model = self._model(data, now)
        today = now.astimezone(self.tz).date()
        days = {}
        for offset in range(2):
            day = today + timedelta(days=offset)
            try:
                forecast = self._forecast_day(day, now, data, model)
                days[day.isoformat()] = {"status": "ok", "complete": forecast.complete,
                                         "total_kwh": round(forecast.total_kwh, 4),
                                         "peak_kw": forecast.peak_kw}
            except SolarForecastUnavailable as exc:
                days[day.isoformat()] = {"status": "unavailable", "error": str(exc)}
        return {
            "source": "solcast_direct", "ha_dependency": False, "dates": days,
            "forecast_origin": data.get("forecast_origin"),
            "forecast_updated_at": data.get("forecast_updated_at"),
            "estimated_updated_at": data.get("estimated_updated_at"),
            "measurement_updated_at": data.get("measurement_updated_at"),
            "forecast_error": data.get("forecast_error"),
            "estimated_error": data.get("estimated_error"),
            "trained_intervals": model.trained_intervals,
            "dampened_intervals": sum(factor < 1 for factor in model.factors),
        }

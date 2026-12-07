"""Collect Growatt solar production and keep the direct Solcast cache current."""

import argparse
import json
import logging
import math
import re
import signal
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event

import requests

from cm10.direct_solcast import (
    DEFAULT_CACHE, HALF_HOUR, LOCAL_TZ, half_hours, read_state, save_state, timestamp,
)
from cm10.rs485_snapshot import SnapshotReader, TelemetryUnavailable

LOGGER = logging.getLogger(__name__)
API = "https://api.solcast.com.au/rooftop_sites"
FORECAST_HOURS_UTC = (4, 6, 8, 10, 12, 14, 16, 18, 20)
REQUEST_LIMIT = 10


class SolcastRequestError(ValueError):
    def __init__(self, message, rate_limited=False):
        super().__init__(message)
        self.rate_limited = rate_limited


def parse_response(payload, kind):
    rows = payload[kind]
    if not isinstance(rows, list) or not rows:
        raise ValueError("Solcast returnerade inga mätperioder")
    series = {}
    for row in rows:
        instant = timestamp(row["period_end"]) - HALF_HOUR
        power = row["pv_estimate"]
        if (row["period"] != "PT30M" or instant % HALF_HOUR or str(instant) in series
                or type(power) not in (int, float) or not math.isfinite(power) or power < 0):
            raise ValueError("Ogiltig halvtimme i Solcast-svaret")
        series[str(instant)] = round(power, 4)
    return series


def download(config, kind):
    site = config["site"]
    key = config["api_key"]
    if not re.fullmatch(r"[a-zA-Z0-9-]{6,80}", site) or not key or any(c.isspace() for c in key):
        raise SolcastRequestError("Solcast-anslutningen är inte korrekt konfigurerad")
    hours = 72 if kind == "forecasts" else 168
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(
                f"{API}/{site}/{kind}", params={"format": "json", "hours": hours},
                headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
                timeout=(4, 10), allow_redirects=False, stream=True,
            ) as response:
                if response.status_code != 200:
                    raise SolcastRequestError(f"Solcast svarade HTTP {response.status_code}",
                                              response.status_code == 429)
                data = bytearray()
                for chunk in response.iter_content(65536):
                    data.extend(chunk)
                    if len(data) > 1_000_000:
                        raise SolcastRequestError("För stort Solcast-svar")
        return parse_response(json.loads(data), kind)
    except requests.RequestException as exc:
        raise SolcastRequestError("Anslutningen till Solcast misslyckades") from exc
    except (ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, SolcastRequestError):
            raise
        raise SolcastRequestError("Solcast-svaret kunde inte läsas") from exc


class ProductionMeter:
    """Use counter deltas only when both half-hour boundaries were observed."""

    def __init__(self):
        self.previous = None
        self.boundary = None
        self.limited_since = None
        self.limited = False

    def observe(self, snapshot):
        instant = datetime.fromisoformat(snapshot["timestamp"]).timestamp()
        counter = snapshot["extended"]["values"]["lifetime_solar_energy"]
        maximum = snapshot["extended"]["values"]["growatt_export_limit_value"] * 1000
        export = snapshot["values"]["export_power"]
        bucket = int(instant) // HALF_HOUR * HALF_HOUR
        previous = self.previous
        if previous is not None and instant <= previous[0]:
            return None

        self.previous = instant, counter
        if previous is not None and (instant - previous[0] > 45 or counter < previous[1]):
            self.boundary = None
            self.limited_since = None
        if maximum < 1:
            self.limited = True
        at_cap = maximum >= 1 and export >= max(1, maximum - 100)
        if at_cap and self.limited_since is None:
            self.limited_since = instant
        if not at_cap:
            self.limited_since = None
        if self.limited_since is not None and instant - self.limited_since >= 300:
            self.limited = True

        if instant - bucket > 25 or (self.boundary and self.boundary[0] == bucket):
            return None
        boundary, limited = self.boundary, self.limited
        self.boundary = bucket, counter
        self.limited = maximum < 1 or (self.limited_since is not None and instant - self.limited_since >= 300)
        if boundary and boundary[0] == bucket - HALF_HOUR:
            return boundary[0], [round(counter - boundary[1], 3), limited]
        return None


def choose_request(usage, state, now):
    """Reserve one actuals request and keep a hard ceiling across restarts."""
    if usage.get("blocked") or usage.get("forecast", 0) + usage.get("actual", 0) >= REQUEST_LIMIT:
        return None
    last_actual = usage.get("last_actual")
    if (now.minute >= 10 or now.hour > 0) and usage.get("actual", 0) == 0:
        return "estimated_actuals"
    if (state.get("estimated_error") and last_actual
            and now >= datetime.fromisoformat(last_actual) + timedelta(hours=2)
            and usage.get("actual", 0) < 3):
        return "estimated_actuals"

    slot = sum(hour <= now.hour for hour in FORECAST_HOURS_UTC)
    if usage.get("forecast", 0) >= 9:
        return None
    if not state.get("forecast_updated_at") and usage.get("forecast", 0) == 0:
        return "forecasts"
    if slot > usage.get("forecast_slot", 0):
        return "forecasts"
    return None


def update_source(path, state, config, now, fetch=download):
    key = now.date().isoformat()
    usage = state.get("usage", {})
    if usage.get("day") != key:
        usage = state["usage"] = {"day": key}
    kind = choose_request(usage, state, now)
    if kind is None:
        return
    forecast = kind == "forecasts"
    group = "forecast" if forecast else "estimated"
    counter = "forecast" if forecast else "actual"
    usage[counter] = usage.get(counter, 0) + 1
    if forecast:
        usage["forecast_slot"] = sum(hour <= now.hour for hour in FORECAST_HOURS_UTC)
    else:
        usage["last_actual"] = now.isoformat()
    save_state(path, state)
    try:
        series = fetch(config, kind)
        if forecast:
            next_day = now.astimezone(LOCAL_TZ).date() + timedelta(days=1)
            if any(str(period) not in series for period in half_hours(next_day)):
                raise SolcastRequestError("Solcast levererade en ofullständig prognos för imorgon")
        target = state.setdefault(f"{group}_kw", {})
        target.update(series)
        state[f"{group}_updated_at"] = now.isoformat()
        if forecast:
            state["forecast_origin"] = "solcast_api"
        state.pop(f"{group}_error", None)
        LOGGER.info("Solcast %s uppdaterad (%d halvtimmar)", kind, len(series))
    except SolcastRequestError as exc:
        usage["blocked"] = exc.rate_limited
        state[f"{group}_error"] = str(exc)
        LOGGER.warning("%s: %s", kind, exc)
    prune(state, now)
    save_state(path, state)


def prune(state, now):
    today = now.astimezone(LOCAL_TZ).date()
    for key, days in (("forecast_kw", 1), ("estimated_kw", 16), ("measured_kwh", 16)):
        cutoff = half_hours(today - timedelta(days=days)).start
        if key in state:
            state[key] = {period: value for period, value in state[key].items() if int(period) >= cutoff}


def run(path, config, snapshot_path):
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    state = read_state(path)
    reader = SnapshotReader(snapshot_path)
    meter = ProductionMeter()
    while not stop.is_set():
        now = datetime.now(UTC)
        try:
            row = meter.observe(reader.read_extended())
        except (TelemetryUnavailable, KeyError):
            row = None
        if row:
            instant, data = row
            state.setdefault("measured_kwh", {})[str(instant)] = data
            state["measurement_updated_at"] = now.isoformat()
            prune(state, now)
            save_state(path, state)
        update_source(path, state, config, now)
        stop.wait(5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path, default=Path("/run/rs485/current.json"))
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    logging.basicConfig(level=logging.INFO)
    run(args.cache, config, args.snapshot)

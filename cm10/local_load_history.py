"""Archive existing RS485 power snapshots locally, without opening the UART."""

import argparse
import logging
import math
import signal
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event

from cm10.extended_profile import decode_extended
from cm10.rs485_snapshot import SnapshotReader, TelemetryUnavailable
from cm10.soc_filter import require_filtered_soc

MAX_GAP_SECONDS = 15
DEFAULT_DATABASE = Path("/data/load-forecast/local-load.sqlite3")
ENERGY_KEYS = ("lifetime_solar_energy", "lifetime_load_consumption", "lifetime_import_from_grid",
               "lifetime_export_to_grid", "lifetime_battery_charged", "lifetime_battery_discharged",
               "battery_soc")
MAX_COUNTER_AGE = 75  # One archived minute plus ordinary polling jitter.


def open_history(path):
    db = sqlite3.connect(path, timeout=5)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("""CREATE TABLE IF NOT EXISTS samples(
        ts REAL PRIMARY KEY, boot TEXT NOT NULL,
        load_w REAL, charge_w REAL, discharge_w REAL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS energy_samples(
        minute INTEGER PRIMARY KEY, ts REAL NOT NULL, boot TEXT NOT NULL,
        pv_kwh REAL NOT NULL, load_kwh REAL NOT NULL, import_kwh REAL NOT NULL,
        export_kwh REAL NOT NULL, charged_kwh REAL NOT NULL, discharged_kwh REAL NOT NULL,
        soc REAL, awake_modules INTEGER)""")
    db.commit()
    return db


def energy_sample(snapshot, stamp):
    """Keep actual meter readings, with nullable SOC or module observations."""
    if snapshot.get("schema") != 2 or snapshot.get("function_codes") != [3, 4]:
        return None
    try:
        extended = decode_extended(
            {int(k): v for k, v in snapshot["inputs"].items()},
            {int(k): v for k, v in snapshot["holding"].items()},
        )["values"]
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    try:
        soc = require_filtered_soc(snapshot)
    except ValueError:
        soc = None
    return (int(stamp) // 60, stamp, snapshot["boot_id"], extended["lifetime_solar_energy"],
            extended["lifetime_load_consumption"], extended["lifetime_import_from_grid"],
            extended["lifetime_export_to_grid"], extended["lifetime_battery_charged"],
            extended["lifetime_battery_discharged"], soc, extended["battery_awake_modules"])


def awake_activity(start, module_total, path=DEFAULT_DATABASE):
    """Return full-pack-equivalent awake minutes and actual coverage."""
    minute = int(start.timestamp()) // 60
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)) as db:
            total, count = db.execute(
                """SELECT SUM(awake_modules), COUNT(*) FROM energy_samples
                   WHERE minute >= ? AND minute < ? AND awake_modules BETWEEN 0 AND ?""",
                (minute, minute + 15, module_total),
            ).fetchone()
    except sqlite3.Error:
        return 0.0, 0
    return (total / module_total, count) if count else (0.0, 0)


def counter_readings_before(boundary, path=DEFAULT_DATABASE):
    """Return a recent sample before a quarter boundary, or no measurement."""
    end = boundary.timestamp()
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)) as db:
            row = db.execute(
                """SELECT pv_kwh, load_kwh, import_kwh, export_kwh, charged_kwh, discharged_kwh, soc
                   FROM energy_samples
                   WHERE minute BETWEEN ? AND ? AND ts >= ? AND ts < ?
                   ORDER BY minute DESC LIMIT 1""",
                (int(end - MAX_COUNTER_AGE) // 60, int(end) // 60, end - MAX_COUNTER_AGE, end),
            ).fetchone()
    except sqlite3.Error:
        return None
    if not row or any(value is None or not math.isfinite(value) or value < 0 for value in row):
        return None
    return dict(zip(ENERGY_KEYS, row, strict=True))


def integrate_day(samples, day, now, awake_power_w):
    """Use bounded step integration and publish only fully observed quarters."""
    from core.bess import time_utils

    start = time_utils.period_start(day, 0).timestamp()
    count = min(time_utils.get_period_count(day), max(0, int((now.timestamp() - start) // 900)))
    end = start + count * 900
    energy = [[0.0, 0.0, 0.0] for _ in range(count)]
    coverage = [0.0] * count
    previous = None
    for sample in samples:
        if previous is not None:
            left, boot, *watts = previous
            right = sample[0]
            if (0 < right - left <= MAX_GAP_SECONDS and boot == sample[1]
                    and all(value is not None and math.isfinite(value) and 0 <= value <= 1_000_000
                            for value in [*watts, *sample[2:]])):
                left, right = max(start, left), min(end, right)
                while left < right:
                    period = int((left - start) // 900)
                    stop = min(right, start + (period + 1) * 900)
                    duration = stop - left
                    for index, value in enumerate(watts):
                        energy[period][index] += value * duration / 3600000
                    coverage[period] += duration
                    left = stop
        previous = sample
    records = []
    for period, seconds in enumerate(coverage):
        if seconds >= 900 - 1e-6:
            raw, charged, discharged = energy[period]
            own = min(awake_power_w / 4000, charged + discharged)
            records.append((int(start + period * 900), max(0.0, raw - own), raw, 1))
    return records


def import_local_load(db, path, now, awake_power_w):
    from core.bess import time_utils

    if not path.exists():
        return []
    refreshed = []
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)) as source:
        today = now.astimezone(time_utils.TIMEZONE).date()
        first_sample = source.execute("SELECT MIN(ts) FROM samples").fetchone()[0]
        if first_sample is None:
            return []
        first_day = datetime.fromtimestamp(first_sample, time_utils.TIMEZONE).date()
        last_import = db.execute(
            "SELECT MAX(ts) FROM load_origin WHERE source='cm10_rs485'").fetchone()[0]
        if last_import is not None:
            first_day = max(first_day, datetime.fromtimestamp(
                last_import, time_utils.TIMEZONE).date() - timedelta(days=1))
        for offset in range((today - first_day).days + 1):
            day = first_day + timedelta(days=offset)
            start = time_utils.period_start(day, 0).timestamp()
            end = time_utils.period_start(day, time_utils.get_period_count(day)).timestamp()
            samples = source.execute(
                "SELECT * FROM samples WHERE ts BETWEEN ? AND ? ORDER BY ts",
                (start - MAX_GAP_SECONDS, min(end + MAX_GAP_SECONDS, now.timestamp())),
            )
            records = integrate_day(samples, day, now, awake_power_w)
            if records:
                db.executemany("INSERT OR REPLACE INTO load VALUES(?,?,?,?)", records)
                db.executemany("INSERT OR REPLACE INTO load_origin VALUES(?, 'cm10_rs485')",
                               [(row[0],) for row in records])
                db.commit()
            refreshed.append(dict(date=str(day), quarters=len(records), source="cm10_rs485"))
    return refreshed


def run(snapshot_path, database_path):
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    reader = SnapshotReader(snapshot_path)
    db = open_history(database_path)
    pending = {}
    pending_energy = {}
    last_flush = time.monotonic()
    last_prune_day = None
    previous_error = False

    def flush():
        nonlocal last_flush, last_prune_day
        if pending:
            with db:
                db.executemany("INSERT OR REPLACE INTO samples VALUES(?,?,?,?,?)", pending.values())
                db.executemany("INSERT OR REPLACE INTO energy_samples VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                               pending_energy.values())
                day = datetime.now(timezone.utc).date()
                if day != last_prune_day:
                    cutoff = time.time() - 90 * 86400
                    db.execute("DELETE FROM samples WHERE ts < ?", (cutoff,))
                    db.execute("DELETE FROM energy_samples WHERE minute < ?", (int(cutoff) // 60,))
                    last_prune_day = day
            pending.clear()
            pending_energy.clear()
        last_flush = time.monotonic()

    try:
        while not stop.is_set():
            try:
                snapshot = reader.read()
                stamp = datetime.fromisoformat(snapshot["timestamp"]).timestamp()
                values = snapshot["values"]
                pending[stamp] = (stamp, snapshot["boot_id"], values["local_load_power"],
                                  values["battery_charge_power"], values["battery_discharge_power"])
                meter = energy_sample(snapshot, stamp)
                if meter is not None:
                    pending_energy[meter[0]] = meter
                previous_error = False
            except TelemetryUnavailable:
                stamp = time.time()
                pending[stamp] = (stamp, reader.boot_id, None, None, None)
                if not previous_error:
                    logging.warning("RS485 history has a measurement gap")
                previous_error = True
            if time.monotonic() - last_flush >= 60:
                flush()
            stop.wait(5)
    finally:
        flush()
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=Path("/run/rs485/current.json"))
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    args = parser.parse_args()
    run(args.snapshot, args.database)

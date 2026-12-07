"""Freshness-checked atomic telemetry, independent of serial/HA dependencies."""

import json
import math
import time
from pathlib import Path

UNITS = {"battery_soc": "%", "pv_power": "W", "import_power": "W", "export_power": "W",
         "local_load_power": "W", "battery_charge_power": "W", "battery_discharge_power": "W"}
# SOC has a separate provenance/last-positive filter; never use its raw zero directly.
DIRECT_KEYS = frozenset(UNITS) - {"battery_soc"}


def decode_measurements(pv, grid, soc, battery):
    def watts(words, offset):
        return round(((words[offset] << 16) | words[offset + 1]) * 0.1, 1)
    return {"battery_soc": soc[0], "pv_power": watts(pv, 0),
            "import_power": watts(grid, 0), "export_power": watts(grid, 2),
            "local_load_power": watts(grid, 4), "battery_discharge_power": watts(battery, 0),
            "battery_charge_power": watts(battery, 2)}


class TelemetryUnavailable(ValueError):
    pass


def current_boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


class SnapshotReader:
    def __init__(self, path, *, max_age=15, clock=time.monotonic, boot_id=None):
        self.path = Path(path)
        self.max_age = max_age
        self.clock = clock
        self.boot_id = boot_id if boot_id is not None else current_boot_id()

    def read(self):
        try:
            data = json.loads(self.path.read_text())
            if not isinstance(data,dict):
                raise TelemetryUnavailable('RS485 telemetry must be an object')
            if data.get("schema") not in (1, 2) or data.get("profile") != "growatt_gen4_dn1":
                raise TelemetryUnavailable("Unrecognized RS485 telemetry profile")
            if data.get("boot_id") != self.boot_id:
                raise TelemetryUnavailable("RS485 snapshot is from a previous boot")
            age = self.clock() - float(data["monotonic_s"])
            if not math.isfinite(age) or age < 0 or age > self.max_age:
                raise TelemetryUnavailable("RS485 telemetry is stale")
            if data.get("status") != "ok":
                detail=str(data.get('error','communication error'))[:240]
                raise TelemetryUnavailable('RS485 data unavailable: '+detail)
            values = data["values"]
            for key in UNITS:
                value = values[key]
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise TelemetryUnavailable("Invalid RS485 numeric data")
                ceiling = 100 if key == "battery_soc" else 1_000_000
                if not 0 <= value <= ceiling:
                    raise TelemetryUnavailable("RS485 numeric data outside plausible range")
            if data.get("function_codes") not in ([4], [3, 4]) or data.get("read_only") is not True:
                raise TelemetryUnavailable("Unexpected RS485 acquisition mode")
            return dict(data, age_s=round(age, 3))
        except (OSError, KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, TelemetryUnavailable):
                raise
            raise TelemetryUnavailable("RS485 telemetry missing or invalid") from exc

    def read_extended(self):
        from cm10.extended_profile import decode_extended
        data = self.read()
        try:
            if data['schema'] != 2 or data['function_codes'] != [3, 4]:
                raise ValueError('Extended telemetry not available')
            # Re-decode raw words; never trust precomputed states in a damaged file.
            data['extended'] = decode_extended(
                {int(k):v for k,v in data['inputs'].items()},
                {int(k):v for k,v in data['holding'].items()})
            return data
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise TelemetryUnavailable('Extended RS485 telemetry missing or invalid') from exc

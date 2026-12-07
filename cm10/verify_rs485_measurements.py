"""Read a verified RS485 snapshot, optionally comparing it with configured HA sensors."""

import argparse
import json
from pathlib import Path
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener

from cm10.rs485_snapshot import SnapshotReader
from cm10.soc_filter import require_filtered_soc


def measurements(snapshot):
    values = snapshot["values"]
    try:
        soc = require_filtered_soc(snapshot)
    except ValueError:
        soc = None
    return {
        "firmware": snapshot["extended"]["firmware"],
        "soc_pct": soc,
        "raw_soc_pct": values["battery_soc"],
        "pv_w": values["pv_power"],
        "import_w": values["import_power"],
        "export_w": values["export_power"],
        "load_w": values["local_load_power"],
    }


def compare_ha(samples, url, token, entities):
    opener = build_opener(ProxyHandler({}))
    for sample in samples:
        entity = entities.get(sample["name"])
        if not entity:
            continue
        request = Request(f"{url.rstrip('/')}/api/states/{quote(entity, safe='')}",
                          headers={"Authorization": f"Bearer {token}"})
        try:
            with opener.open(request, timeout=5) as response:
                state = json.load(response)
            sample.update(ha_value=state.get("state"),
                          ha_unit=state.get("attributes", {}).get("unit_of_measurement"),
                          ha_last_updated=state.get("last_updated"))
        except (OSError, ValueError) as exc:
            sample["ha_error"] = type(exc).__name__


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=Path("/run/cm10-rs485-telemetry/current.json"))
    parser.add_argument("--ha-url")
    parser.add_argument("--token-file", type=Path)
    parser.add_argument("--ha-entities", type=Path, help="JSON mapping of measurement names to HA entities")
    args = parser.parse_args()
    ha_options = (args.ha_url, args.token_file, args.ha_entities)
    if any(ha_options) and not all(ha_options):
        parser.error("HA comparison requires --ha-url, --token-file and --ha-entities")

    snapshot = SnapshotReader(args.snapshot).read_extended()
    samples = [{"name": name, "value": value} for name, value in measurements(snapshot).items()]
    if args.ha_entities:
        compare_ha(samples, args.ha_url, args.token_file.read_text().strip(),
                   json.loads(args.ha_entities.read_text()))
    print(json.dumps({"timestamp": snapshot["timestamp"], "read_only": True, "samples": samples},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()

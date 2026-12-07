from datetime import date, datetime, timezone

import pytest

from cm10.extended_profile import BMS_AWAKE_MODULES_REGISTER, decode_awake_modules
from cm10.local_load_history import awake_activity, energy_sample, integrate_day, import_local_load, open_history
from cm10.load_forecast_runner import open_db
from cm10.soc_filter import SocFilter
from cm10.tests.test_rtu_commands import raw_profile
from core.bess import time_utils


def samples_for(day, quarters=2):
    start = time_utils.period_start(day, 0).timestamp()
    return [(start + second, "boot", 1000.0, 100.0, 0.0)
            for second in range(0, quarters * 900 + 1, 5)]


def test_complete_quarters_preserve_energy_and_auxiliary_correction():
    day = date(2026, 11, 26)
    samples = samples_for(day)
    now = datetime.fromtimestamp(samples[-1][0], timezone.utc)
    records = integrate_day(samples, day, now, 45)
    assert len(records) == 2
    assert records[0][1:] == pytest.approx((0.23875, 0.25, 1))


def test_gap_invalid_sample_and_reboot_are_not_filled():
    day = date(2026, 11, 26)
    samples = samples_for(day)
    now = datetime.fromtimestamp(samples[-1][0], timezone.utc)
    start = samples[0][0]
    gap = [row for row in samples if not start + 100 < row[0] < start + 200]
    assert len(integrate_day(gap, day, now, 45)) == 1
    invalid = samples.copy()
    invalid[20] = (invalid[20][0], "boot", None, None, None)
    assert len(integrate_day(invalid, day, now, 45)) == 1
    reboot = [row if index < 20 else (row[0], "new-boot", *row[2:])
              for index, row in enumerate(samples)]
    assert len(integrate_day(reboot, day, now, 45)) == 1


def test_partial_start_and_incomplete_current_quarter_are_excluded():
    day = date(2026, 11, 26)
    samples = samples_for(day)
    now = datetime.fromtimestamp(samples[250][0], timezone.utc)
    assert integrate_day(samples[1:251], day, now, 45) == []


@pytest.mark.parametrize("day,quarters", [(date(2026, 3, 29), 92), (date(2026, 10, 25), 100)])
def test_day_length_and_energy_follow_real_elapsed_time(day, quarters):
    samples = samples_for(day, quarters)
    now = datetime.fromtimestamp(samples[-1][0], timezone.utc)
    records = integrate_day(samples, day, now, 0)
    assert len(records) == quarters
    assert sum(row[2] for row in records) == pytest.approx(quarters * 0.25)


def test_import_is_persistent_idempotent_and_marks_source(tmp_path):
    day = date(2026, 11, 26)
    samples = samples_for(day)
    source_path = tmp_path / "local.sqlite3"
    source = open_history(source_path)
    with source:
        source.executemany("INSERT OR REPLACE INTO samples VALUES(?,?,?,?,?)", samples)
    source.close()
    pilot_path = tmp_path / "pilot.sqlite3"
    pilot = open_db(pilot_path)
    now = datetime.fromtimestamp(samples[-1][0], timezone.utc)
    for _ in range(2):
        import_local_load(pilot, source_path, now, 45)
    assert pilot.execute("SELECT COUNT(*) FROM load").fetchone()[0] == 2
    assert pilot.execute("SELECT DISTINCT source FROM load_origin").fetchall() == [("cm10_rs485",)]
    pilot.close()
    resumed = open_db(pilot_path)
    assert resumed.execute("SELECT COUNT(*) FROM load").fetchone()[0] == 2
    resumed.close()


@pytest.mark.parametrize(("word", "expected"), [(0, 0), (50, 1), (300, 6), (0xffff, None), (None, None)])
def test_growatt_module_word(word, expected):
    assert decode_awake_modules(word) == expected


def test_energy_history_records_counters_filtered_soc_and_awake_coverage(tmp_path):
    start = datetime(2026, 12, 7, 18, tzinfo=timezone.utc)
    snapshot = raw_profile()
    snapshot.update(schema=2, function_codes=[3, 4], boot_id="boot", values={"battery_soc": 0})
    filter_ = SocFilter(tmp_path / "soc.json")
    filter_.observe(37)
    snapshot["soc_filter"] = filter_.observe(0)
    snapshot["inputs"][BMS_AWAKE_MODULES_REGISTER] = 150
    active = energy_sample(snapshot, start.timestamp())
    assert active[4:] == (140, 120, 130, 160, 150, 37, 3)
    snapshot["inputs"][BMS_AWAKE_MODULES_REGISTER] = 0
    idle = energy_sample(snapshot, start.timestamp() + 60)
    snapshot["inputs"].pop(BMS_AWAKE_MODULES_REGISTER)
    snapshot["soc_filter"] = {}
    unknown = energy_sample(snapshot, start.timestamp() + 120)
    assert unknown[-2:] == (None, None)

    path = tmp_path / "local.sqlite3"
    db = open_history(path)
    with db:
        db.executemany("INSERT INTO energy_samples VALUES(?,?,?,?,?,?,?,?,?,?,?)", [active, idle, unknown])
    db.close()
    assert awake_activity(start, 6, path) == (0.5, 2)

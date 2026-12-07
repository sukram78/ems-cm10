import json
import time
from unittest.mock import patch

import pytest

from cm10.rs485_snapshot import SnapshotReader, TelemetryUnavailable, UNITS, decode_measurements
from cm10.shadow_io import ShadowHomeAssistantController
from core.bess.ha_api_controller import HomeAssistantAPIController
from core.bess.settings_store import SettingsStore
from cm10.soc_filter import SocFilter
from cm10.tests.test_rtu_commands import raw_profile
from core.bess.sensor_collector import read_awake_modules
from core.bess.settings import BatterySettings


def snapshot():
    return {"schema": 1, "profile": "growatt_gen4_dn1", "boot_id": "this-boot",
            "monotonic_s": 100, "timestamp": "2026-11-07T19:00:00+00:00", "sequence": 1,
            "status": "ok", "read_only": True, "function_codes": [4],
            "values": {key: 0 for key in UNITS}}


def setup_reader(tmp_path, data=None, now=101):
    path = tmp_path / "current.json"
    path.write_text(json.dumps(data if data is not None else snapshot()))
    return SnapshotReader(path, clock=lambda: now, boot_id="this-boot")


def controller_with(reader, monkeypatch):
    monkeypatch.delenv("BESS_RS485_SNAPSHOT", raising=False)
    store = SettingsStore()
    store.data = {"inverter": {"platform": "solax_modbus_growatt_min"},
                  "sensors": {"pv_power": "sensor.pv", "import_power": "sensor.import",
                              "battery_soc": "sensor.filtered_soc"}}
    controller = ShadowHomeAssistantController("http://not-contacted", "unused", settings_store=store)
    controller._rs485_reader = reader
    return controller


def test_decode_word_order_and_scale():
    assert decode_measurements([1, 0], [0, 12, 0, 34, 0, 11950], [17], [0, 11800, 0, 0]) == {
        "pv_power": 6553.6, "import_power": 1.2, "export_power": 3.4,
        "local_load_power": 1195.0, "battery_soc": 17,
        "battery_discharge_power": 1180.0, "battery_charge_power": 0.0}


@pytest.mark.parametrize("change", ["old", "future", "boot", "error", "nan", "missing", "write"])
def test_unusable_data_never_becomes_fresh_measurements(tmp_path, change):
    data = snapshot()
    if change == "old": data["monotonic_s"] = 80
    if change == "future": data["monotonic_s"] = 200
    if change == "boot": data["boot_id"] = "previous-boot"
    if change == "error": data["status"] = "error"
    if change == "nan": data["values"]["import_power"] = float("nan")
    if change == "missing": del data["values"]["import_power"]
    if change == "write": data["function_codes"] = [4, 6]
    with pytest.raises(TelemetryUnavailable):
        setup_reader(tmp_path, data).read()


def test_live_power_and_held_soc_use_rs485_without_any_ha_request(tmp_path, monkeypatch):
    data = snapshot()
    data["values"]["pv_power"] = 1234.5
    soc=SocFilter(tmp_path/'soc.json')
    soc.observe(17)
    data['soc_filter']=soc.observe(0)
    reader = setup_reader(tmp_path, data)
    controller = controller_with(reader, monkeypatch)
    with patch.object(HomeAssistantAPIController, "_api_request", return_value={"state": "17.0"}) as ha:
        assert controller.get_pv_power() == 1234.5
        ha.assert_not_called()
        assert controller.get_battery_soc() == 17.0
        ha.assert_not_called()
    assert controller.inverter_telemetry_status()["raw_soc_comparison"] == 0
    assert controller.inverter_telemetry_status()["soc_source"] == "cm10_filtered"
    assert controller.inverter_telemetry_status()["soc_status"] == "held"

@pytest.mark.parametrize('failure',['no_last_valid','expired','stale','bad_profile'])
def test_soc_failures_never_fall_back_to_ha_or_zero(tmp_path,monkeypatch,failure):
    data=snapshot()
    model=SocFilter(tmp_path/'soc.json')
    if failure!='no_last_valid':model.observe(62)
    data['soc_filter']=model.observe(0)
    if failure=='expired':data['soc_filter']['last_valid_unix']=time.time()-90000
    reader=setup_reader(tmp_path,data,now=116 if failure=='stale' else 101)
    controller=controller_with(reader,monkeypatch)
    if failure=='bad_profile':controller._settings_store.data['inverter']['platform']='solis_modbus'
    with patch.object(HomeAssistantAPIController,'_api_request',return_value={'state':'99'}) as ha:
        assert controller.get_battery_soc() is None
        ha.assert_not_called()


def test_stale_power_is_unavailable_and_does_not_fall_back_to_ha(tmp_path, monkeypatch):
    controller = controller_with(setup_reader(tmp_path, now=116), monkeypatch)
    with patch.object(HomeAssistantAPIController, "_api_request") as ha:
        assert controller.get_import_power() is None
        ha.assert_not_called()
    assert controller.inverter_telemetry_status()["status"] == "unavailable"


def test_profile_switch_cannot_reinterpret_live_data(tmp_path, monkeypatch):
    controller = controller_with(setup_reader(tmp_path), monkeypatch)
    controller._settings_store.data["inverter"]["platform"] = "solis_modbus"
    with patch.object(HomeAssistantAPIController, "_api_request") as ha:
        assert controller.get_pv_power() is None
        ha.assert_not_called()


@pytest.mark.parametrize(("word", "count"), [(0, 0), (300, 6), (350, None), (None, None)])
def test_awake_modules_are_local_and_invalid_is_not_sleep(tmp_path, monkeypatch, word, count):
    data = snapshot() | raw_profile()
    data.update(schema=2, function_codes=[3, 4])
    if word is not None:
        data["inputs"][4078] = word
    controller = controller_with(setup_reader(tmp_path, data), monkeypatch)
    with patch.object(HomeAssistantAPIController, "_api_request", side_effect=AssertionError("unexpected HA call")):
        assert read_awake_modules(controller, BatterySettings()) == count

from datetime import datetime, timedelta, timezone
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from cm10.local_load_history import counter_readings_before, open_history
from cm10.load_forecast_runner import publish_learning
from cm10.load_forecast_status import read_status
from cm10.shadow_io import CM10LocalController, configure_local_settings
from core.bess import time_utils
from core.bess.battery_system_manager import BatterySystemManager
from core.bess.exceptions import HistoricalDataUnavailableError
from core.bess.sensor_collector import SensorCollector
from core.bess.settings import BatterySettings
from core.bess.settings_store import SettingsStore


def store_for_cm10():
    store = SettingsStore()
    store.data = {"inverter": {"platform": "solax_modbus_growatt_min", "control_mode": "tou",
                               "device_id": "old"},
                  "sensors": {"shared": {"solar_forecast_today": "sensor.old"}},
                  "energy_provider": {"provider": "nordpool_official",
                                      "nordpool_official": {"config_entry_id": "old"}},
                  "home": {"currency": "SEK"}}
    return store


def test_standalone_omits_ha_transport_and_maps_only_local_measurements():
    with patch("core.bess.ha_api_controller.requests.Session") as http, \
            patch("core.bess.ha_api_controller.websocket.create_connection") as ws:
        controller = CM10LocalController(settings_store=store_for_cm10())
        assert controller.availability is controller.session is controller.token is None
        assert "solar_forecast_today" not in controller.sensors
        assert controller.sensors["battery_soc"] == "sensor.cm10_battery_soc"
        assert controller._api_request("get", "/api/config") is None
        assert controller.get_entity_state_raw("sensor.old") is None
        with pytest.raises(RuntimeError, match="transport is disabled"):
            controller._ws_query([{"type": "config/entity_registry/list"}])
        http.assert_not_called()
        ws.assert_not_called()


def test_configuration_replaces_ha_bindings_idempotently(monkeypatch):
    store = store_for_cm10()
    saves = []

    def save(data):
        saves.append(data)
        store.data = data

    monkeypatch.setattr(store, "save_all", save)
    configure_local_settings(store)
    configure_local_settings(store)
    assert len(saves) == 1
    assert store.get_active_sensors() == CM10LocalController(settings_store=store).sensors
    assert store.get_section("energy_provider") == {"provider": "nordpool_official"}
    assert "device_id" not in store.get_section("inverter")
    assert store.get_section("home")["currency"] == "SEK"


def insert_sample(db, when, *, grid, soc=50):
    stamp = when.timestamp()
    with db:
        db.execute("INSERT INTO energy_samples VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (int(stamp)//60, stamp, "boot", 40, 100, grid, 50, 25, 30, soc, 0))


def test_counter_lookup_is_bounded_and_never_uses_a_future_sample(tmp_path):
    p = tmp_path / "meters.sqlite3"
    db = open_history(p)
    boundary = datetime(2026, 12, 8, 0, tzinfo=timezone.utc)
    insert_sample(db, boundary - timedelta(seconds=76), grid=2)
    insert_sample(db, boundary, grid=3)
    assert counter_readings_before(boundary, p) is None
    insert_sample(db, boundary - timedelta(seconds=5), grid=2.2)
    assert counter_readings_before(boundary, p)["lifetime_import_from_grid"] == 2.2
    db.close()


def test_backfill_at_midnight_uses_only_local_counters(tmp_path, monkeypatch):
    p = tmp_path / "meters.sqlite3"
    db = open_history(p)
    day = datetime(2026, 12, 8, tzinfo=time_utils.TIMEZONE)
    insert_sample(db, day - timedelta(seconds=3), grid=100)
    insert_sample(db, day + timedelta(minutes=14, seconds=55), grid=100.4)
    db.close()
    monkeypatch.setattr(time_utils, "now", lambda: day + timedelta(minutes=22))
    monkeypatch.setattr("cm10.local_load_history.counter_readings_before",
                        lambda end: counter_readings_before(end, p))
    monkeypatch.setattr("cm10.local_load_history.awake_activity", lambda *_: (0.0, 0))
    controller = CM10LocalController(settings_store=store_for_cm10())
    collector = SensorCollector(controller, BatterySettings())
    with patch.object(controller, "get_history_period", side_effect=AssertionError("unexpected HA history")):
        actual = collector.collect_energy_data(0)
        assert actual.grid_imported == pytest.approx(0.4)
        assert actual.home_consumption == pytest.approx(0.4)
        monkeypatch.setattr(time_utils, "now", lambda: day + timedelta(minutes=47))
        with pytest.raises(HistoricalDataUnavailableError):
            collector.collect_energy_data(2)


def test_learning_status_can_be_refreshed_and_leaves_valid_forecast_intact(tmp_path):
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    path = tmp_path / "latest.json"
    assert read_status(path, now=now)["status"] == "collecting"
    publish_learning(tmp_path, now, "More history required", 0, now)
    later = now + timedelta(hours=4)
    assert read_status(path, now=later, active=True)["control_enabled"] is False
    publish_learning(tmp_path, later, "More history required", 1, now)
    assert read_status(path, now=later, active=True)["baseline_days"] == 1
    existing = '{"schema": 1, "status": "active", "generated_at": "' + later.isoformat() + '"}'
    path.write_text(existing)
    with pytest.raises(ValueError, match="More history required"):
        publish_learning(tmp_path, later, "More history required", 1, now)
    assert path.read_text() == existing


def test_initial_history_uses_load_first_without_optimizing_or_signalling_failure():
    system = object.__new__(BatterySystemManager)
    system._schedule_update_lock = Lock()
    system._inverter_controller = object()
    system._current_schedule = None
    indicator = Mock()
    system._controller = SimpleNamespace(standalone=True, cm10_transport=True, status_indicator=indicator,
                                         is_load_forecast_learning=lambda: True)
    system._handle_special_cases = Mock()
    system._update_energy_data = Mock()
    system._get_price_data = Mock()
    system._apply_self_consumption = Mock(side_effect=lambda _: setattr(system, "_self_consumption_applied", True))

    assert system.update_battery_schedule(3) is False
    system._update_energy_data.assert_called_once_with(3, True, False)
    system._get_price_data.assert_not_called()
    system._apply_self_consumption.assert_called_once_with(3)
    indicator.observe_schedule.assert_called_once_with(time_utils.today(), True)

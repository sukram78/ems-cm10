"""Power estimates remain diagnostic; cumulative counters own accounting."""

import logging
from datetime import date, datetime
from unittest.mock import MagicMock, patch

import pytest

from core.bess import time_utils
from core.bess.sensor_collector import SensorCollector
from core.bess.settings import BatterySettings


def _entity_map():
    return {
        "lifetime_battery_charged": "battery_charged_entity",
        "lifetime_battery_discharged": "battery_discharged_entity",
        "lifetime_solar_energy": "solar_entity",
        "lifetime_import_from_grid": "import_entity",
        "lifetime_export_to_grid": "export_entity",
        "battery_soc": "soc_entity",
        "pv_power": "pv_power_entity",
        "local_load_power": "load_power_entity",
        "import_power": "import_power_entity",
        "export_power": "export_power_entity",
        "battery_charge_power": "charge_power_entity",
        "battery_discharge_power": "discharge_power_entity",
    }


def _make_runtime_collector():
    entity_map = _entity_map()
    ha = MagicMock()
    ha.resolve_sensor_for_influxdb.side_effect = lambda key: entity_map.get(key)
    ha._resolve_entity_id.return_value = ("soc_entity", None)
    ha.get_battery_charged_lifetime.return_value = 100.0
    ha.get_battery_discharged_lifetime.return_value = 50.0
    ha.get_solar_production_lifetime.return_value = 200.0
    ha.get_grid_import_lifetime.return_value = 300.0
    ha.get_grid_export_lifetime.return_value = 10.0
    ha.get_battery_soc.return_value = 45.0

    battery_settings = BatterySettings(total_capacity=30.0)
    collector = SensorCollector(ha, battery_settings)
    collector._last_readings = {
        "battery_charged_entity": 100.0,
        "battery_discharged_entity": 50.0,
        "solar_entity": 200.0,
        "import_entity": 300.0,
        "export_entity": 10.0,
        "soc_entity": 45.0,
    }
    collector._last_readings_period = (date(2026, 7, 25), 9)
    return collector


class TestRuntimeGapFillFromBuffer:
    def test_gap_fills_zero_discharge_from_the_live_power_buffer(self):
        collector = _make_runtime_collector()
        # Several small samples averaging to a discharge estimate under the
        # counter's 0.1 kWh resolution ceiling - physically consistent with
        # the counter delta having read exactly zero for this period.
        collector._power_sample_buffer.record(10, {"battery_discharged": 200.0})
        collector._power_sample_buffer.record(10, {"battery_discharged": 300.0})
        collector._power_sample_buffer.record(10, {"battery_discharged": 250.0})

        with patch(
            "core.bess.sensor_collector.time_utils", wraps=time_utils
        ) as mock_time_utils:
            mock_time_utils.now.return_value = datetime(
                2026, 7, 25, 2, 45, tzinfo=time_utils.TIMEZONE
            )  # current_period = 11
            mock_time_utils.today.return_value = date(2026, 7, 25)

            energy_data = collector.collect_energy_data(10)

        # mean(200, 300, 250) = 250W * 0.25h / 1000 = 0.0625 kWh
        assert energy_data.battery_discharged == 0
        assert energy_data.power_estimates["battery_discharged"] == 0.0625

    def test_gap_fill_estimate_is_clamped_to_the_counter_resolution_ceiling(self):
        collector = _make_runtime_collector()
        # A single 1400W sample raw-averages to 0.35 kWh, well above the
        # 0.1 kWh the zero counter delta already proved was the ceiling for
        # this period's true energy - the estimate must be clamped, not
        # written through as-is.
        collector._power_sample_buffer.record(10, {"battery_discharged": 1400.0})

        with patch(
            "core.bess.sensor_collector.time_utils", wraps=time_utils
        ) as mock_time_utils:
            mock_time_utils.now.return_value = datetime(
                2026, 7, 25, 2, 45, tzinfo=time_utils.TIMEZONE
            )
            mock_time_utils.today.return_value = date(2026, 7, 25)

            energy_data = collector.collect_energy_data(10)

        assert energy_data.battery_discharged == 0
        assert energy_data.power_estimates["battery_discharged"] > 0

    def test_stays_zero_when_buffer_is_empty(self):
        collector = _make_runtime_collector()
        # No buffer.record() call for period 10 - buffer empty.

        with patch(
            "core.bess.sensor_collector.time_utils", wraps=time_utils
        ) as mock_time_utils:
            mock_time_utils.now.return_value = datetime(
                2026, 7, 25, 2, 45, tzinfo=time_utils.TIMEZONE
            )
            mock_time_utils.today.return_value = date(2026, 7, 25)

            energy_data = collector.collect_energy_data(10)

        assert energy_data.battery_discharged == 0.0

    def test_nonzero_counter_delta_wins_over_buffer_and_logs_debug_comparison(
        self, caplog
    ):
        collector = _make_runtime_collector()
        # Give the current live reading a real nonzero discharge delta.
        collector.ha_controller.get_battery_discharged_lifetime.return_value = 55.0
        collector._power_sample_buffer.record(10, {"battery_discharged": 1000.0})

        with (
            patch(
                "core.bess.sensor_collector.time_utils", wraps=time_utils
            ) as mock_time_utils,
            caplog.at_level(logging.DEBUG, logger="core.bess.sensor_collector"),
        ):
            mock_time_utils.now.return_value = datetime(
                2026, 7, 25, 2, 45, tzinfo=time_utils.TIMEZONE
            )
            mock_time_utils.today.return_value = date(2026, 7, 25)

            energy_data = collector.collect_energy_data(10)

        # Counter delta (55 - 50 = 5 kWh) wins, not the buffer's 0.25 kWh estimate.
        assert energy_data.battery_discharged == 5.0
        assert any("diagnostic only" in record.message for record in caplog.records)

    def test_buffer_is_always_cleared_after_collect_energy_data(self):
        collector = _make_runtime_collector()
        collector._power_sample_buffer.record(10, {"battery_discharged": 1400.0})

        with patch(
            "core.bess.sensor_collector.time_utils", wraps=time_utils
        ) as mock_time_utils:
            mock_time_utils.now.return_value = datetime(
                2026, 7, 25, 2, 45, tzinfo=time_utils.TIMEZONE
            )
            mock_time_utils.today.return_value = date(2026, 7, 25)

            collector.collect_energy_data(10)

        assert collector._power_sample_buffer.consume(10) is None


def test_three_quarters_never_exceed_total_counter_delta():
    collector = _make_runtime_collector()
    readings = [300.0, 300.0, 300.1]
    collected = []
    for i, reading in enumerate(readings):
        collector.ha_controller.get_grid_import_lifetime.return_value = reading
        collector._power_sample_buffer.record(10 + i, {"grid_imported": 160.0})
        with patch("core.bess.sensor_collector.time_utils", wraps=time_utils) as clock:
            clock.now.return_value = time_utils.period_start(date(2026, 7, 25), 11 + i)
            clock.today.return_value = date(2026, 7, 25)
            collected.append(collector.collect_energy_data(10 + i).grid_imported)
    import pytest

    assert sum(collected) == pytest.approx(0.1)


def test_live_sampling_works_when_only_shared_signed_sensors_are_available():
    collector = _make_runtime_collector()
    collector.power_sensors = {}
    collector.power_sensor_flow_map = {"import_power": "import_from_grid"}
    collector.ha_controller.get_import_power.return_value = 160
    with patch(
        "core.bess.sensor_collector.time_utils.now",
        return_value=time_utils.period_start(date(2026, 7, 25), 10),
    ):
        collector.sample_live_power()
    values = collector._power_sample_buffer.consume(10)
    assert values is not None
    assert values["import_from_grid"] == 0.04


def test_collector_applies_comparison_only_correction_for_enabled_meter_path():
    import pytest
    from core.bess.models import EconomicData

    collector = _make_runtime_collector()
    collector.comparison_auxiliary_in_load = True
    collector.ha_controller.get_grid_import_lifetime.return_value = 301
    collector.ha_controller.get_battery_discharged_lifetime.return_value = 50.1
    for minute in range(15):
        collector._power_sample_buffer.record(
            10,
            {"battery_charged": 0, "battery_discharged": 300},
            minute=minute,
            awake_fraction=1,
        )
    with patch("core.bess.sensor_collector.time_utils", wraps=time_utils) as clock:
        clock.now.return_value = time_utils.period_start(date(2026, 7, 25), 11)
        clock.today.return_value = date(2026, 7, 25)
        result = collector.collect_energy_data(10)
    economic = EconomicData.from_energy_data(result, 2, 0)
    assert result.home_consumption == pytest.approx(1.1)
    assert result.comparison_home_consumption == pytest.approx(1.025)
    assert result.comparison_auxiliary_kwh == pytest.approx(0.075)
    assert economic.grid_only_cost == pytest.approx(2.05)
    assert economic.grid_cost == 2
    assert result.comparison_observed_minutes == 15


def test_awake_modules_are_authoritative_even_with_zero_battery_power():
    collector = _make_runtime_collector()
    collector.comparison_auxiliary_in_load = True
    collector.power_sensor_flow_map = {}
    collector.battery_settings.awake_modules_entity = "sensor.growatt_awake_modules"
    collector.ha_controller.get_entity_state_raw.return_value = {"state": "6"}
    with patch(
        "core.bess.sensor_collector.time_utils.now",
        return_value=time_utils.period_start(date(2026, 7, 25), 10),
    ):
        collector.sample_live_power()
    assert collector._power_sample_buffer.activity(10) == (1, 1)
    collector.ha_controller.get_entity_state_raw.assert_called_once_with(
        "sensor.growatt_awake_modules"
    )


def test_off_and_unknown_module_status_are_distinct_without_power_fallback():
    collector = _make_runtime_collector()
    collector.comparison_auxiliary_in_load = True
    collector.battery_settings.awake_modules_entity = "sensor.growatt_awake_modules"
    collector.power_sensor_flow_map = {"battery_discharge_power": "battery_discharged"}
    collector.ha_controller.get_battery_discharge_power.return_value = 300
    with patch(
        "core.bess.sensor_collector.time_utils.now",
        return_value=time_utils.period_start(date(2026, 7, 25), 10),
    ):
        collector.ha_controller.get_entity_state_raw.return_value = {"state": "0"}
        collector.sample_live_power()
        assert collector._power_sample_buffer.activity(10) == (0, 1)
        for value in ("unavailable", "unknown", "nan", "7", "-1", "0.5"):
            collector.ha_controller.get_entity_state_raw.return_value = {"state": value}
            collector.sample_live_power()
            assert collector._power_sample_buffer.activity(10) == (0, 0)


def test_missing_awake_entity_has_no_ha_lookup():
    collector = _make_runtime_collector()
    collector.comparison_auxiliary_in_load = True
    collector.power_sensor_flow_map = {}
    collector.battery_settings.awake_modules_entity = ""
    with patch(
        "core.bess.sensor_collector.time_utils.now",
        return_value=time_utils.period_start(date(2026, 7, 25), 10),
    ):
        collector.sample_live_power()
    assert collector._power_sample_buffer.activity(10) == (0, 0)
    collector.ha_controller.get_entity_state_raw.assert_not_called()


def test_skipped_quarters_use_recorder_instead_of_accumulated_live_delta():
    collector = _make_runtime_collector()
    old = dict(collector._last_readings)
    end = dict(old, battery_discharged_entity=51.2)
    start = dict(old, battery_discharged_entity=51.0)
    with (
        patch(
            "core.bess.sensor_collector.time_utils.now",
            return_value=datetime(2026, 7, 25, 3, 15, tzinfo=time_utils.TIMEZONE),
        ),
        patch.object(
            collector, "_get_period_readings", side_effect=[end, start]
        ) as read,
        patch.object(collector, "_get_period_readings_from_live_sensors") as live,
    ):
        energy = collector.collect_energy_data(12)
    assert energy.battery_discharged == pytest.approx(0.2)
    live.assert_not_called()
    assert [call.args[0] for call in read.call_args_list] == [12, 11]

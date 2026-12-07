from dataclasses import replace

import pytest

from core.bess.comparison_load import with_auxiliary_comparison_load
from core.bess.models import EconomicData, EnergyData
from core.bess.power_sample_buffer import PowerSampleBuffer


def energy():
    return EnergyData(
        solar_production=0,
        home_consumption=1.075,
        battery_charged=0,
        battery_discharged=0.075,
        grid_imported=1,
        grid_exported=0,
        battery_soe_start=10,
        battery_soe_end=9.925,
    )


def test_ten_awake_hours_remove_three_kwh_and_six_currency_units():
    raw = energy()
    corrected = with_auxiliary_comparison_load(raw, 300, 15, 15)
    assert corrected.comparison_home_consumption == pytest.approx(1)
    assert corrected.comparison_auxiliary_kwh * 40 == pytest.approx(3)
    old = EconomicData.from_energy_data(raw, 2, 1)
    new = EconomicData.from_energy_data(corrected, 2, 1)
    assert (old.grid_only_cost - new.grid_only_cost) * 40 == pytest.approx(6)
    assert new.grid_cost == old.grid_cost == 2
    assert corrected.home_consumption == raw.home_consumption
    assert corrected.battery_discharged == raw.battery_discharged


def test_correction_is_idempotent_and_does_not_touch_planner_auxiliary():
    raw = replace(energy(), battery_auxiliary_consumption=0.075)
    first = with_auxiliary_comparison_load(raw, 300, 15, 15)
    assert with_auxiliary_comparison_load(first, 300, 15, 15) == first
    assert first.battery_auxiliary_consumption == 0.075


def test_zero_activity_high_soc_does_not_imply_awake():
    result = with_auxiliary_comparison_load(energy(), 300, 0, 15)
    assert result.comparison_auxiliary_kwh == 0
    assert result.comparison_home_consumption == 1.075


def test_missing_observations_are_explicit_and_not_extrapolated():
    raw = energy()
    assert with_auxiliary_comparison_load(raw, 300, 0, 0) is raw
    result = with_auxiliary_comparison_load(raw, 300, 3, 4)
    assert result.comparison_auxiliary_kwh == pytest.approx(0.015)
    assert result.comparison_basis == "partial_growatt_auxiliary"


def test_no_negative_comparison_load():
    result = with_auxiliary_comparison_load(
        replace(energy(), home_consumption=0.01), 300, 15, 15
    )
    assert result.comparison_home_consumption == 0
    assert result.comparison_auxiliary_kwh == 0.01


def test_module_observations_track_awake_and_off_without_duplicates():
    buffer = PowerSampleBuffer()
    for minute in range(15):
        readings = {
            "battery_charged": 1500 if minute < 5 else 0,
            "battery_discharged": 300 if 5 <= minute < 10 else 0,
        }
        buffer.record(
            2, readings, minute=minute, awake_fraction=1 if minute < 10 else 0
        )
        buffer.record(
            2, readings, minute=minute, awake_fraction=1 if minute < 10 else 0
        )
    assert buffer.activity(2) == (10, 15)
    buffer.consume(2)
    assert buffer.activity(2) == (0, 0)


def test_missing_power_direction_is_not_assumed_zero():
    buffer = PowerSampleBuffer()
    buffer.record(2, {"battery_discharged": 300}, minute=0)
    assert buffer.activity(2) == (0, 0)

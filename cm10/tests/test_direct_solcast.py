import math
from datetime import UTC, date, datetime, timedelta

import pytest

from cm10.direct_solcast import (
    DirectSolcast, SolarForecastUnavailable, fit_dampening, half_hours, read_state,
    save_state, standard_interval,
)
from cm10.solcast_worker import ProductionMeter, SolcastRequestError, parse_response, update_source
from cm10.shadow_io import ShadowHomeAssistantController


def test_model_needs_repeated_production_and_relaxes_in_clouds():
    day = date(2026, 12, 4)
    periods = [half_hours(day - timedelta(days=offset))[24] for offset in range(1, 4)]
    estimated = dict(zip(map(str, periods), [2.0, 1.9, 0.7]))
    measured = {str(periods[0]): [0.4, False]}
    interval = standard_interval(periods[0], DirectSolcast().tz)
    assert fit_dampening(estimated, measured, day).factors[interval] == 1
    measured[str(periods[1])] = [0.5, False]
    model = fit_dampening(estimated, measured, day)
    assert model.factors[interval] == 0.5
    assert model.factor(interval, 2) == 0.5
    assert model.factor(interval, 1) == round(0.5 + 0.5 * math.log(2), 3)
    assert model.factor(interval, 0.5) == 1
    measured[str(periods[2])] = [0.1, True]
    assert fit_dampening(estimated, measured, day).factors[interval] == 1


@pytest.mark.parametrize(("day", "quarters"), [(date(2026, 3, 29), 92), (date(2026, 10, 25), 100)])
def test_dst_and_incomplete_day(tmp_path, day, quarters):
    p = tmp_path / "state.json"
    now = datetime.fromtimestamp(half_hours(day)[2], UTC)
    forecast = dict.fromkeys(map(str, half_hours(day)), 1.0)
    state = {"schema": 1, "forecast_updated_at": now.isoformat(), "forecast_kw": forecast}
    save_state(p, state)
    source = DirectSolcast(p)
    daily = source.day(day, now)
    assert len(daily.quarterly_kwh) == quarters
    assert sum(daily.quarterly_kwh) == daily.total_kwh == quarters / 4
    assert daily.peak_kw == 1.0
    del forecast[str(half_hours(day)[0])]
    save_state(p, state)
    assert not source.day(day, now).complete
    del forecast[str(half_hours(day)[-1])]
    save_state(p, state)
    with pytest.raises(SolarForecastUnavailable):
        source.day(day, now)


def test_solcast_interval_parsing():
    row = {"period_end": "2026-12-04T11:30:00Z", "period": "PT30M", "pv_estimate": 2.5}
    instant = int(datetime(2026, 12, 4, 11, tzinfo=UTC).timestamp())
    assert parse_response({"forecasts": [row]}, "forecasts") == {str(instant): 2.5}
    with pytest.raises(ValueError):
        parse_response({"forecasts": [row, row]}, "forecasts")


def test_controller_uses_local_forecast_for_both_days_and_the_saver(tmp_path, monkeypatch):
    p = tmp_path / "state.json"
    today = date(2026, 12, 4)
    tomorrow = today + timedelta(days=1)
    now = datetime.fromtimestamp(half_hours(today)[4], UTC)
    forecast = dict.fromkeys(map(str, (*half_hours(today), *half_hours(tomorrow))), 0.0)
    forecast[str(half_hours(today)[12])] = 0.6
    forecast[str(half_hours(tomorrow)[12])] = 1.2
    state = {"schema": 1, "forecast_updated_at": now.isoformat(), "forecast_kw": forecast}
    save_state(p, state)
    monkeypatch.setattr("cm10.shadow_io.time_utils.now", lambda: now)
    monkeypatch.setattr("cm10.shadow_io.time_utils.today", lambda: today)
    controller = object.__new__(ShadowHomeAssistantController)
    controller._direct_solar = DirectSolcast(p)
    assert sum(controller.get_solar_forecast()) == pytest.approx(0.3)
    assert sum(controller.get_solar_forecast_tomorrow()) == pytest.approx(0.6)
    assert controller._small_solcast_day(today)
    assert not controller._small_solcast_day(tomorrow)
    del forecast[str(half_hours(today)[0])]
    save_state(p, state)
    assert not controller._small_solcast_day(today)


def test_quota_persists_and_http_429_stops_retries(tmp_path):
    p = tmp_path / "state.json"
    now = datetime(2026, 12, 4, 8, tzinfo=UTC)
    calls = []

    def request(_, kind):
        calls.append(kind)
        if kind == "estimated_actuals":
            return {"0": 0.1}
        raise SolcastRequestError("HTTP 429", rate_limited=True)

    data = read_state(p)
    update_source(p, data, {}, now, request)
    update_source(p, read_state(p), {}, now, request)
    update_source(p, read_state(p), {}, now + timedelta(hours=4), request)
    assert calls == ["estimated_actuals", "forecasts"]
    assert read_state(p)["usage"]["blocked"] is True
    update_source(p, read_state(p), {}, now + timedelta(days=1), request)
    assert calls[-1] == "estimated_actuals"


def test_measured_energy_can_exclude_curtailment():
    meter = ProductionMeter()
    start = datetime(2026, 12, 4, 10, tzinfo=UTC)
    for offset in range(0, 1800, 10):
        assert meter.observe({
            "timestamp": (start + timedelta(seconds=offset)).isoformat(),
            "values": {"export_power": 0},
            "extended": {"values": {"lifetime_solar_energy": 100.0,
                                    "growatt_export_limit_value": 0 if offset == 800 else 13}},
        }) is None
    stamp = start + timedelta(minutes=30)
    assert meter.observe({
        "timestamp": stamp.isoformat(), "values": {"export_power": 0},
        "extended": {"values": {"lifetime_solar_energy": 100.2, "growatt_export_limit_value": 13}},
    }) == (int(start.timestamp()), [0.2, True])

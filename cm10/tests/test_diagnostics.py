import json
import sqlite3
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from cm10 import diagnostics as diag
from cm10.status_indicator import StatusIndicator
from core.bess.battery_system_manager import BatterySystemManager
from core.bess.debug_report_formatter import DebugReportFormatter

NOW=datetime(2026,12,3,20,0,tzinfo=timezone.utc)


@pytest.fixture
def site(tmp_path):
    folder=tmp_path/'load-forecast'
    folder.mkdir()
    forecast={'schema':1,'status':'active','generated_at':NOW.isoformat(),
              'weather_updated_at':NOW.isoformat(),'weather_stale':False}
    (folder/'latest.json').write_text(json.dumps(forecast))
    with sqlite3.connect(folder/'local-load.sqlite3') as db:
        db.execute('CREATE TABLE samples(ts REAL PRIMARY KEY,load_w REAL)')
        db.execute('INSERT INTO samples VALUES(?,?)',(NOW.timestamp()-60,1000))
    controller=SimpleNamespace(cm10_transport=True, sensors={'solar_forecast_today':'sensor.solar'},
        get_entity_state_raw=lambda entity:{'last_updated':NOW.isoformat()},
        electricity_price_status=lambda:{'dates':{'2026-12-03':{'status':'ok','fetched_at_utc':NOW.isoformat()}}},
        rs485_history=lambda:[])
    system=SimpleNamespace(_controller=controller,
        prediction_snapshot_store=SimpleNamespace(get_all_snapshots_today=lambda:[SimpleNamespace(snapshot_timestamp=NOW)]))
    telemetry={'status':'ok','timestamp':NOW.isoformat(),'age_s':2,'command_mode':'execute',
               'modbus_writes_enabled':True,'tou_segments':[{}]*9}
    return system,telemetry,tmp_path,forecast


def groups(site):
    system,telemetry,path,_=site
    return {row['name']:row for row in diag.operational_checks(system,telemetry,path,NOW)}


def test_real_communication_and_permission_are_green(site):
    data=groups(site)
    assert data['RS485-kommunikation']['status']=='OK'
    assert data['Modbus-styrning']['status']=='OK'
    assert data['Lokal historik och schemaläggning']['status']=='OK'


@pytest.mark.parametrize('change',[{'status':'unavailable'},{'tou_segments':[]}])
def test_failed_communication_is_not_green(site,change):
    site[1].update(change)
    assert groups(site)['RS485-kommunikation']['status']=='ERROR'


def test_missing_write_permit_is_not_reported_as_live(site):
    site[1]['modbus_writes_enabled']=False
    assert groups(site)['Modbus-styrning']['status']=='ERROR'
    site[1]['command_mode']='preview'
    assert groups(site)['Modbus-styrning']['status']=='OK'
    assert groups(site)['Modbus-styrning']['checks'][0]['displayValue']=='Endast läsning'


def test_missing_telemetry_does_not_invent_read_only_mode(site):
    site[1].clear()
    site[1]['status']='unavailable'
    data=groups(site)['Modbus-styrning']
    assert data['status']=='WARNING'
    assert data['checks'][0]['displayValue']=='Okänt'
    assert data['checks'][1]['displayValue']=='Kan inte bekräftas'


def test_cached_weather_is_visible_and_does_not_remove_forecast(site):
    system,telemetry,path,forecast=site
    forecast['weather_stale']=True
    (path/'load-forecast/latest.json').write_text(json.dumps(forecast))
    data=groups(site)
    assert data['Väderdata']['status']=='WARNING'
    assert data['Lokal historik och schemaläggning']['status']=='OK'


def test_stale_local_samples_and_forecast_are_not_green(site):
    _,_,path,forecast=site
    forecast['generated_at']=(NOW-timedelta(hours=3)).isoformat()
    (path/'load-forecast/latest.json').write_text(json.dumps(forecast))
    with sqlite3.connect(path/'load-forecast/local-load.sqlite3') as db:
        db.execute('UPDATE samples SET ts=?',(NOW.timestamp()-300,))
    assert groups(site)['Lokal historik och schemaläggning']['status']=='WARNING'


def test_missing_optional_files_do_not_crash_all_checks(site):
    _,_,path,_=site
    (path/'load-forecast/latest.json').unlink()
    (path/'load-forecast/local-load.sqlite3').unlink()
    assert groups(site)['Lokal historik och schemaläggning']['status']=='WARNING'


def test_legacy_mapping_rows_and_power_monitor_are_removed(site,monkeypatch):
    system,*_=site
    original=diag.component('Battery Control',[
        {'name':'Charging','method_name':'get_charging_power_rate','entity_id':'number.old','status':'OK'},
        {'name':'TOU Entity: enabled','method_name':None,'status':'OK'}],True)
    system._inverter_controller=SimpleNamespace(check_health=lambda controller:[original])
    system._price_manager=SimpleNamespace(check_health=lambda:[])
    system.sensor_collector=SimpleNamespace(check_health=lambda strategy:[])
    system.home_settings=SimpleNamespace(consumption_strategy='weather_local')
    system._runtime_failure_tracker=SimpleNamespace(get_failure_stats=lambda:{})
    monkeypatch.setattr(diag,'operational_checks',lambda system:[])
    result=diag.run_checks(system)
    assert len(result['checks'])==1
    assert len(result['checks'][0]['checks'])==1
    assert 'entity_id' not in result['checks'][0]['checks'][0]


def test_cm10_cannot_enable_legacy_demo_even_directly():
    system=object.__new__(BatterySystemManager)
    system._controller=SimpleNamespace(cm10_transport=True,set_test_mode=MagicMock())
    with pytest.raises(PermissionError):system.set_demo_mode(True)
    system._controller.set_test_mode.assert_not_called()


def test_debug_export_has_cm10_section_and_no_empty_ha_sections():
    formatter=DebugReportFormatter()
    export=SimpleNamespace(cm10_diagnostics={'telemetry':{'command_mode':'execute'}},ha_statistics={},ha_ws_discovery={})
    assert 'CM10-diagnostik' in formatter._format_cm10_diagnostics(export)
    assert formatter._format_ha_statistics(export)==''
    assert formatter._format_ha_ws_discovery(export)==''


def test_price_failures_then_success_same_day_never_latch_led(tmp_path, monkeypatch):
    indicator = StatusIndicator(tmp_path/'indicator.json', 'test-boot')
    pending = {'dates': {'2026-12-04': {'status': 'unavailable', 'failed_attempts': 8}}}
    # 22:59 UTC is still 23:59 on the ordering day in Sweden.
    before_delivery = datetime(2026, 12, 3, 22, 59, tzinfo=timezone.utc)
    rows = diag.price_update_checks(pending, before_delivery)
    for tick in (0, 60, 120, 180):
        monkeypatch.setattr('cm10.status_indicator.monotonic', lambda: tick)
        indicator.observe_health({'checks': [{'checks': rows}]})
    assert rows[0]['displayValue'] == 'Väntar på priser · 8 försök hittills'
    success = {'dates': {'2026-12-04': {'status': 'ok', 'fetched_at_utc': before_delivery.isoformat()}}}
    indicator.observe_health({'checks': [{'checks': diag.price_update_checks(success, before_delivery)}]})
    assert indicator.snapshot()['level'] == 0


@pytest.mark.parametrize('attempts,expected', [(1, 0), (2, 0), (3, 1)])
def test_delivery_day_led_requires_actual_repeated_failures(tmp_path, monkeypatch, attempts, expected):
    indicator = StatusIndicator(tmp_path/'indicator.json', 'test-boot')
    price = {'dates': {'2026-12-04': {'status': 'unavailable', 'failed_attempts': attempts}}}
    after_midnight = datetime(2026, 12, 3, 23, 0, tzinfo=timezone.utc)
    rows = diag.price_update_checks(price, after_midnight)
    # Several health checks are not several network attempts.
    for tick in (0, 60, 120):
        monkeypatch.setattr('cm10.status_indicator.monotonic', lambda: tick)
        indicator.observe_health({'checks': [{'checks': rows}]})
    assert indicator.snapshot()['level'] == expected


def test_pending_prices_do_not_hide_unrelated_repeated_fault(tmp_path, monkeypatch):
    indicator = StatusIndicator(tmp_path/'indicator.json', 'test-boot')
    rows = [diag.check('RS485', 'Kan inte läsas', 'ERROR')]
    for tick in (0, 60, 120):
        monkeypatch.setattr('cm10.status_indicator.monotonic', lambda: tick)
        indicator.observe_health({'checks': [{'checks': rows}]})
    assert indicator.snapshot()['reason'] == 'RS485 (ERROR)'

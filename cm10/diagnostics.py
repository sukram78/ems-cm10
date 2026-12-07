"""Read-only health checks for CM10's actual data and control paths."""
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from cm10.direct_nordpool import DirectNordpoolSource
from cm10.load_forecast_status import LEARNING_STATUSES, read_status
from cm10.local_load_history import counter_readings_before


def check(name, value, status='OK', error=None):
    return {'name': name, 'key': None, 'entity_id': None, 'status': status,
            'displayValue': str(value), 'rawValue': None, 'error': error}


def component(name, checks, required=False, description=''):
    status = 'ERROR' if any(c['status']=='ERROR' for c in checks) or (required and not checks) else (
        'WARNING' if any(c['status']!='OK' for c in checks) else 'OK')
    return {'name': name, 'description': description, 'required': required,
            'status': status, 'checks': checks,
            'last_run': datetime.now(timezone.utc).isoformat()}


def local_history(path, now):
    try:
        with closing(sqlite3.connect(Path(path).as_uri()+'?mode=ro', uri=True, timeout=0.2)) as db:
            row = db.execute('SELECT ts FROM samples WHERE load_w IS NOT NULL ORDER BY ts DESC LIMIT 1').fetchone()
        if not row:
            return check('Senaste förbrukningsmätning', 'Saknas', 'WARNING')
        stamp = datetime.fromtimestamp(row[0], timezone.utc)
        return check('Senaste förbrukningsmätning', stamp.isoformat(),
                     'OK' if -60 <= (now-stamp).total_seconds() <= 180 else 'WARNING')
    except (OSError, sqlite3.Error, ValueError):
        return check('Lokal förbrukningshistorik', 'Kan inte läsas', 'WARNING')


def price_update_checks(price, now):
    today = now.astimezone(ZoneInfo('Europe/Stockholm')).date().isoformat()
    rows = []
    for day, details in sorted(price.get('dates', {}).items()):
        name = f'Elpris {day}'
        if details.get('status') == 'ok':
            rows.append(check(name, details.get('fetched_at_utc', 'Saknas')))
            continue
        if day < today:
            continue
        retries = details.get('failed_attempts', 0)
        if day > today:
            rows.append(check(name, f'Väntar på priser · {retries} försök hittills'))
            continue
        row = check(name, f'Priser saknas · {retries} misslyckade försök', 'WARNING')
        row['indicator_policy'] = 'confirmed' if retries >= 3 else 'ignore'
        rows.append(row)
    return rows


def solar_update_checks(solar):
    source = check('Solprognoskälla', 'Solcast direkt')
    forecast = check('Senaste solprognos', solar.get('forecast_updated_at') or 'Saknas',
                     'WARNING' if solar.get('forecast_error') or not solar.get('forecast_updated_at') else 'OK',
                     solar.get('forecast_error'))
    actuals = check('Senaste produktionsuppskattning', solar.get('estimated_updated_at') or 'Saknas',
                    'WARNING' if solar.get('estimated_error') or not solar.get('estimated_updated_at') else 'OK',
                    solar.get('estimated_error'))
    trained = solar['trained_intervals']
    calibration = check('Automatisk dämpning', f"{solar['dampened_intervals']} dämpade halvtimmar"
                        if trained else 'Samlar produktionshistorik')
    days = [check(f'Solprognos {day}',
                  f"{row['total_kwh']:.1f} kWh" if row['status'] == 'ok' else 'Prognos saknas',
                  'OK' if row['status'] == 'ok' else 'WARNING', row.get('error'))
            for day, row in solar['dates'].items()]
    # The forecast health check handles scheduler impact; failed refreshes
    # can continue to serve a valid cached forecast.
    for row in (forecast, actuals, *days):
        row['indicator_policy'] = 'ignore'
    return [source, forecast, actuals, calibration, *days]


def operational_checks(system, telemetry=None, data_dir=Path('/data'), now=None):
    now = now or datetime.now(timezone.utc)
    controller = system._controller
    telemetry = telemetry if telemetry is not None else controller.inverter_telemetry_status()
    connected = telemetry.get('status')=='ok'
    rs485 = [check('Kontakt med växelriktaren', 'Ansluten' if connected else 'Ingen giltig data',
                   'OK' if connected else 'ERROR', telemetry.get('error'))]
    if connected:
        rs485 += [check('Senaste giltiga telegram', telemetry.get('timestamp', 'Saknas')),
                  check('Telegrammets ålder', f"{telemetry.get('age_s', 0):.1f} s"),
                  check('TOU-register', f"{len(telemetry.get('tou_segments', []))} lästa tidssegment",
                        'OK' if len(telemetry.get('tou_segments', []))==9 else 'ERROR')]
    mode = telemetry.get('command_mode') or getattr(getattr(controller, '_rtu_client', None), 'mode', None)
    armed = telemetry.get('modbus_writes_enabled') is True
    mode_checks = [check('Modbus-läge', 'Skarp styrning' if mode=='execute' else (
                          'Endast läsning' if mode=='preview' else 'Okänt'),
                        'OK' if mode in ('execute', 'preview') else 'WARNING'),
                   check('Skrivtillstånd', ('Aktivt' if armed else 'Spärrat') if connected else 'Kan inte bekräftas',
                         ('ERROR' if mode=='execute' and not armed else 'OK') if connected else 'WARNING')]
    forecast = read_status(data_dir/'load-forecast/latest.json', now=now, active=True)
    learning = getattr(controller, 'standalone', False) is True and forecast.get('status') in LEARNING_STATUSES
    weather = [check('Väderkälla', 'MET Norway'),
               check('Senaste väderuppdatering', forecast.get('weather_updated_at', 'Saknas'),
                     'OK' if forecast.get('weather_updated_at') else 'WARNING'),
               check('Väderdata', 'Senaste sparade används' if forecast.get('weather_stale') else 'Uppdaterad',
                     'WARNING' if forecast.get('weather_stale') or not forecast.get('weather_updated_at') else 'OK')]
    local = [local_history(data_dir/'load-forecast/local-load.sqlite3', now)]
    if learning:
        local.append(check('Driftläge', 'Load First · Samlar historik'))
    else:
        local.append(check('Senaste förbrukningsprognos', forecast.get('generated_at', 'Saknas'),
                           'OK' if forecast.get('status')=='active' else 'WARNING'))
    if getattr(controller, 'standalone', False) is True:
        counters = counter_readings_before(now, data_dir/'load-forecast/local-load.sqlite3')
        row = check('Energihistorik', 'Lokala RS485-mätvärden' if counters else 'Mätvärden väntar',
                    'OK' if counters else 'WARNING')
        row['indicator_policy'] = 'ignore'
        local.append(row)
    snapshots = system.prediction_snapshot_store.get_all_snapshots_today()
    if not learning or snapshots:
        local.append(check('Senaste schemaberäkning', snapshots[-1].snapshot_timestamp.isoformat() if snapshots else 'Saknas',
                           'OK' if snapshots else 'WARNING'))
    try:
        free = shutil.disk_usage(data_dir).free / 1024**2
        local.append(check('Ledigt lagringsutrymme', f'{free:.0f} MiB', 'OK' if free>=100 else 'WARNING'))
    except OSError:
        local.append(check('Ledigt lagringsutrymme', 'Kan inte läsas', 'WARNING'))
    source_status = getattr(controller, 'solar_forecast_status', None)
    solar_status = source_status(now) if callable(source_status) else None
    solar = solar_update_checks(solar_status) if solar_status else []
    if solar_status is None:
        for key, label in (('solar_forecast_today', 'Solcast idag'), ('solar_forecast_tomorrow', 'Solcast imorgon')):
            entity = controller.sensors.get(key)
            try:
                state = controller.get_entity_state_raw(entity) if entity else {}
                stamp = state.get('last_updated')
                solar.append(check(label, stamp or 'Uppdateringstid saknas', 'OK' if stamp else 'WARNING'))
            except Exception:
                solar.append(check(label, 'Kan inte läsas', 'WARNING'))
    price = controller.electricity_price_status()
    price_times = price_update_checks(price, now)
    return [component('RS485-kommunikation', rs485, True),
            component('Modbus-styrning', mode_checks, True),
            component('Datakällornas uppdateringar', price_times+solar),
            component('Väderdata', weather),
            component('Lokal historik och schemaläggning', local)]


def run_checks(system):
    checks = list(system._price_manager.check_health())
    if isinstance(getattr(system._price_manager, 'price_source', None), DirectNordpoolSource):
        # The price dashboard can report a missing input immediately. For the
        # LED, use the delivery date and actual failed attempts counted above.
        for group in checks:
            for row in group['checks'] or [group]:
                row['indicator_policy'] = 'ignore'
    for original in system._inverter_controller.check_health(system._controller):
        # Legacy TOU Entity rows only prove mapping names exist. Actual TOU
        # registers are checked separately via the validated RS485 snapshot.
        actual = [row for row in original['checks'] if row.get('method_name')]
        checks.append(component(original['name'], actual, original['required'], original['description']))
    checks.extend(system.sensor_collector.check_health(system.home_settings.consumption_strategy))
    learning = getattr(system._controller, 'standalone', False) is True and system._controller.is_load_forecast_learning()
    for group in checks:
        expected_learning = False
        for row in group['checks']:
            if row.get('method_name') != 'get_solar_forecast':
                row.pop('entity_id', None)
            if learning and row.get('method_name') == 'get_local_consumption_forecast':
                row.update(status='OK', displayValue='Samlar historik', error=None)
                expected_learning = True
        if expected_learning:
            group['status'] = 'WARNING' if any(row['status'] != 'OK' for row in group['checks']) else 'OK'
    checks.extend(operational_checks(system))
    return {'timestamp': datetime.now(timezone.utc).isoformat(),
            'system_mode': 'normal', 'checks': checks,
            'failure_stats': system._runtime_failure_tracker.get_failure_stats()}


def export_snapshot(system):
    """No account discovery, credentials or precise weather coordinates."""
    controller = system._controller
    return {'telemetry': controller.inverter_telemetry_status(),
            'rs485_history': controller.rs485_history(),
            'prices': controller.electricity_price_status(),
            'consumption_forecast': read_status(active=True)}

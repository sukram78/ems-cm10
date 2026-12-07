"""Independent, read-only weather/load forecast pilot; never imports BESS app."""
import argparse
import json
import logging
import math
import os
import sqlite3
import sys
import time
from datetime import datetime,timedelta,timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from cm10 import load_forecast_model as model
from cm10.local_load_history import import_local_load
from cm10.forecast_weather import TemperatureSeries,atomic_json,fetch_met_latest,met_points,extend_latest_temperature
from cm10.load_forecast_status import LEARNING_STATUSES, read_status
from core.bess import time_utils

MODEL_VERSION='temperature-pilot-v4'
PREVIOUS_MODEL_VERSION='temperature-pilot-v3'


def open_db(path):
    db=sqlite3.connect(path)
    db.executescript('''
    CREATE TABLE IF NOT EXISTS load(ts INTEGER PRIMARY KEY,kwh REAL,raw_kwh REAL,aux_corrected INTEGER);
    CREATE TABLE IF NOT EXISTS temperature(ts INTEGER PRIMARY KEY,c REAL);
    CREATE TABLE IF NOT EXISTS met_temperature(ts INTEGER PRIMARY KEY,c REAL,available_ts INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS collected(day TEXT PRIMARY KEY,updated INTEGER,quarters INTEGER);
    CREATE TABLE IF NOT EXISTS load_origin(ts INTEGER PRIMARY KEY,source TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS prediction(run_ts INTEGER,target_ts INTEGER,baseline REAL,candidate REAL,
        model_version TEXT,PRIMARY KEY(run_ts,target_ts));
    CREATE TABLE IF NOT EXISTS weather_vintage(available_ts INTEGER,target_ts INTEGER,c REAL,
        PRIMARY KEY(available_ts,target_ts));
    ''')
    if 'model_version' not in {row[1] for row in db.execute('PRAGMA table_info(prediction)')}:
        db.execute("ALTER TABLE prediction ADD COLUMN model_version TEXT DEFAULT 'prototype_initial'")
    if 'ha_statistics' not in {row[1] for row in db.execute('PRAGMA table_info(prediction)')}:
        db.execute('ALTER TABLE prediction ADD COLUMN ha_statistics REAL')
    db.execute('CREATE INDEX IF NOT EXISTS prediction_by_target ON prediction(target_ts,model_version,run_ts)')
    db.execute("INSERT OR IGNORE INTO load_origin SELECT ts,'ha_import' FROM load")
    db.commit()
    return db


def collect_met_temperature(db, now):
    """Use the latest archived forecast available at each historical target time.

    HA thermometer rows are retained as legacy data but never used by v3.
    Forecasts received after their target cannot leak into training history.
    """
    db.execute('''INSERT OR REPLACE INTO met_temperature(ts,c,available_ts)
        SELECT target_ts,c,available_ts FROM (
            SELECT target_ts,c,available_ts,
                   ROW_NUMBER() OVER (PARTITION BY target_ts ORDER BY available_ts DESC) AS rank
            FROM weather_vintage WHERE target_ts<=? AND available_ts<=target_ts
        ) WHERE rank=1''', (int(now.timestamp()),))
    db.commit()
    return db.execute('SELECT COUNT(*) FROM met_temperature').fetchone()[0]


def training_rows(db):
    series=TemperatureSeries(db.execute('SELECT ts,c FROM met_temperature').fetchall())
    rows=[]
    for ts,kwh in db.execute('SELECT ts,kwh FROM load ORDER BY ts'):
        rows.append({'ts':ts,'kwh':kwh,'temperature':series.at(ts+450),
                     'temperature_6h':series.mean(ts+450,6)})
    return rows,series


def archived_scores(db,now,version=MODEL_VERSION):
    errors=[]
    common_errors = []
    daily = {}
    pair_daily = {}
    pair_errors = []
    for ts,kwh in db.execute('SELECT ts,kwh FROM load WHERE ts+900<=?',(int(now.timestamp()),)):
        previous=db.execute('SELECT baseline,candidate,ha_statistics FROM prediction WHERE target_ts=? AND run_ts<=? '
                            'AND model_version=? ORDER BY run_ts DESC LIMIT 1',(ts,ts-86400,version)).fetchone()
        if previous and previous[1] is not None:
            errors.append((abs(previous[0]-kwh),abs(previous[1]-kwh)))
            differences = (previous[0]-kwh, previous[1]-kwh)
            pair_errors.append(differences)
            pair_daily.setdefault(model.local_day(ts), []).append(differences)
        if previous and all(value is not None for value in previous):
            differences = tuple(value - kwh for value in previous)
            common_errors.append(differences)
            daily.setdefault(model.local_day(ts), []).append(differences)
    complete = [tuple(sum(column) for column in zip(*rows))
                for day, rows in daily.items() if len(rows) == time_utils.get_period_count(day)]

    def mae(rows):
        return {name: sum(abs(value) for value in column) / len(rows)
                for name, column in zip(('baseline', 'weather', 'ha_statistics'), zip(*rows))}

    pair_complete = [tuple(sum(column) for column in zip(*rows))
                     for day, rows in pair_daily.items() if len(rows) == time_utils.get_period_count(day)]
    return {'two_way': {'quarters': len(pair_errors), 'days': len(pair_complete),
                        'quarter_mae_kwh': mae(pair_errors), 'day_mae_kwh': mae(pair_complete)},
            'kind':'archived_forecasts_issued_at_least_24h_ahead','scored_quarters':len(errors),
            'baseline_mae_kwh':sum(e[0] for e in errors)/len(errors) if errors else None,
            'candidate_mae_kwh':sum(e[1] for e in errors)/len(errors) if errors else None,
            'three_way': {'quarters': len(common_errors), 'days': len(complete),
                          'quarter_mae_kwh': mae(common_errors), 'day_mae_kwh': mae(complete)}}


def publish_learning(root, now, reason, baseline_days, issued):
    """Keep collecting source data while a first usable profile is unavailable."""
    path = root / "latest.json"
    if read_status(path, now=now).get("status") not in LEARNING_STATUSES:
        raise ValueError(reason)
    state = {"schema": 1, "status": "learning", "generated_at": now.isoformat(),
             "reason": reason, "baseline_days": baseline_days,
             "weather_provider": "Met.no", "weather_updated_at": issued.isoformat(),
             "control_enabled": False, "ha_dependency": False}
    atomic_json(path, state)
    print(json.dumps({"status": state["status"], "baseline_days": baseline_days}, ensure_ascii=False), flush=True)


def run(args):
    started=time.monotonic()
    now=datetime.now(timezone.utc)
    root=Path('/data/load-forecast')
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    site=json.loads(args.site_file.read_text())
    model.TZ=ZoneInfo(site['time_zone'])
    time_utils.TIMEZONE=model.TZ
    today=now.astimezone(model.TZ).date()
    settings=json.loads(Path('/data/bess_settings.json').read_text())
    db=open_db(root/'pilot.sqlite3')
    try:
        refreshed=import_local_load(db,root/'local-load.sqlite3',now,settings['battery']['awake_power_w'])
        weather=fetch_met_latest(site,root/'private/met-cache.json')
        points=met_points(weather['payload'])
        issued=datetime.fromisoformat(weather['payload']['properties']['meta']['updated_at'].replace('Z','+00:00'))
        weather_stale = weather.get('using_cached_weather', False) or (now-issued).total_seconds()>6*3600
        db.executemany('INSERT OR IGNORE INTO weather_vintage VALUES(?,?,?)',
                       [(int(weather['available_at_unix']),ts,c) for ts,c in points])
        temperature_count=collect_met_temperature(db,now)
        now=datetime.now(timezone.utc)
        today=now.astimezone(model.TZ).date()
        rows,history=training_rows(db)
        historical=[row for row in rows if model.local_day(row['ts'])<today]
        try:
            baseline,days=model.baseline_profile(historical,today)
        except ValueError:
            days = model.usable_days(historical, today)
            covered = sum(day >= today-timedelta(days=7) for day in days)
            publish_learning(root, now, "Samlar tillräcklig historik för en lokal förbrukningsprofil", covered, issued)
            return
        variants={}
        for feature in ('temperature','temperature_6h'):
            try:
                fitted=model.fit_weather(historical,today,feature)
                variants[feature]={'model':fitted,'hindcast':model.hindcast(historical,feature,preserve_profile=True)}
            except ValueError as exc:variants[feature]={'unavailable_reason':str(exc)}
        primary=variants['temperature_6h'].get('model')
        if primary is None:
            publish_learning(root, now, "Samlar mätvärden och temperaturvariation för vädermodellen", len(days), issued)
            return
        first = datetime.combine(today, datetime.min.time(), model.TZ)
        last = datetime.combine(today+timedelta(days=3), datetime.min.time(), model.TZ)
        planning_periods = range(int(first.timestamp()), int(last.timestamp()), 900)
        weather_points = [(ts,c) for ts,c in history.points if ts<=now.timestamp()] + points
        combined=TemperatureSeries(extend_latest_temperature(weather_points,int(last.timestamp())), max_gap_seconds=21600)
        forecast=[]
        run_ts = int(datetime.now(timezone.utc).timestamp())
        for ts in planning_periods:
            temperature=combined.at(ts+450)
            effective=combined.mean(ts+450,6)
            candidate=None
            if primary and effective is not None:
                _,candidate=model.estimate(baseline,primary,ts,effective)
            base=baseline[model.quarter(ts)]
            forecast.append({'timestamp':datetime.fromtimestamp(ts,model.TZ).isoformat(),
                             'baseline_kwh':base,'weather_kwh':candidate,
                             'temperature_c':temperature,'effective_temperature_c':effective})
        model.redistribute_forecast(forecast)
        db.executemany(
            'INSERT OR REPLACE INTO prediction(run_ts,target_ts,baseline,candidate,model_version) VALUES(?,?,?,?,?)',
            [(run_ts,int(datetime.fromisoformat(row['timestamp']).timestamp()),
              row['baseline_kwh'],row['weather_kwh'],MODEL_VERSION)
             for row in forecast],
        )
        tomorrow=today+timedelta(days=1)
        tomorrow_rows=[row for row in forecast if datetime.fromisoformat(row['timestamp']).date()==tomorrow]
        tomorrow_complete=len(tomorrow_rows)==time_utils.get_period_count(tomorrow)
        candidate_complete=tomorrow_complete and all(row['weather_kwh'] is not None for row in tomorrow_rows)
        profiles = {}
        for row in forecast:
            profiles.setdefault(row['timestamp'][:10], []).append(row['weather_kwh'])
        ready = all(values and all(value is not None for value in values) for values in profiles.values())
        if settings['home']['consumption_strategy'] == 'weather_local' and not ready:
            raise ValueError('Ny förbrukningsprognos är ofullständig; senaste giltiga prognos behålls')
        scores=archived_scores(db,now)
        cutoff=int(now.timestamp())-90*86400
        for table,column in (('load','ts'),('load_origin','ts'),('temperature','ts'),
                             ('prediction','target_ts'),('weather_vintage','target_ts'),('met_temperature','ts')):
            db.execute(f'DELETE FROM {table} WHERE {column}<?',(cutoff,))
        db.commit()
        result={'schema':1,'status':('active' if settings['home']['consumption_strategy']=='weather_local' else 'parallel') if primary and ready else 'learning',
            'model_version':MODEL_VERSION,
            'generated_at':now.isoformat(),'control_enabled':settings['home']['consumption_strategy']=='weather_local','active_bess_strategy':settings['home']['consumption_strategy'],
            'ha_dependency':False,'temperature_source':'met_no_archived_forecasts','weather_provider':'Met.no',
            'weather_attribution':'Weather data: MET Norway (CC BY 4.0)',
            'weather_stale':weather_stale,'weather_updated_at':issued.isoformat(),
            'baseline_days':len(days),'temperature_rows_collected':temperature_count,'load_days_refreshed':refreshed,
            'load_history': {
                'collection_source':'cm10_rs485',
                'retention_days':90,
                'quarters_by_source':dict(db.execute(
                    'SELECT source, COUNT(*) FROM load_origin GROUP BY source').fetchall()),
            },
            'consumption_profiles':profiles,'model_variants':variants,'primary_feature':'temperature_6h','forecast':forecast,
            'tomorrow':{'date':str(tomorrow),'quarters':len(tomorrow_rows),
                'baseline_kwh':sum(row['baseline_kwh'] for row in tomorrow_rows) if tomorrow_complete else None,
                'weather_kwh':sum(row['weather_kwh'] for row in tomorrow_rows) if candidate_complete else None},
            'archived_forecast_evaluation':scores,
            'previous_model_evaluation':archived_scores(db,now,PREVIOUS_MODEL_VERSION),
            'quarter_distribution':'seven_day_shape_with_weather_energy_total',
            'notes':['Local weather-aware consumption forecast.',
                     'Short initial history; no calibrated uncertainty or learned weekend effect.',
                     'Historical hindcasts use archived Met.no forecasts available before their target time.',
                     'Wind and cloud coverage are not model features in this first version.'],
            'duration_s':round(time.monotonic()-started,2)}
        atomic_json(root/'latest.json',result)
        print(json.dumps({k:result[k] for k in ('status','baseline_days','tomorrow','duration_s')}),flush=True)
    finally:
        db.close()



def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site-file',type=Path,required=True)
    args=parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger().setLevel(logging.WARNING)
    logging.getLogger('urllib3').setLevel(logging.WARNING)
    try:run(args)
    except Exception as exc:
        atomic_json('/data/load-forecast/last-error.json',{'schema':1,'status':'unavailable',
            'generated_at':datetime.now(timezone.utc).isoformat(),'control_enabled':False,
            'error_type':type(exc).__name__,
            'reason':str(exc)[:200] if type(exc) is ValueError else 'Forecast data collection failed; see service status'})
        print('Load forecast pilot failed:',type(exc).__name__,flush=True)
        return 1
    return 0


if __name__=='__main__':sys.exit(main())

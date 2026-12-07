"""Local weather location configuration and optional town search."""
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo
import requests
from cm10.forecast_weather import atomic_json

SITE_PATH = Path('/data/load-forecast/site.json')
GEOCODING = 'https://geocoding-api.open-meteo.com/v1/search'


def read_site(path=SITE_PATH):
    return json.loads(Path(path).read_text())


def validate_site(data):
    result = {}
    for key, limit in (('latitude', 90), ('longitude', 180)):
        value = data.get(key)
        if type(value) not in (int, float) or not math.isfinite(value) or not -limit <= value <= limit:
            raise ValueError('Ogiltiga koordinater')
        result[key] = round(float(value), 4)
    elevation = data.get('elevation', 0)
    if type(elevation) not in (int, float) or not math.isfinite(elevation) or not -500 <= elevation <= 9000:
        raise ValueError('Ogiltig höjd')
    result['elevation'] = round(elevation)
    result['time_zone'] = str(data.get('time_zone', 'Europe/Stockholm'))
    ZoneInfo(result['time_zone'])
    result['name'] = str(data.get('name', ''))[:120]
    return result


def save_site(data, path=SITE_PATH):
    result = validate_site(data)
    atomic_json(path, result)
    return result


def search_towns(query):
    if not isinstance(query, str) or not 2 <= len(query.strip()) <= 120:
        raise ValueError('Ange minst två tecken i ortnamnet')
    with requests.Session() as session:
        session.trust_env = False
        response = session.get(GEOCODING, params={'name':query.strip(),'count':8,'language':'sv','format':'json'}, timeout=(4,10))
        response.raise_for_status()
        rows = response.json().get('results', [])
    return [{'name':', '.join(str(row[key]) for key in ('name','admin1','country') if row.get(key)),
             'latitude':row['latitude'],'longitude':row['longitude'],'elevation':row.get('elevation',0)} for row in rows]

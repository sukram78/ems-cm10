"""Private Met.no cache, polite conditional requests and bounded interpolation."""
import bisect
import json
import math
import os
import tempfile
import time
from datetime import datetime,timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests


def atomic_json(path,value):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd,temporary=tempfile.mkstemp(prefix='.forecast-',dir=path.parent)
    try:
        with os.fdopen(fd,'w') as stream:
            json.dump(value,stream,allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        if os.path.exists(temporary):os.unlink(temporary)


class TemperatureSeries:
    def __init__(self,points,max_gap_seconds=7200):
        # Invalid readings remain explicit barriers, never interpolated over.
        self.points=sorted({ts:(float(value) if type(value) in (int,float)
                           and math.isfinite(value) and -70<=value<=60 else None)
                           for ts,value in points}.items())
        self.times=[point[0] for point in self.points]
        self.max_gap=max_gap_seconds

    def at(self,ts):
        i=bisect.bisect_left(self.times,ts)
        if i<len(self.times) and self.times[i]==ts:return self.points[i][1]
        if i==0 or i==len(self.times):return None
        left,value_left=self.points[i-1]
        right,value_right=self.points[i]
        if value_left is None or value_right is None or right-left>self.max_gap:return None
        return value_left+(value_right-value_left)*(ts-left)/(right-left)

    def mean(self,ts,hours=6):
        values=[self.at(ts-step*900) for step in range(int(hours*4))]
        return None if not values or any(v is None for v in values) else sum(values)/len(values)


def met_points(payload):
    points=[]
    for row in payload['properties']['timeseries']:
        stamp=datetime.fromisoformat(row['time'].replace('Z','+00:00'))
        value=row['data']['instant']['details']['air_temperature']
        if stamp.utcoffset() is None or type(value) not in (int,float) or not math.isfinite(value) or not -70<=value<=60:
            raise ValueError('Invalid Met.no temperature')
        points.append((int(stamp.timestamp()),float(value)))
    if len(points)<24 or any(a[0]>=b[0] for a,b in zip(points,points[1:])):
        raise ValueError('Incomplete/unordered Met.no forecast')
    return points


def fetch_met(site,cache_path):
    now=time.time()
    cache_path=Path(cache_path)
    try:
        cached=json.loads(cache_path.read_text())
        met_points(cached['payload'])
    except (OSError,ValueError,KeyError,TypeError):cached=None
    location={key:round(float(site[key]),4) for key in ('latitude','longitude')}
    if not -90<=location['latitude']<=90 or not -180<=location['longitude']<=180:
        raise ValueError('Invalid configured location')
    if cached and cached.get('location')!=location:cached=None
    if cached and now<cached['not_before_unix']:return cached
    contact = os.environ.get("EMS_MET_CONTACT", "").strip()
    if not contact:
        raise ValueError("Ange EMS_MET_CONTACT i tjänstens miljöfil för MET Norway")
    headers={'User-Agent':f'EMS-CM10/0.1 ({contact})','Accept':'application/json'}
    if cached and cached.get('last_modified'):headers['If-Modified-Since']=cached['last_modified']
    with requests.Session() as session:
        session.trust_env=False
        with session.get('https://api.met.no/weatherapi/locationforecast/2.0/compact',
            params={'lat':f"{location['latitude']:.4f}",'lon':f"{location['longitude']:.4f}",
                    'altitude':int(site.get('elevation') or 0)},headers=headers,timeout=(4,15)) as response:
            if response.status_code==304:
                if not cached:raise ValueError('Unexpected Met.no 304 without cache')
                result=dict(cached)
            else:
                response.raise_for_status()
                if len(response.content)>2_000_000:raise ValueError('Oversized weather forecast')
                payload=response.json()
                met_points(payload)
                result={'payload':payload,'location':location,'available_at_unix':now}
            expiry=now+3600
            if response.headers.get('Expires'):
                expiry=max(expiry,parsedate_to_datetime(response.headers['Expires']).timestamp())
            result.update(not_before_unix=expiry,last_modified=response.headers.get('Last-Modified',result.get('last_modified')),
                          checked_at_unix=now)
    atomic_json(cache_path,result)
    return result


def fetch_met_latest(site, cache_path):
    """Keep using the last weather payload when the provider is unreachable."""
    try:
        result = dict(fetch_met(site, cache_path))
        result['using_cached_weather'] = False
        return result
    except (requests.RequestException, OSError, ValueError, KeyError, TypeError):
        result = json.loads(Path(cache_path).read_text())
        met_points(result['payload'])
        location = {key: round(float(site[key]), 4) for key in ('latitude', 'longitude')}
        if result.get('location') != location:
            raise ValueError('Ingen sparad väderdata finns för den valda orten')
        result['using_cached_weather'] = True
        return result


def extend_latest_temperature(points, end_timestamp):
    """Continue the last known weather temperature beyond its forecast horizon."""
    values = sorted(points)
    if not values:
        raise ValueError('Väderdata saknas')
    last_ts, last_value = values[-1]
    while last_ts < end_timestamp:
        last_ts += 3600
        values.append((last_ts, last_value))
    return values

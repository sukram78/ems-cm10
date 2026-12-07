"""Direct public Nord Pool day-ahead data; persistent date/area/currency cache.

Returns VAT-exclusive currency/kWh to the unchanged BESS PriceManager.
Wire format checked against the API used by HA's pynordpool client.
"""
import json
import logging
import math
import os
import re
import tempfile
import threading
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from core.bess import time_utils
from core.bess.exceptions import PriceDataUnavailableError,SystemConfigurationError
from core.bess.price_manager import PriceSource

LOGGER=logging.getLogger(__name__)
API='https://dataportal-api.nordpoolgroup.com/api/DayAheadPrices'
MARKET_TZ=ZoneInfo('Europe/Oslo')


def parse_payload(payload,target_date,area,currency):
    """Require an exact, continuous market day, including both DST variants."""
    if (not isinstance(payload,dict) or payload.get('deliveryDateCET')!=target_date.isoformat()
            or payload.get('currency')!=currency or payload.get('market')!='DayAhead'
            or area not in payload.get('deliveryAreas',[])):
        raise ValueError('Nord Pool date, market, area or currency mismatch')
    first=datetime.combine(target_date,datetime.min.time(),MARKET_TZ).astimezone(timezone.utc)
    last=datetime.combine(target_date+timedelta(days=1),datetime.min.time(),MARKET_TZ).astimezone(timezone.utc)
    entries=payload.get('multiAreaEntries')
    expected=int((last-first).total_seconds()/900)
    if not isinstance(entries,list) or len(entries)!=expected:
        raise ValueError('Nord Pool market day is incomplete')
    prices=[]
    cursor=first
    for entry in entries:
        start=datetime.fromisoformat(entry['deliveryStart'].replace('Z','+00:00'))
        end=datetime.fromisoformat(entry['deliveryEnd'].replace('Z','+00:00'))
        if start.utcoffset() is None or end.utcoffset() is None:
            raise ValueError('Nord Pool timestamps require timezone offsets')
        start,end=start.astimezone(timezone.utc),end.astimezone(timezone.utc)
        if start!=cursor or end-start!=timedelta(minutes=15):
            raise ValueError('Nord Pool intervals are duplicated, out of order or discontinuous')
        value=entry['entryPerArea'][area]
        if type(value) not in (int,float) or not math.isfinite(value):
            raise ValueError('Nord Pool price is missing or non-finite')
        prices.append(float(value)/1000)
        cursor=end
    if cursor!=last:raise ValueError('Nord Pool market day boundary mismatch')
    return prices


def download(target_date,area,currency):
    # Separate session: HA authorization/cookies are never forwarded upstream.
    with requests.Session() as session:
        session.trust_env=False
        with session.get(API,params=dict(date=target_date.isoformat(),market='DayAhead',
                         deliveryArea=area,currency=currency),
                         headers={'User-Agent':'CM10-BESS/1.0','Accept':'application/json'},
                         timeout=(4,12),stream=True) as response:
            response.raise_for_status()
            data=bytearray()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data)>2_000_000:raise ValueError('Oversized Nord Pool response')
    return json.loads(data)


class DirectNordpoolSource(PriceSource):
    TOMORROW_EARLIEST = (14, 0, 'Europe/Stockholm')

    def __init__(self,area,currency,cache_dir,fetch=download):
        if not isinstance(area,str) or not re.fullmatch(r'[A-Z0-9_-]{2,12}',area):
            raise SystemConfigurationError(component='Nord Pool',message='A valid explicit price area is required')
        if not isinstance(currency,str) or not re.fullmatch(r'[A-Z]{3}',currency):
            raise SystemConfigurationError(component='Nord Pool',message='An explicit currency is required')
        self.area,self.currency,self.cache_dir,self.fetch=area,currency,Path(cache_dir),fetch
        self._lock=threading.Lock()
        self._status={}

    def status(self):
        return {'source':'nordpool_direct','area':self.area,'currency':self.currency,
                'ha_dependency':False,'dates':dict(self._status)}

    def _cache_path(self,day):
        return self.cache_dir/f'{day.isoformat()}-{self.area}-{self.currency}.json'

    def _store(self,path,envelope):
        self.cache_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
        fd,temporary=tempfile.mkstemp(prefix='.nordpool-',dir=self.cache_dir)
        try:
            with os.fdopen(fd,'w') as stream:
                json.dump(envelope,stream,allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary,path)
        finally:
            if os.path.exists(temporary):os.unlink(temporary)
        # Keep a week of date-specific files; never substitute another day.
        cutoff=time_utils.today()-timedelta(days=7)
        for old in self.cache_dir.glob(f'????-??-??-{self.area}-{self.currency}.json'):
            try:
                if date.fromisoformat(old.name[:10])<cutoff:old.unlink()
            except (ValueError,OSError):pass

    def get_prices_for_date(self,target_date):
        if type(target_date) is not date:raise ValueError('Price date must be a date')
        with self._lock:
            path=self._cache_path(target_date)
            try:
                envelope=json.loads(path.read_text())
                if envelope.get('schema')!=1:raise ValueError('Unsupported price cache schema')
                prices=parse_payload(envelope['payload'],target_date,self.area,self.currency)
                fetched=envelope['fetched_at_utc']
                if datetime.fromisoformat(fetched).utcoffset() is None:raise ValueError('Invalid cache timestamp')
                self._status[str(target_date)]={'status':'ok','via':'local_cache','periods':len(prices),
                                                'fetched_at_utc':fetched}
                return prices
            except (OSError,ValueError,KeyError,TypeError,AttributeError):
                pass
            hour, minute, timezone_name = self.TOMORROW_EARLIEST
            now = time_utils.now().astimezone(ZoneInfo(timezone_name))
            if target_date > now.date():
                first_attempt = datetime.combine(
                    target_date - timedelta(days=1), datetime.min.time(), now.tzinfo
                ).replace(hour=hour, minute=minute)
                if now < first_attempt:
                    raise PriceDataUnavailableError(
                        date=target_date,
                        message=f'Första prishämtning för {target_date} är kl. 14:00 dagen före',
                    )
            try:
                payload=self.fetch(target_date,self.area,self.currency)
                prices=parse_payload(payload,target_date,self.area,self.currency)
                envelope={'schema':1,'fetched_at_utc':datetime.now(timezone.utc).isoformat(),'payload':payload}
                self._store(path,envelope)
                self._status[str(target_date)]={'status':'ok','via':'nordpool_https','periods':len(prices),
                                                'fetched_at_utc':envelope['fetched_at_utc']}
                LOGGER.info('Direct Nord Pool: %s %s %s, %s quarters',target_date,self.area,self.currency,len(prices))
                return prices
            except Exception as exc:
                previous = self._status.get(str(target_date), {})
                self._status[str(target_date)] = {
                    'status': 'unavailable',
                    'error_type': type(exc).__name__,
                    'failed_attempts': previous.get('failed_attempts', 0) + 1,
                }
                raise PriceDataUnavailableError(date=target_date,
                    message=f'Direct Nord Pool prices unavailable for {target_date} ({type(exc).__name__})') from exc

    def perform_health_check(self):
        try:
            prices=self.get_prices_for_date(time_utils.today())
            status,error,value='OK',None,f'{len(prices)} quarters; {self.area}/{self.currency}; direct Nord Pool'
        except PriceDataUnavailableError as exc:
            status,error,value='ERROR',str(exc),'Unavailable'
        return {'component_name':'Direct Nord Pool','description':'CM10 fetches Nord Pool without Home Assistant',
                'is_required':True,'status':status,
                'checks':[{'name':'Direct Nord Pool prices','status':status,'error':error,'value':value}]}

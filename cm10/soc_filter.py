"""Persistent local last-positive SOC; never turn missing data into an empty battery."""
import json
import math
import os
import tempfile
import time
from pathlib import Path

MAX_HOLD_S = 24 * 60 * 60
CHECKPOINT_S = 15 * 60
ALGORITHM = 'last_positive_v1'

def valid_positive(value):
    return not isinstance(value,bool) and isinstance(value,(int,float)) and math.isfinite(value) and 0 < value <= 100

class SocFilter:
    def __init__(self,path,*,clock=time.time):
        self.path=Path(path)
        self.clock=clock
        self.value=None
        self.confirmed=None
        self.saved_at=None
        try:
            state=json.loads(self.path.read_text())
            now=self.clock()
            timestamp=state['last_valid_unix']
            if (state.get('algorithm')==ALGORITHM and state.get('profile')=='growatt_gen4_dn1'
                and valid_positive(state['value']) and isinstance(timestamp,(int,float))
                and not isinstance(timestamp,bool) and math.isfinite(timestamp) and 0 <= now-timestamp <= MAX_HOLD_S):
                self.value=state['value']
                self.confirmed=timestamp
                self.saved_at=timestamp
        except (OSError,ValueError,KeyError,TypeError):
            pass

    def _save(self,now):
        self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        fd,tmp=tempfile.mkstemp(dir=self.path.parent,prefix='.soc-')
        try:
            with os.fdopen(fd,'w') as stream:
                json.dump({'algorithm':ALGORITHM,'profile':'growatt_gen4_dn1','value':self.value,'last_valid_unix':now},stream)
                stream.flush();os.fsync(stream.fileno())
            os.chmod(tmp,0o600)
            os.replace(tmp,self.path)
            self.saved_at=now
        finally:
            if os.path.exists(tmp):os.unlink(tmp)

    def observe(self,raw):
        now=self.clock()
        if isinstance(raw,bool) or not isinstance(raw,(int,float)) or not math.isfinite(raw) or not 0 <= raw <= 100:
            raise ValueError('Invalid raw SOC')
        if raw>0:
            changed=raw!=self.value
            self.value=raw
            self.confirmed=now
            if changed or self.saved_at is None or not 0 <= now-self.saved_at < CHECKPOINT_S:
                self._save(now)
        age=None if self.confirmed is None else now-self.confirmed
        available=valid_positive(self.value) and age is not None and 0 <= age <= MAX_HOLD_S
        return {'algorithm':ALGORITHM,'source':'cm10_rs485','raw':raw,
            'value':self.value if available else None,
            'status':('live' if raw>0 else 'held') if available else 'unavailable',
            'last_valid_unix':self.confirmed,'last_valid_age_s':round(age,3) if age is not None else None,
            'max_hold_s':MAX_HOLD_S}

def require_filtered_soc(snapshot,*,now=None):
    """Validate filter provenance/age in addition to the snapshot's serial freshness."""
    state=snapshot.get('soc_filter',{})
    if not isinstance(state,dict):
        raise ValueError('Invalid local SOC filter metadata')
    raw=snapshot['values']['battery_soc']
    now=time.time() if now is None else now
    if (state.get('algorithm')!=ALGORITHM or state.get('source')!='cm10_rs485'
        or state.get('status') not in ('live','held') or not valid_positive(state.get('value'))
        or state.get('raw')!=raw):
        raise ValueError('No valid locally filtered SOC')
    timestamp=state.get('last_valid_unix')
    if (isinstance(timestamp,bool) or not isinstance(timestamp,(int,float)) or not math.isfinite(timestamp)
        or not 0 <= now-timestamp <= MAX_HOLD_S):
        raise ValueError('Locally filtered SOC is expired or has an invalid timestamp')
    if state['status']=='live' and (raw<=0 or state['value']!=raw):
        raise ValueError('Live SOC does not match the raw reading')
    if state['status']=='held' and raw!=0:
        raise ValueError('Held SOC requires a zero raw reading')
    return state['value']

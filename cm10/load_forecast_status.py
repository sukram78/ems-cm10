"""Bounded public status for the independent pilot; never triggers training."""
import json
from datetime import datetime,timezone
from pathlib import Path

LEARNING_STATUSES = frozenset(("collecting", "learning"))


def read_status(path='/data/load-forecast/latest.json',now=None,active=False):
    now=now or datetime.now(timezone.utc)
    try:
        path=Path(path)
        if path.stat().st_size>2_000_000:raise ValueError('Oversized pilot result')
        data=json.loads(path.read_text())
        if not isinstance(data,dict) or data.get('schema')!=1:raise ValueError('Invalid pilot result')
        generated=datetime.fromisoformat(data['generated_at'])
        if generated.utcoffset() is None:raise ValueError('Missing forecast timezone')
        age=(now-generated).total_seconds()
        if age< -60:raise ValueError('Future forecast timestamp')
        data['age_seconds']=max(0,round(age))
        if age>9000 and data['status'] not in LEARNING_STATUSES:data['status']='stale'
        data['control_enabled']=bool(active and data['status'] not in LEARNING_STATUSES)
        return data
    except FileNotFoundError:
        return {'status':'collecting','control_enabled':False}
    except (OSError,ValueError,KeyError,TypeError):
        return {'status':'unavailable','control_enabled':False,'reason':'Pilot data could not be read'}

"""Read exact, date-specific consumption forecasts produced locally on CM10."""
import json
import math
from datetime import datetime
from pathlib import Path
from core.bess import time_utils

FORECAST_PATH = Path('/data/load-forecast/latest.json')


def read_day(day=None, path=FORECAST_PATH):
    day = day or time_utils.today()
    data = json.loads(Path(path).read_text())
    if data.get('schema') != 1:
        raise ValueError('Ogiltig lokal förbrukningsprognos')
    values = data.get('consumption_profiles', {}).get(day.isoformat())
    expected = time_utils.get_period_count(day)
    if not isinstance(values, list) or len(values) != expected:
        raise ValueError(f'Förbrukningsprognos saknas för {day.isoformat()}')
    if any(type(value) not in (int, float) or not math.isfinite(value) or value < 0 for value in values):
        raise ValueError('Förbrukningsprognosen innehåller ogiltiga värden')
    return list(values)

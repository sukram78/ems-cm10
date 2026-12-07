"""Small temperature-aware load pilot. No BESS control or network side effects.

The baseline uses clock-quarter means of the preceding seven completed days.
Weather fitting estimates energy from paired load and temperature history.
Version 2 distributes that energy using the baseline quarter pattern.
All training cuts use strictly earlier days.
"""
import math
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo

import numpy as np

TZ=ZoneInfo('Europe/Stockholm')


def local_day(ts):return datetime.fromtimestamp(ts,TZ).date()
def quarter(ts):
    stamp=datetime.fromtimestamp(ts,TZ)
    return stamp.hour*4+stamp.minute//15


def usable_days(rows,before):
    grouped={}
    for row in rows:
        day=local_day(row['ts'])
        if day<before and math.isfinite(row['kwh']) and row['kwh']>=0:
            grouped.setdefault(day,[]).append(row)
    # Match the current baseline's minimum half-day requirement; no gaps = 0.
    return {day:data for day,data in grouped.items() if len(data)>=48}


def baseline_profile(rows,before):
    days=usable_days(rows,before)
    selected=sorted(day for day in days if day>=before-timedelta(days=7))
    if len(selected)<3:raise ValueError('At least three covered historical days are required')
    profile=[]
    for slot in range(96):
        daily=[]
        for day in selected:
            values=[row['kwh'] for row in days[day] if quarter(row['ts'])==slot]
            if values:daily.append(sum(values)/len(values))
        if not daily:raise ValueError('Historical clock quarter has no coverage')
        profile.append(sum(daily)/len(daily))
    return profile,selected


def heating(temp):return max(0.0,18.0-temp)


def fit_weather(rows,before,feature='temperature_6h'):
    days=usable_days(rows,before)
    selected=sorted(day for day in days if day>=before-timedelta(days=28))
    records=[row for day in selected for row in days[day]
             if row.get(feature) is not None and math.isfinite(row[feature])]
    counts={day:sum(local_day(row['ts'])==day for row in records) for day in selected}
    covered_days=sorted(day for day,count in counts.items() if count>=48)
    records=[row for row in records if local_day(row['ts']) in covered_days]
    if len(covered_days)<3 or len(records)<192:
        raise ValueError('Too little paired temperature/load history')
    x=np.asarray([heating(row[feature]) for row in records])
    y=np.asarray([row['kwh']*4 for row in records])
    groups=np.asarray([quarter(row['ts'])//4 for row in records])
    weights=np.ones(len(records))
    beta=0.0
    variation=0.0
    for _ in range(8):
        xbar=np.zeros(24)
        ybar=np.zeros(24)
        for hour in range(24):
            mask=groups==hour
            if mask.any():
                xbar[hour]=np.average(x[mask],weights=weights[mask])
                ybar[hour]=np.average(y[mask],weights=weights[mask])
        dx=x-xbar[groups]
        dy=y-ybar[groups]
        variation=float(np.sqrt(np.mean(dx*dx)))
        # Weak regularization and nonnegative heating response. A negative
        # empirical relation is not evidence that heating rises with warmth.
        beta=max(0.0,float(np.sum(weights*dx*dy)/(np.sum(weights*dx*dx)+1.0)))
        residual=dy-beta*dx
        scale=max(0.05,float(np.median(np.abs(residual-np.median(residual)))*1.4826))
        weights=np.minimum(1.0,1.5*scale/np.maximum(np.abs(residual),1e-9))
    if variation<0.5:raise ValueError('Too little within-clock temperature variation')
    mean_heating=[]
    reference_load=[]
    for slot in range(96):
        reference=[row for row in records
                   if local_day(row['ts'])>=before-timedelta(days=7) and quarter(row['ts'])==slot]
        samples=[heating(row[feature]) for row in reference]
        if not samples:raise ValueError('Temperature coverage missing for a clock quarter')
        mean_heating.append(sum(samples)/len(samples))
        intercept=float(np.median([row['kwh']-beta*0.25*heating(row[feature]) for row in reference]))
        reference_load.append(intercept+beta*0.25*mean_heating[-1])
    return {'coefficient_kw_per_c':beta,'mean_heating_by_quarter':mean_heating,
            'reference_load_by_quarter':reference_load,
            'training_days':len(covered_days),'training_periods':len(records),
            'temperature_variation_c':variation,'feature':feature,
            'training_temperature_min_c':min(row[feature] for row in records),
            'training_temperature_max_c':max(row[feature] for row in records),
            'quality':'initial' if len(covered_days)<14 else 'more_history_available',
            'training_last_date':str(covered_days[-1]),
            'note':'Empirical whole-house association; not a separately measured heat-pump model'}


def estimate(profile,model,ts,temperature):
    slot=quarter(ts)
    base=profile[slot]
    if model['coefficient_kw_per_c']==0:return base,base
    correction=model['coefficient_kw_per_c']*0.25*(heating(temperature)-model['mean_heating_by_quarter'][slot])
    return base,max(0.0,model['reference_load_by_quarter'][slot]+correction)


def distribute_weather_total(baseline, weather):
    """Preserve the seven-day quarter pattern at the weather model's total.

    Both inputs are forecasts available at issue time. The same additive
    adjustment applies to each quarter, with a floor at zero.
    """
    if len(baseline) != len(weather) or not baseline:
        raise ValueError("Matching nonempty forecast intervals required")
    if any(not math.isfinite(v) or v < 0 for v in [*baseline, *weather]):
        raise ValueError("Forecast energies must be finite and nonnegative")
    target = sum(weather)
    if target == 0:
        return [0.0] * len(baseline)
    low, high = -max(baseline), target / len(baseline)
    for _ in range(48):
        shift = (low + high) / 2
        if sum(max(0.0, value + shift) for value in baseline) < target:
            low = shift
        else:
            high = shift
    return [max(0.0, value + (low + high) / 2) for value in baseline]


def redistribute_forecast(forecast):
    """Adjust each local day's issued intervals without inventing missing data."""
    days = {}
    for row in forecast:
        day = datetime.fromisoformat(row['timestamp']).astimezone(TZ).date()
        days.setdefault(day, []).append(row)
    for rows in days.values():
        if any(row['weather_kwh'] is None for row in rows):
            for row in rows:
                row['weather_kwh'] = None
            continue
        adjusted = distribute_weather_total(
            [row['baseline_kwh'] for row in rows],
            [row['weather_kwh'] for row in rows],
        )
        for row, value in zip(rows, adjusted):
            row['weather_kwh'] = value


def hindcast(rows,feature='temperature_6h',*,preserve_profile=False):
    """Expanding chronological folds; holdout temperatures are observed.

    This diagnoses a temperature relationship, not real forecast accuracy.
    Future archived forecasts must be scored separately after their targets pass.
    """
    days=sorted({local_day(row['ts']) for row in rows})
    folds=[]
    base_errors=[]
    candidate_errors=[]
    for day in days:
        try:
            profile,_=baseline_profile(rows,day)
            model=fit_weather(rows,day,feature)
        except ValueError:continue
        actual=[row for row in rows if local_day(row['ts'])==day and row.get(feature) is not None]
        if len(actual)<48:continue
        predictions=[]
        for row in actual:
            base,candidate=estimate(profile,model,row['ts'],row[feature])
            predictions.append((base,candidate))
        candidates = [p[1] for p in predictions]
        if preserve_profile:
            candidates = distribute_weather_total([p[0] for p in predictions], candidates)
        b_errors=[abs(p[0]-row['kwh']) for p,row in zip(predictions,actual)]
        w_errors=[abs(value-row['kwh']) for value,row in zip(candidates,actual)]
        base_errors.extend(b_errors)
        candidate_errors.extend(w_errors)
        folds.append({'date':str(day),'quarters':len(actual),'training_last_date':model['training_last_date'],
                      'baseline_mae_kwh':sum(b_errors)/len(b_errors),
                      'candidate_mae_kwh':sum(w_errors)/len(w_errors)})
    return {'kind':'chronological_hindcast_with_observed_temperature','folds':folds,
            'baseline_mae_kwh':sum(base_errors)/len(base_errors) if base_errors else None,
            'candidate_mae_kwh':sum(candidate_errors)/len(candidate_errors) if candidate_errors else None,
            'actual_future_weather_forecast_accuracy_proven':False}


def future_periods(now,hours=48):
    start=(int(now.timestamp())//900+1)*900
    return list(range(start,start+hours*3600,900))

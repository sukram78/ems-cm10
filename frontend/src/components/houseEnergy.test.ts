import { describe, expect, it } from 'vitest';
import { freshTelemetry, measuredEnergy, stockholmDay } from './houseEnergy';

const now = new Date('2026-11-08T17:00:00Z');
const actual = { dataSource: 'actual', solarProduction: { value: 2 }, homeConsumption: { value: 3 }, gridImported: { value: 4 }, gridExported: { value: 1 } };

describe('live energy data', () => {
  it('excludes forecasts and reports missing history instead of treating it as measured', () => {
    const result = measuredEnergy([actual, { ...actual, dataSource: 'predicted', solarProduction: { value: 100 } }, { dataSource: 'missing' }], '2026-11-08', now);
    expect(result).toEqual({ solar: 2, home: 3, net: 3, incomplete: true });
  });
  it('keeps an absent or invalid measurement unknown', () => {
    expect(measuredEnergy([{ ...actual, solarProduction: undefined, gridImported: { value: NaN } }], '2026-11-08', now)).toMatchObject({ solar: null, net: null, home: 3 });
    expect(measuredEnergy([{ ...actual, dataSource: 'predicted' }], '2026-11-08', now)).toBeNull();
  });
  it('does not carry yesterday into the new Stockholm day', () => {
    const midnight = new Date('2026-11-08T23:01:00Z');
    expect(stockholmDay(midnight)).toBe('2026-11-09');
    expect(measuredEnergy([actual], '2026-11-08', midnight)).toBeNull();
  });
  it('accepts fresh measurements only, including when the browser stops fetching', () => {
    const timestamp = '2026-11-08T17:00:00Z';
    expect(freshTelemetry('ok', timestamp, now.getTime() + 14000)).toBe(true);
    expect(freshTelemetry('ok', timestamp, now.getTime() + 16000)).toBe(false);
    expect(freshTelemetry('unavailable', timestamp, now.getTime())).toBe(false);
    expect(freshTelemetry('ok', undefined, now.getTime())).toBe(false);
  });
});

import { describe, expect, it } from 'vitest';
import { buildForecastChartData } from '../ForecastComparisonCharts';
import type { SnapshotComparison } from '../../types';

const fv = (value: number) => ({ value, display: `${value}`, unit: 'kWh', text: `${value} kWh` });

describe('selected forecast timeline', () => {
  it('shows future predictions and leaves missing and future actuals absent', () => {
    const predictedPeriods = [0, 1, 2, 95].map(period => ({
      period, solarProduction: fv(1), homeConsumption: fv(2),
      batteryCharged: fv(3), batteryDischarged: fv(0.5),
      gridImported: fv(4), gridExported: fv(0),
    }));
    const comparison = {
      predictedPeriods,
      periodDeviations: [{ period: 0, actualSolar: fv(0), actualConsumption: fv(1),
        actualBatteryAction: fv(-1), actualGridImport: fv(0), actualGridExport: fv(0) }],
    } as SnapshotComparison;
    const points = buildForecastChartData(comparison);
    expect(points[0].actualSolar).toBe(0);
    expect(points[0].predictedSolar).toBe(1);
    expect(points.slice(1).every(p => p.actualSolar === null && p.actualBattery === null)).toBe(true);
    expect(points.at(-1)?.periodNum).toBe(95);
    expect(points.at(-1)?.predictedConsumption).toBe(2);
    expect(points.at(-1)?.predictedBattery).toBe(2.5);
  });
});

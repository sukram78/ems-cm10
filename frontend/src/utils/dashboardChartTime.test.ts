import { expect, it } from 'vitest';
import { dashboardHourTicks, formatDashboardHour, periodAfterBoundary } from './dashboardChartTime';

it('selects the quarter starting at the cursor, including midnight', () => {
  const points = [{ hour: 23.75 }, { hour: 24 }, { hour: 24.25 }];
  expect(periodAfterBoundary(points, 23.75, 0.25)).toBe(points[1]);
  expect(periodAfterBoundary(points, 24, 0.25)).toBe(points[2]);
  expect(periodAfterBoundary(points, 24.25, 0.25)).toBeUndefined();
});

it('keeps the tick at midnight on a 23-hour day and labels from the period timestamp', () => {
  expect(dashboardHourTicks(23, 47)).toContain(23);
  expect(formatDashboardHour(4, 23, 47, 'quarter-hourly', '2026-03-29T05:00:00+02:00')).toBe('05:00');
  expect(formatDashboardHour(23, 23, 47, 'quarter-hourly')).toBe('00:00');
});

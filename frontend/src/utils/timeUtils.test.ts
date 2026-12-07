import { describe, expect, it } from 'vitest';
import { periodToTimeString, periodToEndTime } from './timeUtils';

describe('local clock labels on transition days', () => {
  it('uses source timestamps for the repeated hour and final quarter', () => {
    expect(periodToTimeString(12, 'quarter-hourly', '2026-10-25T02:00:00+01:00')).toBe('02:00');
    expect(periodToTimeString(99, 'quarter-hourly', '2026-10-25T23:45:00+01:00')).toBe('23:45');
    expect(periodToEndTime(99, 'quarter-hourly', '2026-10-25T23:45:00+01:00')).toBe('-23:59');
  });
  it('skips the nonexistent spring hour', () => {
    expect(periodToTimeString(8, 'quarter-hourly', '2026-03-29T03:00:00+02:00')).toBe('03:00');
  });
});

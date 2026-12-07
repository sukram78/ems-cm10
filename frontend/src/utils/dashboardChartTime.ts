import { DataResolution } from '../hooks/useUserPreferences';
import { periodToTimeString } from './timeUtils';

export function dashboardHourTicks(todayHours: number, end: number): number[] {
  const step = 2;
  const ticks = new Set<number>([0, todayHours, end]);
  for (const [start, stop] of [[0, todayHours], [todayHours, end]]) {
    for (let hour = start; hour < stop; hour += step) ticks.add(hour);
  }
  return [...ticks].sort((a, b) => a - b);
}

export function formatDashboardHour(
  hour: number,
  todayHours: number,
  end: number,
  resolution: DataResolution,
  timestamp?: string,
): string {
  const dayHour = hour >= todayHours && end > todayHours ? hour - todayHours : hour;
  if (hour === end && dayHour >= 23 && dayHour <= 25) return '00:00';
  return periodToTimeString(Math.round(dayHour * (resolution === 'quarter-hourly' ? 4 : 1)), resolution, timestamp);
}

// A cursor at a period boundary selects the interval beginning there.
export function periodAfterBoundary<T extends { hour: number }>(points: T[], boundary: number, duration: number): T | undefined {
  return points.find(point => Math.abs(point.hour - boundary - duration) < 1e-6);
}

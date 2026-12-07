import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { BatteryLevelChart, getBatteryChartPrice } from '../BatteryLevelChart';
import type { HourlyData } from '../../types';

// Give the real Recharts renderer a layout size in jsdom.
vi.mock('recharts', async (importOriginal) => ({
  ...await importOriginal<typeof import('recharts')>(),
  ResponsiveContainer: ({ children }: { children: React.ReactElement }) =>
    React.cloneElement(children, { width: 800, height: 320 } as any),
}));

const fv = (value: number, unit = 'SEK') => ({ value, display: `${value}`, unit, text: `${value} ${unit}` });
const periods = (prices: number[]): HourlyData[] => prices.map((price, period) => ({
  period, dataSource: 'predicted', batteryAction: fv(0, 'kWh'),
  batterySocEnd: fv(50, '%'), buyPrice: fv(price),
}));

describe('Battery SOC chart electricity price', () => {
  it('draws an actual SVG price curve and labels its separate scale', () => {
    const { container } = render(<BatteryLevelChart hourlyData={periods([1, 0, -1])}
      tomorrowData={periods([2, 3])} settings={{}} resolution="quarter-hourly" />);
    const curve = container.querySelector('.electricity-price-line .recharts-line-curve');
    expect(curve).not.toBeNull();
    expect(curve?.getAttribute('d')).toContain('M');
    expect(screen.getByText('Elpris (SEK/kWh)')).toBeInTheDocument();
  });

  it('keeps zero and negative prices, but leaves genuinely missing data absent', () => {
    expect(getBatteryChartPrice(fv(0))).toBe(0);
    expect(getBatteryChartPrice(fv(-1.25))).toBe(-1.25);
    expect(getBatteryChartPrice(2)).toBe(2);
    for (const value of [undefined, null, { value: null }, NaN, Infinity]) {
      expect(getBatteryChartPrice(value)).toBeNull();
    }
  });
});

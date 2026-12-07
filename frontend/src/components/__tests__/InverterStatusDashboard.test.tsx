import { render, screen } from '@testing-library/react';
import { describe, it, expect } from 'vitest';
import { BatteryEnergyCells } from '../InverterStatusDashboard';

const group = {
  startTime: '00:00', endTime: '00:14', dominantIntent: 'GRID_CHARGING',
  intentCounts: { GRID_CHARGING: 1 }, periodCount: 1, durationMinutes: 15,
  chargePowerRate: 100, dischargePowerRate: 0, gridCharge: true,
  socDeltaKwh: 0, batteryCharged: 1.5, batteryDischarged: 0,
  solarToBattery: 1, gridToBattery: 0.5, dataSource: 'predicted',
};
function show(overrides = {}) {
  return render(<table><tbody><tr><BatteryEnergyCells group={{ ...group, ...overrides }} cell="" /></tr></tbody></table>);
}
describe('schedule energy display', () => {
  it('shows solar and total charging despite unchanged rounded SOC', () => {
    show();
    expect(screen.getByText('1.00 kWh')).toBeInTheDocument();
    expect(screen.getByText('+1.50 kWh')).toBeInTheDocument();
    expect(screen.getByText('From grid: 0.50 kWh')).toBeInTheDocument();
    expect(screen.getByText('Predicted')).toBeInTheDocument();
  });
  it('shows actual discharge independently of planned intent', () => {
    show({ batteryCharged: 0, batteryDischarged: 0.27, solarToBattery: 0, gridToBattery: 0, dataSource: 'actual' });
    expect(screen.getByText('−0.27 kWh')).toBeInTheDocument();
    expect(screen.getByText('Actual')).toBeInTheDocument();
    expect(screen.getByText('Solar/grid split estimated')).toBeInTheDocument();
  });
  it('distinguishes zero from missing data', () => {
    const view = show({ batteryCharged: 0, batteryDischarged: 0, solarToBattery: 0, gridToBattery: 0 });
    expect(screen.getAllByText('0.00 kWh')).toHaveLength(2);
    view.unmount();
    show({ batteryCharged: null, batteryDischarged: null, solarToBattery: null, gridToBattery: null, dataSource: 'unavailable' });
    expect(screen.getAllByText('Unavailable')).toHaveLength(2);
    expect(screen.queryByText('0.00 kWh')).not.toBeInTheDocument();
  });
});

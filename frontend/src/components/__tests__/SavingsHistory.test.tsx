import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, it, expect } from 'vitest';
import SavingsHistory from '../SavingsHistory';
import api from '../../lib/api';
vi.mock('../../lib/api', () => ({default: {get: vi.fn()}}));
it('shows accumulated costs, uncertainty and range requests', async () => {
  const totals = {actualPeriods: 1, pricedPeriods: 1, unpricedPeriods: 0, missingPeriods: 191,
    unverifiedComparisonPeriods: 1, importEur: 2, exportEur: 0, gridCost: 2,
    gridOnlyCost: 5, solarOnlyCost: 4, batteryCycleCost: .5, savingsVsGridOnly: 3, auxiliaryCorrectionKwh: .075, auxiliaryObservedMinutes: 15, electricityCost: 1.2, networkTaxCost: .8, unallocatedImportCost: 0, splitPricePeriods: 1};
  vi.mocked(api.get).mockResolvedValue({data: {startDate:'2026-10-17',endDate:'2026-10-18',currency:'SEK',
    totals, days:[{date:'2026-10-17',totals}]}});
  render(<SavingsHistory />);
  expect((await screen.findAllByText('3.00 SEK')).length).toBeGreaterThan(0);
  expect(screen.getByText(/network\/tax 0.80 SEK/)).toBeTruthy();
  expect(screen.getByText(/191 missing/)).toBeTruthy();
  expect(screen.getByText(/can still overstate savings/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText('History start'), {target:{value:'2026-10-01'}});
  fireEvent.click(screen.getByText('Show history'));
  await waitFor(() => expect(api.get).toHaveBeenLastCalledWith('/api/savings/history',
    {params:{start:'2026-10-01',end:'2026-10-18'}}));
});

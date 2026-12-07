import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import ReportProblemModal from '../ReportProblemModal';
import * as reportProblemLib from '../../lib/reportProblem';
import api from '../../lib/api';

vi.mock('../../lib/api', () => ({ default: { get: vi.fn() } }));
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe('ReportProblemModal', () => {
  it('keeps downloads and close control after moving RS485 history to diagnostics', async () => {
    vi.mocked(api.get).mockResolvedValue({ data: { rs485_history: [{ day: '2026-11-26', kind: 'timeout', polls: 7, incidents: 2 }] } });
    const close = vi.fn();
    render(<ReportProblemModal open onClose={close} />);
    expect(screen.queryByRole('region', {name:'RS485-felhistorik'})).toBeNull();
    expect(api.get).not.toHaveBeenCalled();
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(screen.queryByRole('button', { name: /file github issue|cancel|avbryt/i })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Stäng' }));
    expect(close).toHaveBeenCalledOnce();
  });

  it('includes the problem description when downloading diagnostic data', async () => {
    vi.mocked(api.get).mockResolvedValue({ data: { rs485_history: [] } });
    const download = vi.spyOn(reportProblemLib, 'downloadDebugBundle').mockResolvedValue('ems-debug.md');
    render(<ReportProblemModal open onClose={vi.fn()} initialTitle="Timeout" initialDescription="Repeated failure" />);
    fireEvent.click(screen.getByRole('button', { name: 'Ladda ned diagnostik' }));
    await waitFor(() => expect(download).toHaveBeenCalledWith({ title: 'Timeout', description: 'Repeated failure' }));
    expect(await screen.findByText('Sparad som ems-debug.md')).toBeTruthy();
  });
});

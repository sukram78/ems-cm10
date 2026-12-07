import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import SystemHealth from '../SystemHealth';
import api from '../../lib/api';

vi.mock('../../lib/api', () => ({ default: { get: vi.fn() } }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const health = (failed=false) => ({timestamp:'2026-12-03T20:00:00Z', checks:[{
  name:'RS485-kommunikation',description:'',required:true,status:failed?'ERROR':'OK',
  checks:[{name:'Kontakt med växelriktaren',status:failed?'ERROR':'OK',
    displayValue:failed?'Ingen giltig data':'Ansluten',error:null}]
}]});

describe('CM10 diagnostics', () => {
  it('updates connection status and values instead of keeping a stale green check', async () => {
    vi.mocked(api.get).mockResolvedValueOnce({data:health()}).mockResolvedValueOnce({data:health(true)});
    render(<SystemHealth />);
    fireEvent.click(await screen.findByRole('button',{name:/RS485-kommunikation/}));
    expect(await screen.findByText('Ansluten')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button',{name:'Uppdatera'}));
    expect(await screen.findByText('Ingen giltig data')).toBeInTheDocument();
    expect(screen.queryByText('Ansluten')).not.toBeInTheDocument();
  });
});

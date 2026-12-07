export interface EnergyPeriod {
  dataSource?: string;
  timestamp?: string | null;
  solarProduction?: unknown;
  homeConsumption?: unknown;
  gridImported?: unknown;
  gridExported?: unknown;
}

export function finiteValue(value: unknown): number | null {
  const raw = typeof value === 'object' && value !== null && 'value' in value ? value.value : value;
  return typeof raw === 'number' && Number.isFinite(raw) ? raw : null;
}

export function stockholmDay(date: Date): string {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/Stockholm', year: 'numeric', month: '2-digit', day: '2-digit' }).format(date);
}

// Only completed, measured intervals belong in an accumulated energy figure.
// Missing values stay unknown; they must never silently become zero.
export function measuredEnergy(periods: EnergyPeriod[], date: string | undefined, now = new Date()) {
  if (date !== stockholmDay(now)) return null;
  const actual = periods.filter(p => p.dataSource === 'actual');
  if (!actual.length) return null;
  const sum = (key: 'solarProduction' | 'homeConsumption' | 'gridImported' | 'gridExported') => {
    const values = actual.map(p => finiteValue(p[key]));
    return values.every((v): v is number => v !== null && v >= 0) ? values.reduce((a, b) => a + b, 0) : null;
  };
  const imported = sum('gridImported');
  const exported = sum('gridExported');
  return {
    solar: sum('solarProduction'), home: sum('homeConsumption'),
    net: imported !== null && exported !== null ? imported - exported : null,
    incomplete: periods.some(p => p.dataSource === 'missing'),
  };
}

export function freshTelemetry(status: string | undefined, timestamp: string | undefined, now: number): boolean {
  const time = timestamp ? Date.parse(timestamp) : NaN;
  return status === 'ok' && Number.isFinite(time) && now - time >= -5000 && now - time <= 15000;
}

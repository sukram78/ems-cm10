import React, { useEffect, useState } from 'react';
import { ResponsiveContainer, ComposedChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend } from 'recharts';
import api from '../lib/api';

type Point = { timestamp: string; baseline_kwh: number; weather_kwh: number | null;
  temperature_c: number | null };
type Scores = Partial<Record<'baseline' | 'weather', number>>;
type Evaluation = { scored_quarters?: number; baseline_mae_kwh?: number | null; candidate_mae_kwh?: number | null;
  two_way?: { quarters: number; days: number; quarter_mae_kwh: Scores; day_mae_kwh: Scores };
  folds?: { date: string; quarters: number }[] };
type Pilot = {
  status: string; control_enabled?: boolean; weather_stale?: boolean; generated_at?: string; reason?: string; baseline_days?: number; model_version?: string;
  tomorrow?: { date: string; baseline_kwh: number | null; weather_kwh: number | null;  };
  model_variants?: Record<string, { model?: { training_days: number; coefficient_kw_per_c: number }; hindcast?: Evaluation }>;
  archived_forecast_evaluation?: Evaluation; forecast?: Point[];
  previous_model_evaluation?: Evaluation;
};
const numeric = (value: number | null | undefined, digits = 1) =>
  value == null ? '—' : value.toLocaleString('sv-SE', { maximumFractionDigits: digits, minimumFractionDigits: digits });
const localTime = (value: string | number) => new Date(value).toLocaleString('sv-SE', {
  timeZone: 'Europe/Stockholm', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
});

function ComparisonTable({ scores }: { scores: NonNullable<Evaluation['two_way']> }) {
  return <>
    <p className="text-sm mt-2">{scores.quarters} kvartar · {scores.days} hela dygn</p>
    <div className="overflow-x-auto">
      <table className="mt-3 w-full text-sm text-left">
        <thead><tr><th scope="col">Prognos</th><th scope="col">Fel per kvart (kWh)</th><th scope="col">Fel per dygn (kWh)</th></tr></thead>
        <tbody>{([
          ['baseline', 'Referensprofil'],
          ['weather', 'Väderanpassad'],
        ] as const).map(([key, label]) => <tr key={key}>
          <th scope="row" className="py-1 font-normal">{label}</th>
          <td>{numeric(scores.quarter_mae_kwh[key], 3)}</td>
          <td>{numeric(scores.day_mae_kwh[key], 2)}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </>;
}

export default function LoadForecastPage() {
  const [data, setData] = useState<Pilot | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let active = true;
    const refresh = () => api.get('/api/cm10/load-forecast')
      .then(({ data }) => { if (active) { setData(data); setError(false); } })
      .catch(() => { if (active) setError(true); });
    refresh();
    const timer = window.setInterval(refresh, 60000);
    return () => { active = false; window.clearInterval(timer); };
  }, []);
  const fitted = data?.model_variants?.temperature_6h?.model;
  const historical = data?.model_variants?.temperature_6h?.hindcast;
  const actual = data?.archived_forecast_evaluation;
  const comparison = actual?.two_way;
  const previous = data?.previous_model_evaluation?.two_way;
  const chart = (data?.forecast || []).filter(row => new Date(row.timestamp).getTime() >= Date.now()-900000 && new Date(row.timestamp).getTime() <= Date.now()+48*3600000).map(row => ({ time: new Date(row.timestamp).getTime(),
    baseline: row.baseline_kwh * 4, weather: row.weather_kwh == null ? null : row.weather_kwh * 4,
    temperature: row.temperature_c }));
  const unavailable = error || ['unavailable', 'stale'].includes(data?.status || '');
  const learning = ['collecting', 'learning'].includes(data?.status || '');
  return <div className="max-w-6xl mx-auto py-6 space-y-6 text-gray-900 dark:text-gray-100">
    <div>
      <div className="flex items-center gap-3 flex-wrap"><h2 className="text-xl font-semibold">Förbrukningsprognos</h2>
        <span className="text-xs font-medium rounded-full px-3 py-1 bg-teal-100 text-teal-900 dark:bg-teal-900 dark:text-teal-100">Väderprognos</span></div>
      <p className="mt-2 text-sm text-gray-600 dark:text-gray-300">Förbrukning från CM10 · väderdata från MET Norway.</p>
    </div>
    {learning && <p className="text-sm text-gray-600 dark:text-gray-300">Samlar historik · Load First</p>}
    {data?.weather_stale && <p className="text-sm text-amber-700 dark:text-amber-300">Senaste sparade väderdata används.</p>}
    {unavailable && <div role="alert" className="rounded-xl bg-red-50 dark:bg-red-950/30 border border-red-300 p-4 text-sm">
      {data?.status === 'stale' ? 'Prognosen är äldre än väntat och behöver uppdateras.' : 'Förbrukningsprognosen är tillfälligt otillgänglig.'}
      {data?.reason && <p className="mt-1">{data.reason}</p>}
    </div>}
    <div className="grid gap-4">
      {[['Väderanpassad · imorgon', `${numeric(data?.tomorrow?.weather_kwh)} kWh`]].map(([label, value]) =>
        <div key={label} className="rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-5">
          <p className="text-sm text-gray-500 dark:text-gray-400">{label}</p><p className="mt-2 text-2xl font-semibold">{value}</p>
        </div>)}
    </div>
    {chart.length > 0 && <section className="rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4 sm:p-6">
      <h2 className="font-semibold">Kommande 48 timmar</h2>
      <p className="text-sm text-gray-500 mt-1">Genomsnittlig effekt per kvart och prognostiserad utetemperatur.</p>
      <div className="h-80 mt-5"><ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={chart} margin={{ left: 0, right: 0, top: 10, bottom: 5 }}>
          <CartesianGrid strokeDasharray="3 3" opacity={0.25} />
          <XAxis dataKey="time" type="number" domain={['dataMin', 'dataMax']} scale="time"
            tickFormatter={value => new Date(value).toLocaleString('sv-SE', { timeZone: 'Europe/Stockholm', day: 'numeric', hour: '2-digit' })}
            minTickGap={45} />
          <YAxis yAxisId="power" unit=" kW" width={65} domain={[0, 'auto']} />
          <YAxis yAxisId="temperature" orientation="right" unit="°C" width={50} />
          <Tooltip labelFormatter={label => localTime(Number(label))}
            formatter={(value, name) => [typeof value === 'number' ? numeric(value, 2) : value, name]} />
          <Legend />
          <Line yAxisId="power" type="stepAfter" dataKey="weather" name="Väderanpassad (kW)" stroke="#0d9488" dot={false} strokeWidth={2} connectNulls={false} />
          <Line yAxisId="temperature" type="linear" dataKey="temperature" name="Utetemperatur (°C)" stroke="#d97706" strokeDasharray="5 5" dot={false} />
        </ComposedChart>
      </ResponsiveContainer></div>
    </section>}
    <div className="grid md:grid-cols-2 gap-4">
      <section className="rounded-xl border border-gray-200 dark:border-gray-700 p-5">
        <h2 className="font-semibold">Historiskt jämförelsetest</h2>
        <p className="text-sm mt-2 text-gray-600 dark:text-gray-300">Träning sker på tidigare dagar. Testet använder arkiverad väderdata.</p>
        {historical?.baseline_mae_kwh != null && historical?.candidate_mae_kwh != null
          ? <p className="mt-3">Genomsnittligt effektfel: <strong>{numeric(historical.baseline_mae_kwh * 4000, 0)} W → {numeric(historical.candidate_mae_kwh * 4000, 0)} W</strong>
            <span className="block text-xs text-gray-500 mt-1">Referensprofil → vädermodell, {historical.folds?.length || 0} testdygn.</span></p>
          : <p className="mt-3 text-sm">Mer sammanhängande historik behövs för jämförelsen.</p>}
      </section>
      <section className="rounded-xl border border-gray-200 dark:border-gray-700 p-5">
        <h2 className="font-semibold">Prognosernas träffsäkerhet</h2>
        <p className="text-sm mt-2">Båda jämförs på samma uppmätta kvartar. Varje prognos sparades minst 24 timmar före kvarten. Dygnsfelet beräknas när alla kvartar i dygnet finns.</p>
        {comparison?.quarters
          ? <ComparisonTable scores={comparison} />
          : <p className="text-sm mt-2 text-gray-600 dark:text-gray-300">Samlar utfall för den aktuella modellversionens sparade prognoser.</p>}
        {!!previous?.quarters && <details className="mt-4 text-sm">
          <summary className="cursor-pointer font-medium">Tidigare modell</summary>
          <ComparisonTable scores={previous} />
        </details>}
      </section>
    </div>
    <p className="text-xs text-gray-500 dark:text-gray-400">Sex timmars temperaturmedelvärde · vind och molnighet ingår ännu inte som egna modellvariabler.
      {data?.generated_at && <> Uppdaterad {localTime(data.generated_at)}.</>} Uppdateras ungefär varje timme.
      {' '}Väderdata: <a className="underline" href="https://www.met.no/" target="_blank" rel="noreferrer">MET Norway</a>
      {' '}(<a className="underline" href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">CC BY 4.0</a>).</p>
  </div>;
}

import { useEffect, useState } from 'react';
import api from '../lib/api';

interface Telemetry {
  rs485_history?: { day: string; kind: string; polls: number; incidents: number }[] | null;
  indicator?: { level: number; reason: string | null; timestamp: string | null };
}

export default function ConnectionHistory() {
  const [data, setData] = useState<Telemetry | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    const refresh = () => api.get('/api/cm10/telemetry').then(response => { if (active) { setData(response.data); setFailed(false); } })
      .catch(() => { if (active) setFailed(true); });
    refresh();
    const timer = window.setInterval(refresh, 60000);
    return () => { active = false; window.clearInterval(timer); };
  }, []);
  const rows = data?.rs485_history;
  return <section aria-label={"RS485-felhistorik"} className="rounded-lg border border-gray-200 dark:border-gray-600 p-3 space-y-2 text-sm text-gray-700 dark:text-gray-200">
    <h3 className="font-semibold">RS485 — senaste året</h3>
    {failed ? <p role="alert">Kunde inte hämta felhistoriken.</p>
      : !data ? <p>Hämtar felhistorik…</p>
      : !rows ? <p>Felhistorik är inte tillgänglig.</p>
      : <>
        <div className="grid grid-cols-2 gap-2">
          <div className="rounded bg-gray-50 dark:bg-gray-700 px-3 py-2"><strong className="block text-lg">{rows.reduce((sum, row) => sum + row.polls, 0)}</strong><span className="text-xs">Misslyckade avläsningar</span></div>
          <div className="rounded bg-gray-50 dark:bg-gray-700 px-3 py-2"><strong className="block text-lg">{rows.reduce((sum, row) => sum + row.incidents, 0)}</strong><span className="text-xs">Felperioder</span></div>
        </div>
        <p className="text-xs text-gray-500 dark:text-gray-400">En felperiod är en sammanhängande följd av misslyckade avläsningar vid samma felpunkt.</p>
        {rows.length === 0 ? <p className="text-xs">Inga fel registrerade sedan mätningen startade.</p>
          : <div className="max-h-48 overflow-auto"><table className="w-full text-left text-xs">
            <thead><tr><th className="py-2 pr-3">Datum</th><th className="pr-3">Felpunkt</th><th className="pr-3">Avläsningar</th><th>Perioder</th></tr></thead>
            <tbody>{[...rows].sort((a, b) => b.day.localeCompare(a.day) || a.kind.localeCompare(b.kind)).map(row => <tr key={row.day + ':' + row.kind} className="border-t border-gray-100 dark:border-gray-700"><td className="py-2 pr-3 whitespace-nowrap">{row.day}</td><td className="pr-3 break-words">{row.kind}</td><td className="pr-3">{row.polls}</td><td>{row.incidents}</td></tr>)}</tbody>
          </table></div>}
      </>}
    {!!data?.indicator?.level && <p role="alert" className="text-red-700 dark:text-red-300 text-xs">{data.indicator.level === 2 ? 'Blockerad schemaläggning' : 'Upprepat fel'} · {data.indicator.reason}{data.indicator.timestamp && ` · ${new Date(data.indicator.timestamp).toLocaleString('sv-SE')}`}</p>}
  </section>;
}

import React, { useEffect, useState } from 'react';
import api from '../lib/api';
import { DollarSign, TrendingUp, Sun, Battery } from 'lucide-react';
import { StatusCard } from './SystemStatusCard';

type Totals = {
  actualPeriods: number; pricedPeriods: number; unpricedPeriods: number;
  missingPeriods: number; unverifiedComparisonPeriods: number;
  importEur: number; exportEur: number; gridCost: number;
  gridOnlyCost: number; solarOnlyCost: number; batteryCycleCost: number;
  savingsVsGridOnly: number;
  auxiliaryCorrectionKwh: number; auxiliaryObservedMinutes: number;
  electricityCost: number; networkTaxCost: number; unallocatedImportCost: number; splitPricePeriods: number;
};
type History = { startDate: string; endDate: string; currency: string;
  totals: Totals; days: { date: string; totals: Totals }[] };

export default function SavingsHistory() {
  const [data, setData] = useState<History | null>(null);
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [range, setRange] = useState({start: '', end: ''});
  const [group, setGroup] = useState<'day' | 'month' | 'year'>('month');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let active = true;
    setLoading(true); setError('');
    api.get('/api/savings/history', {params: {
      start: range.start || undefined, end: range.end || undefined,
    }}).then(({data: result}: {data: History}) => {
      if (!active) return;
      setData(result); setStart(result.startDate); setEnd(result.endDate);
    }).catch(() => { if (active) setError("Kunde inte hämta historiken. Kontrollera datumintervallet och försök igen."); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [range]);
  const money = (n: number) => `${n.toFixed(2)} ${data?.currency ?? ''}`;
  const grouped = new Map<string, Totals>();
  data?.days.forEach(({date, totals}) => {
    const key = date.slice(0, group === 'day' ? 10 : group === 'month' ? 7 : 4);
    const old = grouped.get(key);
    grouped.set(key, old ? Object.fromEntries(Object.entries(totals).map(([k, v]) =>
      [k, v + old[k as keyof Totals]])) as Totals : {...totals});
  });
  const t = data?.totals;
  return <section className="bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 border border-gray-200 dark:border-gray-700 p-4 sm:p-6 rounded-lg shadow space-y-5">
    <h2 className="text-xl font-semibold">Ackumulerad besparing – utkast</h2>
    <p className="text-sm text-gray-600 dark:text-gray-300 leading-relaxed">Endast avslutade, uppmätta kvartar. Besparingen uppskattas jämfört med att köpa samma nyttiga hushållsenergi från elnätet. För Growatt-mätningar med stöd dras uppskattad batteriförbrukning av utifrån antalet vakna batterimoduler. Saknad modulstatus och andra mätförluster kan fortfarande överskatta besparingen. Jämförelsen med enbart solceller nettas också per kvart.</p>
    <form className="flex flex-wrap gap-3 items-end" onSubmit={e => {e.preventDefault(); setRange({start, end});}}>
      <label>Från <input aria-label={"Historik från"} type="date" required value={start} onChange={e => setStart(e.target.value)} className="block mt-1 rounded-md border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-900 text-gray-900 dark:text-gray-100 px-3 py-2 [color-scheme:light] dark:[color-scheme:dark]" /></label>
      <label>Till <input aria-label={"Historik till"} type="date" required min={start} value={end} onChange={e => setEnd(e.target.value)} className="block mt-1 rounded-md border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-900 text-gray-900 dark:text-gray-100 px-3 py-2 [color-scheme:light] dark:[color-scheme:dark]" /></label>
      <button type="submit" disabled={loading} className="px-4 py-2 rounded-md bg-blue-600 hover:bg-blue-700 text-white font-medium disabled:opacity-50">Visa historik</button>
      <label>Detaljer <select value={group} onChange={e => setGroup(e.target.value as typeof group)} className="block mt-1 rounded-md border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-900 text-gray-900 dark:text-gray-100 px-3 py-2 [color-scheme:light] dark:[color-scheme:dark]"><option value="day">Dag</option><option value="month">Månad</option><option value="year">År</option></select></label>
    </form>
    {loading && <p role="status">Hämtar historik…</p>}
    {error && <p role="alert">{error}</p>}
    {!loading && !error && t && <>
      <p>{data!.startDate} – {data!.endDate}: {t.actualPeriods} uppmätta kvartar, {t.missingPeriods} saknade, {t.unpricedPeriods} utan känt pris. Kostnader och jämförelser omfattar endast de {t.pricedPeriods} prissatta kvartarna. Saknade värden undantas och räknas aldrig som gratis el. Äldre poster kan innehålla obekräftade energiuppskattningar.</p>
      <p>Uppskattad egenförbrukning i batteriet som dragits av från jämförelsen: {t.auxiliaryCorrectionKwh.toFixed(2)} kWh. Täckning för aktivitetsmätning: {t.auxiliaryObservedMinutes} av {t.pricedPeriods * 15} minuter. Äldre poster korrigeras inte automatiskt.</p>
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <StatusCard title={"Historisk kostnad"} icon={DollarSign} color="blue"
          keyMetric={"Nettokostnad för köpt och såld el"} keyValue={money(t.gridCost)} keyUnit=""
          metrics={[
            {label: "Importkostnader", value: money(t.importEur), unit: ''},
            {label: "Exportintäkter", value: money(t.exportEur), unit: ''},
          ]} />
        <StatusCard title={"Historisk besparing"} icon={TrendingUp} color="green"
          keyMetric={"Beräknad besparing"} keyValue={money(t.savingsVsGridOnly)} keyUnit=""
          metrics={[
            {label: "Enbart elnät", value: money(t.gridOnlyCost), unit: ''},
            {label: "Solcellernas bidrag", value: money(t.gridOnlyCost-t.solarOnlyCost), unit: '', icon: Sun},
            {label: "Batteriets bidrag", value: money(t.solarOnlyCost-t.gridCost), unit: '', icon: Battery},
          ]} />
        <StatusCard title={"Importkostnadens fördelning"} icon={DollarSign} color="purple"
          keyMetric={"Total importkostnad"} keyValue={money(t.importEur)} keyUnit=""
          metrics={[
            {label: "Elhandel", value: t.splitPricePeriods ? money(t.electricityCost) : "Ej tillgänglig", unit: ''},
            {label: "Elnät och skatt", value: t.splitPricePeriods ? money(t.networkTaxCost) : "Ej tillgänglig", unit: ''},
            {label: "Ej specificerad", value: money(t.unallocatedImportCost), unit: ''},
          ]} />
      </div>
      <p className="text-sm text-gray-600 dark:text-gray-300 leading-relaxed">Import {money(t.importEur)} − exportintäkt {money(t.exportEur)}. Driftbesparingen omfattar inte installationskostnaden och visar inte investeringens lönsamhet.</p>
      <p className="text-sm text-gray-600 dark:text-gray-300">Importkostnader inkluderar moms. Fördelning finns för {t.splitPricePeriods} av {t.pricedPeriods} prissatta kvartar. Fasta abonnemangsavgifter ingår inte. Exportintäkter visas separat.</p>
      <div className="overflow-x-auto rounded-lg border border-gray-200 dark:border-gray-700"><table className="w-full text-sm text-right whitespace-nowrap [&_td]:px-4 [&_td]:py-3"><thead className="bg-gray-100 dark:bg-gray-900 text-gray-700 dark:text-gray-200"><tr>
        {["Period", "Elhandel", "Elnät och skatt", "Ej specificerad", "Nettokostnad för elnät", "Solcellernas bidrag*", "Batteriets bidrag*", "Besparing*", "Prissatta/förväntade kvartar"].map(x => <th className="px-4 py-3 font-semibold" key={x}>{x}</th>)}
      </tr></thead><tbody>{Array.from(grouped, ([key, v]) => <tr key={key} className="border-t border-gray-200 dark:border-gray-700 even:bg-gray-50 dark:even:bg-gray-900/40 hover:bg-gray-100 dark:hover:bg-gray-700/50">
        <th className="px-4 py-3 font-semibold">{key}</th><td>{v.splitPricePeriods ? money(v.electricityCost) : '—'}</td><td>{v.splitPricePeriods ? money(v.networkTaxCost) : '—'}</td><td>{money(v.unallocatedImportCost)}</td><td>{money(v.gridCost)}</td><td>{money(v.gridOnlyCost-v.solarOnlyCost)}</td><td>{money(v.solarOnlyCost-v.gridCost)}</td><td>{money(v.savingsVsGridOnly)}</td><td>{v.pricedPeriods} / {v.actualPeriods + v.missingPeriods}</td>
      </tr>)}</tbody></table></div>
      <p className="text-sm text-gray-600 dark:text-gray-300 leading-relaxed">* Beräknade jämförelser, inte direkt uppmätt vinst. Batterislitage ingår inte i den ekonomiska rapporteringen.</p>
    </>}
  </section>;
}

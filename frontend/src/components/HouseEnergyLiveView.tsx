import { useEffect, useState } from 'react';
import { Battery, Home, Sun, Zap } from 'lucide-react';
import api from '../lib/api';
import { EnergyPeriod, finiteValue, freshTelemetry, measuredEnergy } from './houseEnergy';
import './HouseEnergyLiveView.css';
import houseImage from '../assets/energy-house.png';

interface Telemetry {
  status?: string;
  timestamp?: string;
  soc_status?: string;
  values?: Record<string, unknown>;
}

const number = (value: number) => value.toLocaleString('sv-SE', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const power = (value: number | null) => value === null ? '— kW' : `${(Math.abs(value) / 1000).toLocaleString('sv-SE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} kW`;
const energy = (value: number | null | undefined) => value == null ? '— kWh' : `${number(Math.abs(value))} kWh`;
const mast = 'M88 240 38 477M88 240l50 237M50 420h76M61 368h54M72 314h32M45 288h86M28 335h120M51 420l64-52M61 368l65 52M38 477l88-57M50 420l88 57M72 314l43 54M61 368l43-54';

export default function HouseEnergyLiveView({ periods, date }: { periods: EnergyPeriod[]; date?: string }) {
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    let stopped = false;
    const controller = new AbortController();
    const refresh = async () => {
      try {
        const { data } = await api.get<Telemetry>('/api/cm10/telemetry', { timeout: 4000, signal: controller.signal });
        if (!stopped) setTelemetry(data);
      } catch {
        if (!stopped) setTelemetry(null);
      }
    };
    void refresh();
    const poll = window.setInterval(refresh, 5000);
    const clock = window.setInterval(() => setNow(Date.now()), 1000);
    return () => { stopped = true; controller.abort(); clearInterval(poll); clearInterval(clock); };
  }, []);

  const fresh = freshTelemetry(telemetry?.status, telemetry?.timestamp, now);
  const value = (key: string) => fresh ? finiteValue(telemetry?.values?.[key]) : null;
  const pv = value('pv_power');
  const load = value('local_load_power');
  const charged = value('battery_charge_power');
  const discharged = value('battery_discharge_power');
  const imported = value('import_power');
  const exported = value('export_power');
  const battery = charged !== null && discharged !== null ? charged - discharged : null;
  // Use the same sign as the daily net: positive means import.
  const grid = imported !== null && exported !== null ? imported - exported : null;
  const soc = value('battery_soc');
  const batteryState = battery === null ? 'Ingen mätdata' : battery > 0 ? 'Laddar' : battery < 0 ? 'Urladdar' : 'Vila';
  const gridState = grid === null ? '' : grid > 0 ? ' · IMPORT' : grid < 0 ? ' · EXPORT' : ' · BALANS';
  const daily = measuredEnergy(periods, date, new Date(now));
  const cards = [
    { title: 'SOLPRODUKTION', value: pv, subtitle: `Idag: ${energy(daily?.solar)}`, color: '#ffd35a', Icon: Sun },
    { title: 'BATTERI', value: battery, subtitle: `${batteryState} · ${soc === null ? '—' : soc} % SOC${telemetry?.soc_status === 'held' ? ' (sparat)' : ''}`, color: '#65edac', Icon: Battery },
    { title: 'HUSETS FÖRBRUKNING', value: load, subtitle: `Idag: ${energy(daily?.home)}`, color: '#6fdaff', Icon: Home },
    { title: `ELNÄT${gridState}`, value: grid, subtitle: `Netto idag: ${daily?.net == null ? '— kWh' : `${daily.net < 0 ? 'export' : 'import'} ${energy(daily.net)}`}`, color: '#ffac72', Icon: Zap },
  ];
  const flows = [
    { name: 'pv', d: 'M725 466 V494 Q725 515 704 515 H666 Q644 515 644 536', color: '#ffd35a', value: pv, reverse: false },
    { name: 'battery', d: 'M644 598V632', color: '#65edac', value: battery, reverse: battery !== null && battery < 0 },
    { name: 'house', d: 'M690 565 H750 Q775 565 775 590 V665 Q775 690 800 690 H861', color: '#6fdaff', value: load, reverse: false },
    { name: 'grid', d: 'M690 565 V810 Q690 846 654 846 H116 Q88 846 88 818 V477', color: '#ffac72', value: grid, reverse: grid !== null && grid > 0 },
  ];

  return <section className="house-energy" aria-label="Hemmets energiflöden">
    <div className="house-energy-heading"><h1>Hemmets energiflöden</h1><p>CM10 · Growatt MID</p></div>
    <div className="house-energy-cards">
      {cards.map(({ title, value: watts, subtitle, color, Icon }) => <div key={color} className="house-energy-card" style={{ borderLeftColor: color }}>
        <div className="house-energy-card-title" style={{ color }}><span>{title}</span><Icon size={18} aria-hidden="true" /></div>
        <div className="house-energy-value">{power(watts)}</div><div className="house-energy-subtitle">{subtitle}</div>
      </div>)}
    </div>
    <div className="house-energy-scene">
      <img src={houseImage} alt="Tegelhus med solpaneler, växelriktare och batteri" width="1448" height="1086" />
      <svg viewBox="0 0 1448 1086" aria-hidden="true">
        <defs>{flows.map(f => <marker key={f.name} id={`ems-arrow-${f.name}`} viewBox="0 0 12 12" refX="10" refY="6" markerWidth="4" markerHeight="4" orient="auto-start-reverse"><path d="M1 1 11 6 1 11Z" fill={f.color} /></marker>)}</defs>
        <g fill="none" strokeLinecap="round" strokeLinejoin="round">
          <path d={mast} stroke="#edf3f9" strokeWidth="6" strokeOpacity=".8" /><path d={mast} stroke="#263749" strokeWidth="2" />
          <path d="M0 285q22 9 45 3M131 288q51 16 100-1M0 332q14 9 28 3M148 335q44 13 88-1" stroke="#263749" strokeWidth="2" />
        </g>
        {flows.map(f => <g key={f.name} className={`house-energy-flow ${f.value === null || f.value === 0 ? 'inactive' : ''} ${f.reverse ? 'reverse' : ''}`} fill="none" strokeLinecap="round" strokeLinejoin="round">
          <path d={f.d} stroke="#071526" strokeOpacity=".64" strokeWidth="12" />
          <path d={f.d} stroke={f.color} strokeWidth="4.5" markerEnd={f.reverse ? undefined : `url(#ems-arrow-${f.name})`} markerStart={f.reverse ? `url(#ems-arrow-${f.name})` : undefined} />
          <path d={f.d} className="house-energy-moving" stroke="white" strokeWidth="4" strokeDasharray="1 30" />
        </g>)}
        <path d="M670 565H690" stroke="#081c30" strokeWidth="12" /><path d="M670 565H690" stroke="#eef6ff" strokeWidth="4.5" />
        <circle cx="690" cy="565" r="7" fill="white" stroke="#0b223b" strokeWidth="3" />
        <circle cx="871" cy="690" r="14" fill="#102235" stroke="#6fdaff" strokeWidth="2.5" />
        <path d="M863 690 871 683 879 690M866 688v9h10v-9" fill="none" stroke="#6fdaff" strokeWidth="1.8" />
        <rect x="605" y="530" width="71" height="72" rx="13" fill="none" stroke="#e9f6ff" strokeWidth="2" />
        <rect x="592" y="785" width="108" height="40" rx="14" fill="#102235" stroke="#65edac" />
        <text x="646" y="812" textAnchor="middle" fontSize="21" fontWeight="700" fill="#65edac">{soc === null ? '—' : soc} %</text>
      </svg>
    </div>
    <footer className="house-energy-footer">
      <span className={fresh ? 'house-energy-online' : 'house-energy-offline'}>{fresh ? '● Live via RS485' : '● Mätdata saknas eller är för gammal'}</span>
      <span>Senast uppdaterad: {telemetry?.timestamp ? new Date(telemetry.timestamp).toLocaleTimeString('sv-SE', { timeZone: 'Europe/Stockholm' }) : '—'}</span>
    </footer>
  </section>;
}

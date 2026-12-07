import React, { useState, useEffect } from 'react';
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ResponsiveContainer,
} from 'recharts';
import { DollarSign, TrendingUp, Sun, Battery, Zap } from 'lucide-react';
import { useSavingsAggregate } from '../hooks/useSavingsAggregate';
import { useDashboardData } from '../hooks/useDashboardData';
import { useUserPreferences } from '../hooks/useUserPreferences';
import { StatusCard } from './SystemStatusCard';
import { SavingsAggregatePeriod, SavingsBucket, DashboardHourlyData } from '../api/scheduleApi';
import { FormattedValue } from '../types';
import { toISODate } from '../utils/timeUtils';

export const SAVINGS_PERIODS: SavingsAggregatePeriod[] = ['day', 'week', 'month', 'year'];

export const SAVINGS_PERIOD_LABELS: Record<SavingsAggregatePeriod, string> = {
  day: "Dag",
  week: "Vecka",
  month: "Månad",
  year: "År",
};

interface SavingsAggregateViewProps {
  period: SavingsAggregatePeriod;
  date?: string;
  afterHero?: React.ReactNode;
}

// Both History data sources (savings-aggregate buckets for month/year,
// dashboard hourly data for day) are shaped into this common row type so
// the chart/table below don't need to know which source they came from.
interface HistoryRow {
  label: string;
  importEur: FormattedValue;
  exportEur: FormattedValue;
  gridCost: FormattedValue;
  gridOnlyCost: FormattedValue;
  solarSavings: FormattedValue;
  batterySavings: FormattedValue;
  netSavings: FormattedValue;
  dayCount: number;
}

const formatHourLabel = (item: DashboardHourlyData, resolution: 'hourly' | 'quarter-hourly'): string => {
  if (item.timestamp) return item.timestamp.slice(11, 16) + ' ' + item.timestamp.slice(19);
  if (resolution === 'quarter-hourly') {
    const hour = Math.floor(item.period / 4);
    const minute = (item.period % 4) * 15;
    return `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
  }
  return `${String(item.period).padStart(2, '0')}:00`;
};

// netSavings/batterySavings are computed backend-side (see
// backend/api_dataclasses.py APIDashboardHourlyData.from_internal) using
// the same wear-free formula as the daily aggregator — this function only
// maps/renames fields, it does not compute anything.
const hourlyToHistoryRow = (
  item: DashboardHourlyData,
  resolution: 'hourly' | 'quarter-hourly'
): HistoryRow => ({
  label: formatHourLabel(item, resolution),
  importEur: item.importCost,
  exportEur: item.exportRevenue,
  gridCost: item.gridCost,
  gridOnlyCost: item.gridOnlyCost,
  solarSavings: item.solarSavings,
  batterySavings: item.batterySavings,
  netSavings: item.netSavings,
  dayCount: 1,
});

// Bucket-derived label so titles stay correct when browsing a historical
// date, not just "now" — e.g. "May 2026" instead of always "Month".
const formatPeriodLabel = (period: SavingsAggregatePeriod, bucket: SavingsBucket): string => {
  const start = new Date(`${bucket.startDate}T00:00:00`);
  if (period === 'day') {
    return bucket.startDate === toISODate(new Date())
      ? "Idag"
      : start.toLocaleDateString('sv-SE', { month: 'short', day: 'numeric' });
  }
  if (period === 'month') {
    return start.toLocaleDateString('sv-SE', { month: 'long', year: 'numeric' });
  }
  if (period === 'year') {
    return bucket.label;
  }
  return SAVINGS_PERIOD_LABELS[period];
};

const SavingsHero: React.FC<{ bucket: SavingsBucket; period: SavingsAggregatePeriod }> = ({
  bucket,
  period,
}) => {
  const percentSaved =
    bucket.gridOnlyCost.value > 0.001
      ? (bucket.netSavings.value / bucket.gridOnlyCost.value) * 100
      : null;

  const periodLabel = formatPeriodLabel(period, bucket);
  const costTitle = periodLabel === 'Idag' ? "Dagens kostnad" : `${periodLabel} – kostnad`;
  const savingsTitle = periodLabel === 'Idag' ? "Dagens besparing" : `${periodLabel} – besparing`;

  const energyTitle = periodLabel === 'Idag' ? "Dagens energi" : `${periodLabel} – energi`;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
      <StatusCard
        title={savingsTitle}
        icon={TrendingUp}
        color="green"
        keyMetric={"Elbesparing"}
        keyValue={bucket.netSavings.text}
        keyUnit=""
        headerRight={
          percentSaved !== null && (
            <span
              className={`text-sm font-semibold px-2 py-0.5 rounded-md ${
                percentSaved >= 0
                  ? 'bg-green-100 text-green-800 dark:bg-green-900/30 dark:text-green-400'
                  : 'bg-red-100 text-red-800 dark:bg-red-900/30 dark:text-red-400'
              }`}
            >
              {percentSaved.toFixed(0)}% sparat
            </span>
          )
        }
        metrics={[
          { label: "Enbart elnät", value: bucket.gridOnlyCost.text, unit: '', icon: DollarSign },
          {
            label: "Solcellernas bidrag",
            value: bucket.solarSavings.text,
            unit: '',
            icon: Sun,
          },
          {
            label: "Batteriets bidrag",
            value: bucket.batterySavings.text,
            unit: '',
            icon: Battery,
          },
        ]}
      />
      <StatusCard
        title={costTitle}
        icon={DollarSign}
        color="blue"
        keyMetric={"Nettokostnad"}
        keyValue={bucket.gridCost.text}
        keyUnit=""
        metrics={[
          { label: "Importkostnader", value: bucket.importEur.text, unit: '', icon: DollarSign },
          { label: "Exportintäkter", value: bucket.exportEur.text, unit: '', icon: DollarSign },
        ]}
      />
      <StatusCard
        title={energyTitle}
        icon={Zap}
        color="purple"
        keyMetric={"Husets förbrukning"}
        keyValue={bucket.homeConsumptionKwh.text}
        keyUnit=""
        metrics={[
          { label: "Solproduktion", value: bucket.solarKwh.text, unit: '', icon: Sun },
          { label: "Import från elnät", value: bucket.importKwh.text, unit: '', icon: Zap },
          { label: "Export till elnät", value: bucket.exportKwh.text, unit: '', icon: Zap },
          {
            label: "Urladdat från batteriet",
            value: bucket.batteryDischargedKwh.text,
            unit: '',
            icon: Battery,
          },
        ]}
      />
    </div>
  );
};

// "Today" still means daily granularity, not just today: request a rolling
// window of recent days (like Week/Month/Year already do) so yesterday and
// earlier are visible without waiting for them to roll into a week total.
const DAY_VIEW_COUNT = 14;

interface HistoryConfig {
  period: SavingsAggregatePeriod;
  count: number;
  date?: string;
}

// The History section drills one level finer than the selected resolution
// instead of showing a trailing window of same-size periods (which reads
// as "last 5 years" under a Year selector — confusing next to a hero card
// for one specific year). Year shows the months inside that year; Month
// shows the days inside that month, capped at today for the in-progress
// current month/year so it doesn't request future, nonexistent days.
const getHistoryConfig = (period: SavingsAggregatePeriod, date?: string): HistoryConfig => {
  const anchorBase = date ? new Date(`${date}T00:00:00`) : new Date();
  const today = new Date();

  if (period === 'year') {
    const yearEnd = new Date(anchorBase.getFullYear(), 11, 31);
    const anchor = yearEnd < today ? yearEnd : today;
    return { period: 'month', count: anchor.getMonth() + 1, date: toISODate(anchor) };
  }
  if (period === 'month') {
    const monthEnd = new Date(anchorBase.getFullYear(), anchorBase.getMonth() + 1, 0);
    const anchor = monthEnd < today ? monthEnd : today;
    return { period: 'day', count: anchor.getDate(), date: toISODate(anchor) };
  }
  // day (and week, kept for backward compatibility — not reachable from
  // the UI): no finer granularity is available, so show a rolling window
  // of that same period, like before.
  return { period, count: period === 'day' ? DAY_VIEW_COUNT : 12, date };
};

export const SavingsAggregateView: React.FC<SavingsAggregateViewProps> = ({ period, date, afterHero }) => {
  const [viewMode, setViewMode] = useState<'chart' | 'table'>('chart');
  const { dataResolution } = useUserPreferences();
  const isHourlyDrillDown = period === 'day';

  // The hero cards show exactly one bucket: the totals for the selected
  // period itself.
  const { data: heroData, loading: heroLoading, error: heroError } = useSavingsAggregate(
    period,
    1,
    date
  );
  const currentBucket = heroData?.[0];

  // Month/Year drill-down: finer savings-aggregate buckets. Skipped
  // entirely for Day resolution, which uses the dashboard's hourly data
  // instead (below).
  const historyConfig = getHistoryConfig(period, date);
  const {
    data: historySavingsBuckets,
    loading: historySavingsLoading,
    error: historySavingsError,
  } = useSavingsAggregate(
    historyConfig.period,
    historyConfig.count,
    historyConfig.date,
    !isHourlyDrillDown
  );

  // Day drill-down: hour-by-hour (or quarter-hourly) breakdown of the
  // selected day, from the same endpoint the Dashboard page already uses.
  // Omitting `date` fetches today's live (in-progress) data, matching the
  // `date` prop's convention everywhere else on this page.
  const {
    data: dashboardData,
    loading: dashboardLoading,
    error: dashboardError,
  } = useDashboardData(date, dataResolution, 0, isHourlyDrillDown);

  const [isDarkMode, setIsDarkMode] = useState(document.documentElement.classList.contains('dark'));

  useEffect(() => {
    const observer = new MutationObserver(() => {
      setIsDarkMode(document.documentElement.classList.contains('dark'));
    });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    return () => observer.disconnect();
  }, []);

  const colors = {
    text: isDarkMode ? '#9CA3AF' : '#374151',
    gridLines: isDarkMode ? '#374151' : '#e5e7eb',
    savings: '#10b981',
    cost: '#3b82f6',
  };

  const historyLoading = isHourlyDrillDown ? dashboardLoading : historySavingsLoading;
  const historyError = isHourlyDrillDown ? dashboardError : historySavingsError;

  const historyRows: HistoryRow[] = isHourlyDrillDown
    ? (dashboardData?.hourlyData ?? []).filter(item => item.dataSource === "actual").map(item => hourlyToHistoryRow(item, dataResolution))
    : (historySavingsBuckets ?? []);

  // Missing observations must not appear as measured zero-cost periods.
  const bucketsWithData = historyRows.filter(b => b.dayCount > 0 &&
    (!('actualPeriods' in b) || b.actualPeriods !== 0));
  const hasData = bucketsWithData.length > 0;
  const currencyUnit = bucketsWithData[0]?.gridOnlyCost.unit ?? currentBucket?.gridOnlyCost.unit ?? '';

  const historyTitle = (() => {
    if (!currentBucket) return "Historik";
    if (isHourlyDrillDown) return `Timmar under ${formatPeriodLabel(period, currentBucket)}`;
    if (period === 'year') return `Månader under ${formatPeriodLabel(period, currentBucket)}`;
    if (period === 'month') return `Dagar under ${formatPeriodLabel(period, currentBucket)}`;
    return "Historik";
  })();

  const formatAxisValue = (value: number): string =>
    value.toLocaleString('sv-SE', { maximumFractionDigits: 0 });

  const formatTooltipValue = (value: number): string =>
    `${value.toLocaleString('sv-SE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currencyUnit}`;

  return (
    <div className="space-y-6">
      {!heroLoading && !heroError && currentBucket && (
        <div>
          {currentBucket.actualPeriods === 0
            ? <p className="text-sm text-gray-500">Inga uppmätta värden finns för perioden.</p>
            : <SavingsHero bucket={currentBucket} period={period} />}
          <p className="mt-2 text-sm text-gray-500">
            Endast uppmätta värden: {currentBucket.actualPeriods ?? 0} kvartar.
            {' '}{currentBucket.unpricedPeriods ?? 0} kvartar utan känt pris ingår inte i kostnaderna.
            {' '}{currentBucket.predictedPeriods ?? 0} prognostiserade och {currentBucket.missingPeriods ?? 0} saknade kvartar är undantagna.
          </p>
        </div>
      )}

      {afterHero}

      <div className="bg-white dark:bg-gray-800 rounded-lg shadow border border-gray-200 dark:border-gray-700 p-6">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between mb-4 gap-3">
          <h3 className="text-sm font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wide">
            {historyTitle}
          </h3>
          <div className="flex gap-2">
            <div className="flex bg-gray-100 dark:bg-gray-700 rounded-lg p-1">
              <button
                onClick={() => setViewMode('chart')}
                className={`px-3 py-1 rounded-md text-sm font-medium transition-colors ${
                  viewMode === 'chart'
                    ? 'bg-white dark:bg-gray-600 text-gray-900 dark:text-white shadow-sm'
                    : 'text-gray-600 dark:text-gray-300'
                }`}
              >
                Diagram
              </button>
              <button
                onClick={() => setViewMode('table')}
                className={`px-3 py-1 rounded-md text-sm font-medium transition-colors ${
                  viewMode === 'table'
                    ? 'bg-white dark:bg-gray-600 text-gray-900 dark:text-white shadow-sm'
                    : 'text-gray-600 dark:text-gray-300'
                }`}
              >
                Tabell
              </button>
            </div>
          </div>
        </div>

        {historyLoading && <p className="text-sm text-gray-500 dark:text-gray-400">Hämtar…</p>}

        {isHourlyDrillDown && dataResolution === 'hourly' && (
          <p className="text-sm text-gray-500 mb-2">Endast timmar med kompletta mätvärden visas. Summorna ovan omfattar alla uppmätta kvartar.</p>
        )}
        {!historyLoading && historyError && (
          <p className="text-sm text-red-600 dark:text-red-400">
            Kunde inte hämta besparingshistoriken: {historyError}
          </p>
        )}

        {!historyLoading && !historyError && !hasData && (
          <p className="text-sm text-gray-500 dark:text-gray-400">
            Ingen besparingshistorik finns ännu. Ett värde sparas varje dygn.
          </p>
        )}

        {!historyLoading && !historyError && hasData && viewMode === 'chart' && (
          <div style={{ width: '100%', height: '300px' }}>
            <ResponsiveContainer>
              <BarChart
                data={bucketsWithData.map(b => ({
                  label: b.label,
                  gridOnlyCost: b.gridOnlyCost.value,
                  gridCost: b.gridCost.value,
                  savings: b.netSavings.value,
                }))}
                margin={{ top: 10, right: 10, left: 0, bottom: 10 }}
              >
                <CartesianGrid
                  stroke={colors.gridLines}
                  strokeOpacity={isDarkMode ? 0.12 : 0.3}
                  strokeWidth={0.5}
                />
                <XAxis
                  dataKey="label"
                  stroke={colors.text}
                  tick={{ fill: colors.text, fontSize: 11 }}
                />
                <YAxis
                  stroke={colors.text}
                  tick={{ fill: colors.text, fontSize: 11 }}
                  tickFormatter={formatAxisValue}
                  width={70}
                  label={{
                    value: currencyUnit,
                    angle: -90,
                    position: 'insideLeft',
                    style: { textAnchor: 'middle', fill: colors.text },
                    fontSize: 12,
                  }}
                />
                <Tooltip
                  formatter={formatTooltipValue}
                  contentStyle={{
                    backgroundColor: isDarkMode ? '#1f2937' : '#ffffff',
                    borderColor: colors.gridLines,
                    borderRadius: 8,
                    fontSize: 13,
                  }}
                  labelStyle={{ color: colors.text, fontWeight: 600 }}
                />
                <Legend wrapperStyle={{ fontSize: 12, color: colors.text }} />
                <Bar
                  dataKey="gridOnlyCost"
                  name={"Kostnad med enbart elnät"}
                  fill={colors.text}
                  fillOpacity={0.35}
                  isAnimationActive={false}
                  barSize={4}
                  radius={[4, 4, 0, 0]}
                />
                <Bar
                  dataKey="gridCost"
                  name={"Nettokostnad för elnät"}
                  fill={colors.cost}
                  fillOpacity={0.8}
                  isAnimationActive={false}
                  barSize={4}
                  radius={[4, 4, 0, 0]}
                />
                <Bar
                  dataKey="savings"
                  name={"Nettobesparing"}
                  fill={colors.savings}
                  fillOpacity={0.8}
                  isAnimationActive={false}
                  barSize={4}
                  radius={[4, 4, 0, 0]}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}

        {!historyLoading && !historyError && hasData && viewMode === 'table' && (
          <div className="overflow-x-auto">
            <table className="min-w-full text-base">
              <thead>
                <tr className="text-sm uppercase tracking-wide text-gray-500 dark:text-gray-400">
                  <th className="pr-4 py-1"></th>
                  <th
                    colSpan={3}
                    className="px-3 py-1 text-center font-semibold bg-blue-100 dark:bg-blue-900/40 text-blue-700 dark:text-blue-300 border border-gray-300 dark:border-gray-600"
                  >
                    Elnätskostnad (vad du faktiskt betalade)
                  </th>
                  <th
                    colSpan={4}
                    className="px-3 py-1 text-center font-semibold bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300 border border-gray-300 dark:border-gray-600"
                  >
                    Besparingens fördelning
                  </th>
                </tr>
                <tr className="text-left text-sm uppercase tracking-wide text-gray-500 dark:text-gray-400 border-b border-gray-200 dark:border-gray-700">
                  <th className="pr-4 py-2 font-medium">Period</th>
                  <th className="px-3 py-2 font-medium text-right border-x border-gray-200 dark:border-gray-700">
                    Importkostnad
                  </th>
                  <th className="px-3 py-2 font-medium text-right border-r border-gray-200 dark:border-gray-700">
                    Exportintäkt
                  </th>
                  <th className="px-3 py-2 font-medium text-right border-r border-gray-200 dark:border-gray-700">
                    = Nettokostnad för elnät
                  </th>
                  <th className="px-3 py-2 font-medium text-right border-r border-gray-200 dark:border-gray-700">
                    Kostnad med enbart elnät
                  </th>
                  <th className="px-3 py-2 font-medium text-right border-r border-gray-200 dark:border-gray-700">
                    Från solceller
                  </th>
                  <th className="px-3 py-2 font-medium text-right border-r border-gray-200 dark:border-gray-700">
                    Från batteriet
                  </th>
                  <th className="px-3 py-2 font-medium text-right">= Besparing</th>
                </tr>
              </thead>
              <tbody>
                {/* Multi-period trends (day/month/year rows) read best
                    newest-first; a single day's hours read best in their
                    natural 00:00-first chronological order, like every
                    other hourly table in this app. */}
                {(isHourlyDrillDown ? bucketsWithData : [...bucketsWithData].reverse()).map(b => (
                  <tr key={b.label} className="border-t border-gray-100 dark:border-gray-700">
                    <td className="pr-4 py-2 text-gray-900 dark:text-white">{b.label}</td>
                    <td className="px-3 py-2 text-right text-gray-600 dark:text-gray-300 border-x border-gray-100 dark:border-gray-700">
                      {b.importEur.text}
                    </td>
                    <td className="px-3 py-2 text-right text-gray-600 dark:text-gray-300 border-r border-gray-100 dark:border-gray-700">
                      {b.exportEur.text}
                    </td>
                    <td className="px-3 py-2 text-right font-medium text-gray-900 dark:text-white border-r border-gray-100 dark:border-gray-700">
                      {b.gridCost.text}
                    </td>
                    <td className="px-3 py-2 text-right text-gray-500 dark:text-gray-400 border-r border-gray-100 dark:border-gray-700">
                      {b.gridOnlyCost.text}
                    </td>
                    <td className="px-3 py-2 text-right text-gray-600 dark:text-gray-300 border-r border-gray-100 dark:border-gray-700">
                      {b.solarSavings.text}
                    </td>
                    <td className="px-3 py-2 text-right text-gray-600 dark:text-gray-300 border-r border-gray-100 dark:border-gray-700">
                      {b.batterySavings.text}
                    </td>
                    <td className="px-3 py-2 text-right text-emerald-600 dark:text-emerald-400 font-medium">
                      {b.netSavings.text}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};

export default SavingsAggregateView;

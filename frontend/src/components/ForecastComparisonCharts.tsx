import React, { useState, useEffect, useMemo } from 'react';
import { ComposedChart, Area, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';
import { SnapshotComparison } from '../types';
import { periodToTimeString, periodToEndTime } from '../utils/timeUtils';
import { niceYAxis } from '../utils/chartUtils';

interface ForecastComparisonChartsProps {
  comparison: SnapshotComparison;
}

interface ChartDataPoint {
  hour: number;
  periodNum: number;
  timestamp?: string;
  actualSolar: number | null;
  predictedSolar: number;
  actualConsumption: number | null;
  predictedConsumption: number;
  actualBattery: number | null;
  predictedBattery: number;
  actualGridImport: number | null;
  predictedGridImport: number;
  actualGridExport: number | null;
  predictedGridExport: number;
}

const ComparisonTooltip = ({ active, payload, color, actualKey, predictedKey, label }: any) => {
  if (!active || !payload?.length) return null;
  const data = payload[0].payload as ChartDataPoint;
  const actual = data[actualKey as keyof ChartDataPoint] as number | null;
  const predicted = data[predictedKey as keyof ChartDataPoint] as number;
  const diff = actual === null ? null : actual - predicted;

  return (
    <div className="bg-white dark:bg-gray-800 border border-gray-300 dark:border-gray-600 rounded-lg p-3 shadow-lg">
      <p className="font-semibold text-gray-900 dark:text-white mb-1">
        {periodToTimeString(data.periodNum, 'quarter-hourly', data.timestamp)} {periodToEndTime(data.periodNum, 'quarter-hourly', data.timestamp)} {data.timestamp?.match(/([+-]\d{2}:\d{2})$/)?.[1]}
      </p>
      <div className="space-y-1 text-sm">
        {actual !== null && <p style={{ color }}>Uppmätt: {actual.toFixed(3)} kWh</p>}
        <p style={{ color, opacity: 0.7 }}>{label === 'forecast' ? "Prognos" : "Planerat"}: {predicted.toFixed(3)} kWh</p>
        {diff !== null && <p className={`font-medium ${
          Math.abs(diff) < 0.05 ? 'text-gray-500' : diff >= 0
            ? 'text-green-600 dark:text-green-400'
            : 'text-red-600 dark:text-red-400'
        }`}>
          Skillnad: {diff >= 0 ? '+' : ''}{diff.toFixed(3)} kWh
        </p>}
      </div>
    </div>
  );
};

interface SingleChartProps {
  data: ChartDataPoint[];
  title: string;
  subtitle: string;
  color: string;
  actualKey: string;
  predictedKey: string;
  gradientId: string;
  label: 'forecast' | 'schedule';
  xAxisTicks: number[];
  isDarkMode: boolean;
  colors: { text: string; gridLines: string };
  minYDomain?: number;
}

const SingleChart: React.FC<SingleChartProps> = ({
  data, title, subtitle, color, actualKey, predictedKey, gradientId, label,
  xAxisTicks, isDarkMode, colors, minYDomain = 0.1,
}) => {
  const rawMin = Math.min(
    0,
    ...data.map(d => Math.min(
      d[actualKey as keyof ChartDataPoint] as number,
      d[predictedKey as keyof ChartDataPoint] as number,
    )),
  );
  const rawMax = Math.max(
    ...data.map(d => Math.max(
      d[actualKey as keyof ChartDataPoint] as number,
      d[predictedKey as keyof ChartDataPoint] as number,
    )),
    minYDomain,
  );
  // Always include 0 in the range
  const { yMin, yMax, ticks: yTicks } = niceYAxis(
    Math.min(rawMin, 0),
    Math.max(rawMax, 0),
  );
  const predictedLabel = label === 'forecast' ? "Prognos" : "Planerat";

  return (
    <div className="bg-white dark:bg-gray-800 rounded-lg shadow border border-gray-200 dark:border-gray-700 p-6">
      <h3 className="text-lg font-semibold text-gray-900 dark:text-white mb-1">{title}</h3>
      <p className="text-sm text-gray-500 dark:text-gray-400 mb-4">{subtitle}</p>
      <div style={{ width: '100%', height: '250px' }}>
        <ResponsiveContainer>
          <ComposedChart data={data} margin={{ top: 10, right: 10, left: 0, bottom: 30 }}>
            <defs>
              <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={color} stopOpacity={0.6} />
                <stop offset="100%" stopColor={color} stopOpacity={0.05} />
              </linearGradient>
            </defs>
            <CartesianGrid stroke={colors.gridLines} strokeOpacity={isDarkMode ? 0.12 : 0.3} strokeWidth={0.5} />
            <XAxis
              dataKey="hour"
              type="number"
              domain={[0, xAxisTicks[xAxisTicks.length - 1]]}
              ticks={xAxisTicks}
              interval={0}
              stroke={colors.text}
              tick={{ fill: colors.text, fontSize: 11 }}
              tickFormatter={(h: number) => h === xAxisTicks[xAxisTicks.length - 1] ? '00' : periodToTimeString(h * 4, 'quarter-hourly', data.find(p => p.periodNum === h * 4)?.timestamp).slice(0, 2)}
              label={{ value: "Timme på dygnet", position: 'insideBottom', offset: -10, fill: colors.text, fontSize: 12 }}
            />
            <YAxis
              width={50}
              domain={[yMin, yMax]}
              ticks={yTicks}
              stroke={colors.text}
              tick={{ fill: colors.text, fontSize: 11 }}
              tickFormatter={(v: number) => v.toFixed(1)}
              label={{ value: 'kWh', angle: -90, position: 'insideLeft', style: { textAnchor: 'middle', fill: colors.text }, fontSize: 12 }}
            />
            <Tooltip content={<ComparisonTooltip color={color} actualKey={actualKey} predictedKey={predictedKey} label={label} />} />
            <Area
              type="monotone"
              dataKey={actualKey}
              fill={`url(#${gradientId})`}
              stroke={color}
              strokeWidth={2}
              name={"Uppmätt"}
              isAnimationActive={false}
              dot={false}
            />
            <Line
              type="monotone"
              dataKey={predictedKey}
              stroke={color}
              strokeWidth={2}
              strokeDasharray="6 4"
              strokeOpacity={0.7}
              name={predictedLabel}
              isAnimationActive={false}
              dot={false}
            />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <div className="flex justify-center gap-6 mt-2 text-sm">
        <div className="flex items-center">
          <div className="w-4 h-3 rounded mr-2" style={{ backgroundColor: color }} />
          <span className="text-gray-600 dark:text-gray-400">Uppmätt</span>
        </div>
        <div className="flex items-center">
          <div className="w-4 h-0 mr-2" style={{ borderTop: `2px dashed ${color}` }} />
          <span className="text-gray-600 dark:text-gray-400">{predictedLabel}</span>
        </div>
      </div>
    </div>
  );
};

export function buildForecastChartData(comparison: SnapshotComparison): ChartDataPoint[] {
  const actuals = new Map(comparison.periodDeviations.map(period => [period.period, period]));
  return comparison.predictedPeriods.map(period => {
    const actual = actuals.get(period.period);
    return {
      hour: (period.period + 0.5) / 4,
      periodNum: period.period,
      timestamp: period.timestamp,
      predictedSolar: period.solarProduction.value,
      predictedConsumption: period.homeConsumption.value,
      predictedBattery: period.batteryCharged.value - period.batteryDischarged.value,
      predictedGridImport: period.gridImported.value,
      predictedGridExport: period.gridExported.value,
      actualSolar: actual?.actualSolar.value ?? null,
      actualConsumption: actual?.actualConsumption.value ?? null,
      actualBattery: actual?.actualBatteryAction.value ?? null,
      actualGridImport: actual?.actualGridImport.value ?? null,
      actualGridExport: actual?.actualGridExport.value ?? null,
    };
  }).sort((a, b) => a.periodNum - b.periodNum);
}

const ForecastComparisonCharts: React.FC<ForecastComparisonChartsProps> = ({ comparison }) => {
  const [isDarkMode, setIsDarkMode] = useState(
    document.documentElement.classList.contains('dark')
  );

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
  };

  const chartData = useMemo(() => buildForecastChartData(comparison), [comparison]);

  const dayHours = chartData.length ? Math.ceil((chartData[chartData.length - 1].periodNum + 1) / 4) : 24;
  const xAxisTicks = Array.from({ length: dayHours + 1 }, (_, i) => i);

  return (
    <div className="space-y-6">
      {/* Forecast Accuracy charts (inputs) */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <SingleChart
          data={chartData} title={"Solproduktion"} subtitle={"Prognostiserad och uppmätt solproduktion"}
          color="#fbbf24" actualKey="actualSolar" predictedKey="predictedSolar"
          gradientId="solarActualFill" label="forecast"
          xAxisTicks={xAxisTicks} isDarkMode={isDarkMode} colors={colors}
          minYDomain={0.3}
        />
        <SingleChart
          data={chartData} title={"Husets förbrukning"} subtitle={"Prognostiserad och uppmätt förbrukning"}
          color="#ef4444" actualKey="actualConsumption" predictedKey="predictedConsumption"
          gradientId="consumptionActualFill" label="forecast"
          xAxisTicks={xAxisTicks} isDarkMode={isDarkMode} colors={colors}
          minYDomain={0.3}
        />
      </div>

      {/* Schedule Deviation charts (outputs) */}
      <div>
        <h3 className="text-base font-semibold text-gray-700 dark:text-gray-300 mb-3">Schemaavvikelse</h3>
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <SingleChart
            data={chartData} title={"Batteriladdning/urladdning"} subtitle={"Planerad och uppmätt batteriåtgärd"}
            color="#10b981" actualKey="actualBattery" predictedKey="predictedBattery"
            gradientId="batteryActualFill" label="schedule"
            xAxisTicks={xAxisTicks} isDarkMode={isDarkMode} colors={colors}
            minYDomain={0.3}
          />
          <SingleChart
            data={chartData} title={"Import från elnät"} subtitle={"Planerad och uppmätt import"}
            color="#3b82f6" actualKey="actualGridImport" predictedKey="predictedGridImport"
            gradientId="gridImportActualFill" label="schedule"
            xAxisTicks={xAxisTicks} isDarkMode={isDarkMode} colors={colors}
            minYDomain={0.3}
          />
          <SingleChart
            data={chartData} title={"Export till elnät"} subtitle={"Planerad och uppmätt export"}
            color="#60a5fa" actualKey="actualGridExport" predictedKey="predictedGridExport"
            gradientId="gridExportActualFill" label="schedule"
            xAxisTicks={xAxisTicks} isDarkMode={isDarkMode} colors={colors}
            minYDomain={0.3}
          />
        </div>
      </div>
    </div>
  );
};

export default ForecastComparisonCharts;

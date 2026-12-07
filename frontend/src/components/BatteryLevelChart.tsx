import React, { useState, useEffect } from 'react';
import { XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, ReferenceLine, ReferenceArea, ComposedChart, Area, Line } from 'recharts';
import { HourlyData } from '../types';
import { periodToTimeString, periodToTimeRange } from '../utils/timeUtils';
import { dashboardHourTicks, formatDashboardHour, periodAfterBoundary } from '../utils/dashboardChartTime';
import { DataResolution } from '../hooks/useUserPreferences';

interface BatteryLevelChartProps {
  hourlyData: HourlyData[];
  tomorrowData?: HourlyData[] | null;
  settings: any; // Adjust type as needed
  resolution: DataResolution;
}

// Zero and negative tariffs are valid. Missing prices must remain gaps.
export const getBatteryChartPrice = (field: unknown): number | null => {
  const value = typeof field === 'object' && field !== null && 'value' in field
    ? (field as { value: unknown }).value : field;
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
};

export const BatteryLevelChart: React.FC<BatteryLevelChartProps> = ({ hourlyData, tomorrowData, resolution }) => {
  // Reactive dark mode detection — observes class changes on <html> to match Tailwind's 'class' strategy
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
    grid: isDarkMode ? '#374151' : '#e5e7eb',
    text: isDarkMode ? '#9CA3AF' : '#374151',
    background: isDarkMode ? '#1f2937' : '#ffffff',
    tooltip: isDarkMode ? '#374151' : '#ffffff',
    tooltipBorder: isDarkMode ? '#4b5563' : '#d1d5db',
    soc: '#16a34a',
    price: isDarkMode ? '#c084fc' : '#7e22ce',
    solarCharging: '#fbbf24',
    gridCharging: '#3b82f6',
    homeDischarging: '#dc2626',
    gridDischarging: '#1d4ed8'
  };

  // Extract values from FormattedValue objects or fallback to raw numbers
  const getValue = (field: any) => {
    if (typeof field === 'object' && field?.value !== undefined) {
      return field.value;
    }
    return field || 0;
  };

  // Transform daily view data to chart format
  const chartData = hourlyData.map((hour, index) => {
    // Check for missing keys and provide warnings
    if (hour.batteryAction === undefined) {
      console.warn(`Missing key: batteryAction at index ${index}`);
    }
    if (hour.batterySocEnd === undefined) {
      console.warn(`Missing key: batterySocEnd at index ${index}`);
    }
    if (hour.buyPrice === undefined) {
      console.warn(`Missing key: buyPrice at index ${index}`);
    }
    if (hour.dataSource === undefined) {
      console.warn(`Missing key: dataSource at index ${index}`);
    }

    if (hour.batteryAction === undefined) {
      throw new Error(`MISSING DATA: batteryAction is required but missing at index ${index}`);
    }
    const batteryAction = getValue(hour.batteryAction);
    const solarToBattery = getValue(hour.solarToBattery);
    const gridToBattery = getValue(hour.gridToBattery);
    const batteryToHome = getValue(hour.batteryToHome);
    const batteryToGrid = getValue(hour.batteryToGrid);
    const rawSoc = getValue(hour.batterySocEnd);
    const isActual = hour.dataSource === 'actual';
    // Treat zero SOC on predicted periods as missing data to avoid flat 0% lines
    const batterySocPercent = (rawSoc === 0 && !isActual) ? null : rawSoc;
    const price = getBatteryChartPrice(hour.buyPrice);
    const periodNum = hour.period ?? index;
    if (hour.dataSource === undefined) {
      throw new Error(`MISSING DATA: dataSource is required but missing at index ${index}`);
    }
    const dataSource = hour.dataSource;

    // SOC points represent the end of the measured period.
    let xPosition: number;
    if (resolution === 'quarter-hourly') {
      xPosition = (periodNum + 1) / 4;
    } else {
      xPosition = periodNum + 1;
    }

    return {
      hour: xPosition,
      periodNum,
      hourLabel: periodToTimeString(periodNum, resolution, hour.timestamp),
      timestamp: hour.timestamp,
      batterySocPercent: batterySocPercent,
      action: batteryAction,
      solarCharging: solarToBattery,
      gridCharging: gridToBattery,
      homeDischarging: batteryToHome > 0 ? -batteryToHome : 0,
      gridDischarging: batteryToGrid > 0 ? -batteryToGrid : 0,
      price: price,
      dataSource: dataSource,
      isActual: dataSource === 'actual',
      isPredicted: dataSource === 'predicted',
      isTomorrow: false,
      // Include FormattedValue objects for tooltip
      batterySocEndFormatted: hour.batterySocEnd,
      batteryActionFormatted: hour.batteryAction,
      buyPriceFormatted: hour.buyPrice,
      solarToBatteryFormatted: hour.solarToBattery,
      gridToBatteryFormatted: hour.gridToBattery,
      batteryToHomeFormatted: hour.batteryToHome,
      batteryToGridFormatted: hour.batteryToGrid
    };
  });

  // Zero anchor at x=0: gives stepBefore a left edge so bars render from 0→1 for period 0
  const initialSoc = hourlyData[0]?.batterySocStart;
  chartData.unshift({ hour: 0, periodNum: -1, timestamp: undefined, hourLabel: '', batterySocPercent: initialSoc == null ? null : getValue(initialSoc), action: 0, solarCharging: 0, gridCharging: 0, homeDischarging: 0, gridDischarging: 0, price: chartData[0]?.price ?? null, dataSource: 'actual', isActual: true, isPredicted: false, isTomorrow: false, batterySocEndFormatted: initialSoc, batteryActionFormatted: undefined, buyPriceFormatted: undefined, solarToBatteryFormatted: undefined, gridToBatteryFormatted: undefined, batteryToHomeFormatted: undefined, batteryToGridFormatted: undefined });

  // Append tomorrow's data with hour offset 24+
  const todayHours = (hourlyData?.length || (resolution === 'quarter-hourly' ? 96 : 24)) / (resolution === 'quarter-hourly' ? 4 : 1);
  const hasTomorrowData = tomorrowData && tomorrowData.length > 0;
  if (hasTomorrowData) {
    for (const [idx, hour] of tomorrowData.entries()) {
      if (hour.batteryAction === undefined) {
        console.warn(`Missing key: batteryAction in tomorrow data at index ${idx}`);
        continue;
      }
      const batteryAction = getValue(hour.batteryAction);
      const solarToBattery = getValue(hour.solarToBattery);
      const gridToBattery = getValue(hour.gridToBattery);
      const batteryToHome = getValue(hour.batteryToHome);
      const batteryToGrid = getValue(hour.batteryToGrid);
      const rawSocTmrw = getValue(hour.batterySocEnd);
      const batterySocPercent = rawSocTmrw === 0 ? null : rawSocTmrw;
      const price = getBatteryChartPrice(hour.buyPrice);
      // Normalize period numbers: API may return 96-191 (continuation from today) or 0-95
      const rawPeriodNum = hour.period ?? idx;
      const tomorrowPeriodsPerDay = hourlyData?.length || (resolution === 'quarter-hourly' ? 96 : 24);
      const periodNum = hour.timestamp ? idx : (rawPeriodNum >= tomorrowPeriodsPerDay ? rawPeriodNum - tomorrowPeriodsPerDay : rawPeriodNum);
      const dataSource = hour.dataSource ?? 'predicted';

      let xPosition: number;
      if (resolution === 'quarter-hourly') {
        xPosition = todayHours + (periodNum + 1) / 4;
      } else {
        xPosition = todayHours + periodNum + 1;
      }

      chartData.push({
        hour: xPosition,
        periodNum,
        hourLabel: periodToTimeString(periodNum, resolution, hour.timestamp),
      timestamp: hour.timestamp,
        batterySocPercent,
        action: batteryAction,
        solarCharging: solarToBattery,
        gridCharging: gridToBattery,
        homeDischarging: batteryToHome > 0 ? -batteryToHome : 0,
        gridDischarging: batteryToGrid > 0 ? -batteryToGrid : 0,
        price,
        dataSource,
        isActual: false,
        isPredicted: true,
        isTomorrow: true,
        batterySocEndFormatted: hour.batterySocEnd,
        batteryActionFormatted: hour.batteryAction,
        buyPriceFormatted: hour.buyPrice,
        solarToBatteryFormatted: hour.solarToBattery,
        gridToBatteryFormatted: hour.gridToBattery,
        batteryToHomeFormatted: hour.batteryToHome,
        batteryToGridFormatted: hour.batteryToGrid
      });
    }
  }

  // Period 23 is at x=24 (period END), so today-only maxHour is naturally 24
  const maxHourValue = hasTomorrowData
    ? Math.max(...chartData.map(d => d.hour))
    : todayHours;
  const duration = resolution === 'quarter-hourly' ? 0.25 : 1;
  const xAxisTicks = dashboardHourTicks(todayHours, maxHourValue);

  // Find predicted hours range for today (same logic as EnergyFlowChart)
  const firstPredictedIdx = chartData.findIndex(d => !d.isActual && !d.isTomorrow);
  const lastTodayIdx = chartData.findIndex(d => d.isTomorrow);
  const firstPredictedHour = firstPredictedIdx > -1 ? chartData[firstPredictedIdx].hour : null;
  const lastTodayHour = lastTodayIdx > -1 ? chartData[lastTodayIdx - 1]?.hour : maxHourValue;

  const maxAction = Math.max(
    ...chartData.map(d => (d.solarCharging || 0) + (d.gridCharging || 0)),
    ...chartData.map(d => Math.abs((d.homeDischarging || 0) + (d.gridDischarging || 0))),
    1
  );

  const currencyUnit = [...hourlyData, ...(tomorrowData ?? [])]
    .find(hour => hour.buyPrice?.unit)?.buyPrice?.unit;
  const priceUnit = currencyUnit
    ? (currencyUnit.includes('/kWh') ? currencyUnit : `${currencyUnit}/kWh`) : '';

  return (
    <div className="min-w-0 bg-white dark:bg-gray-800 p-3 sm:p-6 rounded-lg shadow">
      <p className="sm:hidden text-xs text-gray-500 dark:text-gray-400">Svep i sidled för att se hela grafen.</p>
      <div className="overflow-x-auto" role="region" aria-label="Batteri och elpris över tid" tabIndex={0}>
      <div className="h-[340px] sm:h-80" style={{ minWidth: hasTomorrowData ? 1000 : 640 }}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={chartData} margin={{ top: 5, right: 5, left: 5, bottom: 5 }}>
            <CartesianGrid stroke={colors.grid} strokeOpacity={isDarkMode ? 0.12 : 0.3} strokeWidth={0.5} />
            <XAxis
              dataKey="hour"
              type="number"
              domain={[0, maxHourValue]}
              interval={0}
              tick={{ fill: colors.text, fontSize: 12 }}
              axisLine={{ stroke: colors.text }}
              tickLine={{ stroke: colors.text }}
              ticks={xAxisTicks}
              tickFormatter={(value: number) => {
                const point = periodAfterBoundary(chartData, value, duration);
                return formatDashboardHour(value, todayHours, maxHourValue, resolution, point?.timestamp);
              }}
            />
            
            {/* Left Y-axis for Battery SOC (%) */}
            <YAxis
              yAxisId="left"
              width={60}
              stroke={colors.text}
              domain={[0, 100]}
              tick={{ fill: colors.text, fontSize: 12 }}
              tickFormatter={(value) => `${Math.round(value)}%`}
              label={{
                value: "Batterinivå (%)",
                angle: -90,
                position: 'insideLeft',
                style: { textAnchor: 'middle', dominantBaseline: 'central', fill: colors.text }
              }}
            />

            {/* Right Y-axis for Battery Actions (kWh) */}
            <YAxis
              yAxisId="action"
              orientation="right"
              width={84}
              stroke={colors.text}
              domain={[-maxAction * 1.2, maxAction * 1.2]}
              tick={{ fill: colors.text, fontSize: 12 }}
              tickFormatter={(value) => value.toLocaleString('sv-SE', {minimumFractionDigits: 1, maximumFractionDigits: 1})}
              label={{
                value: "Batteriflöde (kWh)",
                angle: 90,
                position: 'insideRight',
                offset: 24,
                style: { textAnchor: 'middle', dominantBaseline: 'central', fill: colors.text }
              }}
            />
            
            <YAxis
              yAxisId="price"
              orientation="right"
              width={70}
              stroke={colors.price}
              domain={['auto', 'auto']}
              tick={{ fill: colors.price, fontSize: 12 }}
              tickFormatter={(value) => value.toLocaleString('sv-SE', { maximumFractionDigits: 2 })}
              label={{ value: priceUnit, angle: 90, position: 'insideRight', fill: colors.price }}
            />

            <Tooltip
              content={({ active, payload }) => {
                if (!active || !payload?.length) return null;
                const boundary = payload[0].payload;
                const data = periodAfterBoundary(chartData, boundary.hour, duration);
                if (!data) return null;
                const timeRange = periodToTimeRange(data.periodNum, resolution, data.timestamp);
                const label = data.isTomorrow ? `Imorgon ${timeRange}` : timeRange;
                return (
                  <div style={{ backgroundColor: colors.tooltip, border: `1px solid ${colors.tooltipBorder}`, borderRadius: '8px', padding: '10px', color: colors.text }}>
                    <p style={{ fontWeight: 'bold', marginBottom: 4 }}>{label}</p>
                    <p style={{ color: colors.soc }}>Batterinivå vid start: {boundary.batterySocEndFormatted?.text ?? (boundary.batterySocPercent == null ? '—' : `${boundary.batterySocPercent} %`)}</p>
                    <p style={{ color: colors.price }}>Elpris: {data.price === null ? "Ej tillgänglig" : (data.buyPriceFormatted?.text ?? `${data.price}`)}</p>
                    {data.solarCharging > 0 && <p style={{ color: colors.solarCharging }}>Sol → batteri: {data.solarToBatteryFormatted?.text ?? `${data.solarCharging}`}</p>}
                    {data.gridCharging > 0 && <p style={{ color: colors.gridCharging }}>Elnät → batteri: {data.gridToBatteryFormatted?.text ?? `${data.gridCharging}`}</p>}
                    {data.homeDischarging < 0 && <p style={{ color: colors.homeDischarging }}>Batteri → hus: {data.batteryToHomeFormatted?.text ?? `${-data.homeDischarging}`}</p>}
                    {data.gridDischarging < 0 && <p style={{ color: colors.gridDischarging }}>Batteri → elnät: {data.batteryToGridFormatted?.text ?? `${-data.gridDischarging}`}</p>}
                  </div>
                );
              }}
            />
            
            <ReferenceLine yAxisId="action" y={0} stroke={colors.grid} />

            {/* Hourly vertical grid lines - extend for tomorrow data */}
            {Array.from({ length: maxHourValue + 1 }, (_, i) => (
              <ReferenceLine
                key={`hour-${i}`}
                x={i}
                yAxisId="left"
                stroke={colors.grid}
                strokeOpacity={isDarkMode ? 0.12 : 0.3}
                strokeWidth={0.5}
              />
            ))}

            {/* Overlay for predicted hours (today only) */}
            {firstPredictedHour !== null && (
              <ReferenceArea
                yAxisId="left"
                x1={firstPredictedHour}
                x2={lastTodayHour}
                fill={isDarkMode ? 'rgba(120,120,120,0.12)' : 'rgba(120,120,120,0.10)'}
                ifOverflow="hidden"
              />
            )}

            {/* Grey background for tomorrow's data */}
            {hasTomorrowData && (
              <ReferenceArea
                yAxisId="left"
                x1={todayHours}
                x2={maxHourValue}
                fill={isDarkMode ? 'rgba(120,120,120,0.12)' : 'rgba(120,120,120,0.08)'}
              />
            )}

            {/* Today/tomorrow divider */}
            {hasTomorrowData && (
              <ReferenceLine
                x={todayHours}
                yAxisId="left"
                stroke="#9CA3AF"
                strokeWidth={0.5}
                strokeOpacity={0.4}
                label={{ value: "Imorgon", position: 'insideTopRight', fontSize: 11, fill: '#9CA3AF', fillOpacity: 0.4 }}
              />
            )}

            <Area
              yAxisId="left"
              type="monotone"
              dataKey="batterySocPercent"
              stroke={colors.soc}
              strokeWidth={2}
              fill={colors.soc}
              fillOpacity={0.1}
              name={"Batterinivå"}
            />

            <Area
              yAxisId="action"
              type="stepBefore"
              dataKey="solarCharging"
              stackId="charge"
              stroke={colors.solarCharging}
              strokeWidth={1}
              fill={colors.solarCharging}
              fillOpacity={0.7}
              name={"Sol → batteri"}
              dot={false}
              connectNulls={false}
            />
            <Area
              yAxisId="action"
              type="stepBefore"
              dataKey="gridCharging"
              stackId="charge"
              stroke={colors.gridCharging}
              strokeWidth={1}
              fill={colors.gridCharging}
              fillOpacity={0.7}
              name={"Elnät → batteri"}
              dot={false}
              connectNulls={false}
            />
            <Area
              yAxisId="action"
              type="stepBefore"
              dataKey="homeDischarging"
              stackId="discharge"
              stroke={colors.homeDischarging}
              strokeWidth={1}
              fill={colors.homeDischarging}
              fillOpacity={0.7}
              name={"Batteri → hus"}
              dot={false}
              connectNulls={false}
            />
            <Area
              yAxisId="action"
              type="stepBefore"
              dataKey="gridDischarging"
              stackId="discharge"
              stroke={colors.gridDischarging}
              strokeWidth={1}
              fill={colors.gridDischarging}
              fillOpacity={0.7}
              name={"Batteri → elnät"}
              dot={false}
              connectNulls={false}
            />
            <Line
              yAxisId="price"
              dataKey="price"
              type="stepBefore"
              name={"Elpris"}
              className="electricity-price-line"
              stroke={colors.price}
              strokeWidth={2}
              dot={false}
              activeDot={false}
              connectNulls={false}
              isAnimationActive={false}
            />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      </div>

      {/* Custom Legend */}
      <div className="flex flex-wrap justify-center gap-6 mt-1 text-sm">
        <div className="flex items-center">
          <div className="w-4 border-t-2 mr-2" style={{ borderColor: colors.price }}></div>
          <span className="text-gray-700 dark:text-gray-300">Elpris{priceUnit ? ` (${priceUnit})` : ''}</span>
        </div>
        <div className="flex items-center">
          <div className="w-4 h-3 rounded mr-2" style={{ backgroundColor: colors.soc }}></div>
          <span className="text-gray-700 dark:text-gray-300">Batterinivå</span>
        </div>
        <div className="flex items-center">
          <div className="w-4 h-3 rounded mr-2" style={{ backgroundColor: colors.solarCharging }}></div>
          <span className="text-gray-700 dark:text-gray-300">Sol → batteri</span>
        </div>
        <div className="flex items-center">
          <div className="w-4 h-3 rounded mr-2" style={{ backgroundColor: colors.gridCharging }}></div>
          <span className="text-gray-700 dark:text-gray-300">Elnät → batteri</span>
        </div>
        <div className="flex items-center">
          <div className="w-4 h-3 rounded mr-2" style={{ backgroundColor: colors.homeDischarging }}></div>
          <span className="text-gray-700 dark:text-gray-300">Batteri → hus</span>
        </div>
        <div className="flex items-center">
          <div className="w-4 h-3 rounded mr-2" style={{ backgroundColor: colors.gridDischarging }}></div>
          <span className="text-gray-700 dark:text-gray-300">Batteri → elnät</span>
        </div>
      </div>
    </div>
  );
};

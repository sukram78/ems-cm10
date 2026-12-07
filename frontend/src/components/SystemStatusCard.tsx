import React, { useState, useEffect, useMemo } from 'react';
import api from '../lib/api';
import { useDashboardData } from '../hooks/useDashboardData';
import { FormattedValue, ControlModel } from '../types';
import { DashboardResponse } from '../api/scheduleApi';
import { getIntent, isCurtailed } from '../utils/intent';
import { formatFixed } from '../utils/format';
import { 
  DollarSign, 
  Battery, 
  TrendingUp,
  TrendingDown,
  AlertTriangle,
  Zap,
  Home
} from 'lucide-react';



// StatusCard component
export interface StatusCardProps {
  title: string;
  keyMetric: string;
  keyValue: number | string;
  keyUnit: string;
  keyAnnotation?: string[];
  // Small marker rendered under the headline (e.g. "Curtailed (No Export)").
  // Kept separate from keyValue so a long marker can't widen the text-3xl
  // headline past the card edge -- issue #676.
  keyBadge?: string;
  metrics: Array<{
    label: string;
    value: number | string;
    unit: string;
    icon?: React.ComponentType<{ className?: string }>;
    color?: 'green' | 'red' | 'yellow' | 'blue';
    pill?: boolean;
    breakdown?: string[];
  }>;
  color: 'blue' | 'green' | 'yellow' | 'red' | 'purple';
  icon: React.ComponentType<{ className?: string }>;
  className?: string;
  systemMode?: string;
  headerRight?: React.ReactNode;
}

export const StatusCard: React.FC<StatusCardProps> = ({
  title,
  icon: Icon,
  color,
  keyMetric,
  keyValue,
  keyUnit,
  keyAnnotation,
  keyBadge,
  metrics,
  className = "",
  systemMode,
  headerRight
}) => {
  const colorClasses = {
    blue: 'bg-blue-50 border-blue-200 dark:bg-blue-900/20 dark:border-blue-800',
    green: 'bg-green-50 border-green-200 dark:bg-green-900/20 dark:border-green-800',
    red: 'bg-red-50 border-red-200 dark:bg-red-900/20 dark:border-red-800',
    yellow: 'bg-yellow-50 border-yellow-200 dark:bg-yellow-900/20 dark:border-yellow-800',
    purple: 'bg-purple-50 border-purple-200 dark:bg-purple-900/20 dark:border-purple-800'
  };

  const iconColorClasses = {
    blue: 'text-blue-600 dark:text-blue-400',
    green: 'text-green-600 dark:text-green-400',
    red: 'text-red-600 dark:text-red-400',
    yellow: 'text-yellow-600 dark:text-yellow-400',
    purple: 'text-purple-600 dark:text-purple-400'
  };

  const metricColorClasses: Record<string, string> = {
    green: 'text-green-600 dark:text-green-400',
    red: 'text-red-600 dark:text-red-400',
    yellow: 'text-yellow-600 dark:text-yellow-400',
    blue: 'text-blue-600 dark:text-blue-400'
  };

  const pillColorClasses: Record<string, string> = {
    green: 'bg-green-100 text-green-800 dark:bg-green-900/30 dark:text-green-400',
    red: 'bg-red-100 text-red-800 dark:bg-red-900/30 dark:text-red-400',
    yellow: 'bg-yellow-100 text-yellow-800 dark:bg-yellow-900/30 dark:text-yellow-400',
    blue: 'bg-gray-100 text-gray-800 dark:bg-gray-800 dark:text-gray-300'
  };

  return (
    <div className={`min-w-0 border rounded-lg p-5 sm:p-6 flex flex-col ${colorClasses[color]} ${className}`}>
      <div className="flex min-h-14 items-start justify-between gap-3 mb-3">
        <div className="flex min-w-0 items-start gap-3">
          <Icon className={`h-6 w-6 shrink-0 mt-0.5 ${iconColorClasses[color]}`} />
          <h3 className="min-w-0 text-lg font-semibold text-gray-900 dark:text-gray-100 break-words">{title}</h3>
        </div>
        {headerRight}
      </div>
      <div className="min-w-0 mb-5">
        <p className="min-h-10 text-sm text-gray-600 dark:text-gray-400">{keyMetric}</p>
        <p className="text-2xl sm:text-3xl font-bold text-gray-900 dark:text-gray-100 tabular-nums [overflow-wrap:anywhere]">
          {keyValue}{keyUnit && <span className="text-lg font-normal text-gray-600 dark:text-gray-400 ml-2">{keyUnit}</span>}
        </p>
        {keyBadge && <span className="mt-1 inline-flex rounded-md bg-stone-100 px-2 py-0.5 text-xs font-medium text-stone-600 dark:bg-stone-800 dark:text-stone-300">{keyBadge}</span>}
        {!!keyAnnotation?.length && <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-gray-500 dark:text-gray-400">{keyAnnotation.map(line => <span key={line}>{line}</span>)}</div>}
      </div>
      <div className="space-y-3">
        {metrics.map((metric, index) => <div key={index} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)] items-start gap-x-3 gap-y-1">
          <div className="flex min-w-0 items-start text-sm text-gray-700 dark:text-gray-300">
            {metric.icon && <metric.icon className="h-4 w-4 shrink-0 mr-2 mt-0.5 text-gray-500 dark:text-gray-400" />}
            <span className="break-words">{metric.label}</span>
          </div>
          <div className="min-w-0 text-right tabular-nums [overflow-wrap:anywhere]">
            <span className={`text-sm font-semibold ${metric.pill && metric.color ? 'inline-block px-2 py-0.5 rounded-md ' + pillColorClasses[metric.color] : metric.color ? metricColorClasses[metric.color] : 'text-gray-900 dark:text-gray-100'}`}>
              {metric.value}{metric.unit && <span className="opacity-70 ml-1">{metric.unit}</span>}
            </span>
          </div>
          {!!metric.breakdown?.length && <div className="col-span-2 flex flex-wrap justify-end gap-x-4 gap-y-1 text-xs text-gray-500 dark:text-gray-400">{metric.breakdown.map(line => <span key={line}>{line}</span>)}</div>}
          {systemMode === 'demo' && metric.label === 'Dagens besparing' && <span className="col-span-2 text-xs text-gray-500">teoretiskt</span>}
        </div>)}
      </div>
    </div>
  );
};

interface SystemStatusCardProps {
  className?: string;
  systemMode?: string;
  // ISO date (YYYY-MM-DD) of a historical day; omit for today's live view.
  // On a historical day only the day's Cost & Savings is shown — the live
  // power/battery tiles and current inverter status don't apply to the past.
  date?: string;
}

// Issue #287: tomorrow's own slice isn't a backend field - it's the full-horizon
// total minus today's slice. Formats to the same "<number> <unit>" shape as
// the backend's FormattedValue.text.
const formatDelta = (full?: FormattedValue | null, today?: FormattedValue): string | undefined => {
  if (!full || !today) return undefined;
  const delta = full.value - today.value;
  return `${formatFixed(delta, 2)} ${today.unit}`;
};

const DASHBOARD_REFRESH_MS = 60000;

const SystemStatusCard: React.FC<SystemStatusCardProps> = ({ className = "", systemMode, date }) => {
  const { data: dashboardData, loading: dashboardLoading, error: dashboardError } = useDashboardData(date, 'quarter-hourly', date ? 0 : DASHBOARD_REFRESH_MS);
  const [inverterData, setInverterData] = useState<any>(null);
  const [inverterLoading, setInverterLoading] = useState(true);
  const [inverterError, setInverterError] = useState<string | null>(null);

  useEffect(() => {
    // Inverter status is live-only; a historical day never needs it.
    if (date) {
      setInverterLoading(false);
      return;
    }
    const fetchInverterData = async () => {
      try {
        setInverterLoading(true);
        const inverterResponse = await api.get('/api/growatt/inverter_status');
        setInverterData(inverterResponse.data);
        setInverterError(null);
      } catch (err) {
        console.error('Failed to fetch inverter data:', err);
        const errorMessage = err instanceof Error ? err.message : "Okänt fel";
        setInverterError(`Kunde inte hämta växelriktardata: ${errorMessage}`);
      } finally {
        setInverterLoading(false);
      }
    };

    fetchInverterData();
    const interval = setInterval(fetchInverterData, DASHBOARD_REFRESH_MS);
    return () => clearInterval(interval);
  }, [date]);

  const statusData = useMemo(() => {
    if (!dashboardData || !inverterData) return {};

    // Validate dashboard data structure
    if (typeof dashboardData !== 'object') {
      console.error(`Invalid dashboard data structure: Unknown error`);
      return {};
    }

    // Check for required battery data
    if (dashboardData.batterySoc === undefined) {
      console.warn('BACKEND ISSUE: Missing batterySoc in dashboardData');
    }
    if (dashboardData.batterySoe === undefined) {
      console.warn('BACKEND ISSUE: Missing batterySoe in dashboardData');
    }
    if (dashboardData.batteryCapacity === undefined) {
      console.warn('BACKEND ISSUE: Missing batteryCapacity in dashboardData');
    }

    // Check for missing keys in summary data (comment out missing field check)
    // batteryCycleCost is not in the summary interface
    if (dashboardData.summary?.gridOnlyCost === undefined) {
      console.warn('Missing key: summary.gridOnlyCost in dashboardData');
    }
    if (dashboardData.summary?.optimizedCost === undefined) {
      console.warn('Missing key: summary.optimizedCost in dashboardData');
    }
    if (dashboardData.totalDailySavings === undefined) {
      console.warn('Missing key: totalDailySavings in dashboardData');
    }

    // Get current battery power and status from quarterly or hourly data
    const now = new Date();
    const currentHour = now.getHours();
    const currentMinute = now.getMinutes();

    // Calculate current period index (0-95) for quarterly resolution
    const currentPeriodIndex = currentHour * 4 + Math.floor(currentMinute / 15);

    // Find current period data - supports both hourly (24 periods) and quarterly (96 periods)
    const currentHourData = dashboardData.hourlyData?.length === 24
      ? dashboardData.hourlyData.find((h) => h.period === currentHour)  // Hourly mode
      : dashboardData.hourlyData?.[currentPeriodIndex];  // Quarterly mode (direct array access)

    // Validate hourlyData exists
    if (!dashboardData.hourlyData || !Array.isArray(dashboardData.hourlyData)) {
      console.warn('BACKEND ISSUE: Missing or invalid hourlyData array in dashboardData');
    }

    // Get actual battery mode from inverter status (not schedule) -- only
    // meaningful for tou_register installs; vpp_power/period_list have no
    // mode register, see docs/superpowers/specs/2026-07-29-control-model-display-design.md.
    const controlModel: ControlModel = inverterData.controlModel ?? 'tou_register';
    const actualBatteryMode = controlModel === 'tou_register' ? inverterData.batteryMode : undefined;

    // Check for missing keys in hourly data
    if (currentHourData && currentHourData.batteryAction === undefined) {
      console.warn('Missing key: batteryAction in currentHourData');
    }

    const livePower = inverterData.batteryChargePower == null || inverterData.batteryDischargePower == null
      ? null : inverterData.batteryChargePower - inverterData.batteryDischargePower;
    const batteryPower = livePower == null ? null : Math.abs(livePower);
    const batteryStatus = livePower == null ? "Okänd" :
      livePower > 0.1 ? "Laddar" : livePower < -0.1 ? "Urladdar" :
      inverterData.dischargeStopSoc != null && inverterData.batterySoc != null && inverterData.batterySoc <= inverterData.dischargeStopSoc
        ? "Vänteläge" : "Väntar";

    const intentDisplayNames: Record<string, string> = {
      GRID_CHARGING: "Laddning från elnät",
      SOLAR_STORAGE: "Lagring av solenergi",
      LOAD_SUPPORT: "Försörjning av huset",
      BATTERY_EXPORT: "Försäljning till elnät",
      SOLAR_EXPORT: "Exporterar solenergi",
      IDLE: "Behåll energin",
    };
    const rawIntent = (currentHourData ? getIntent(currentHourData) : "Schema saknas").toUpperCase().replace(/ /g, '_');
    // Curtailment doesn't replace the intent (a curtailed period can still
    // be charging, e.g. SOLAR_STORAGE) -- keep the intent as the headline and
    // surface curtailment as its own badge (issue #676: appending
    // " — Curtailed (No Export)" made the text-3xl headline overflow the card).
    const strategicIntent = inverterData.scheduleAvailable === false
      ? "Schema saknas – egenförbrukning" : intentDisplayNames[rawIntent] ?? rawIntent;
    const strategicIntentCurtailed = currentHourData ? isCurtailed(currentHourData) : false;

    return {
      strategicIntent,
      strategicIntentCurtailed,
      costAndSavings: {
        todaysCost: (() => {
          if (!dashboardData.summary?.netGridCost) {
            throw new Error('MISSING DATA: summary.netGridCost is required for cost display');
          }
          return dashboardData.summary.netGridCost;
        })(),
        todaysSavings: (() => {
          if (!dashboardData.summary?.netSavings) {
            throw new Error('MISSING DATA: summary.netSavings is required for savings display');
          }
          return dashboardData.summary.netSavings;
        })(),
        gridOnlyCost: (() => {
          if (!dashboardData.summary?.gridOnlyCost) {
            throw new Error('MISSING DATA: summary.gridOnlyCost is required for cost comparison');
          }
          return dashboardData.summary.gridOnlyCost;
        })(),
        percentageSaved: (() => {
          if (!dashboardData.summary?.netSavingsPercentage) {
            throw new Error('MISSING DATA: summary.netSavingsPercentage is required for percentage display');
          }
          return dashboardData.summary.netSavingsPercentage;
        })(),
        // Issue #287: full-horizon totals, present only when the DP is
        // running a 2-day plan. Legitimately absent otherwise - no throw.
        // Tomorrow's own slice isn't a backend field - it's the remainder
        // of the full-horizon total after subtracting today's slice.
        horizonDays: dashboardData.summary?.horizonDays ?? 1,
        netGridCostFullHorizon: dashboardData.summary?.netGridCostFullHorizon ?? null,
        netSavingsFullHorizon: dashboardData.summary?.netSavingsFullHorizon ?? null,
        tomorrowCostText: formatDelta(
          dashboardData.summary?.netGridCostFullHorizon,
          dashboardData.summary?.netGridCost
        ),
        tomorrowSavingsText: formatDelta(
          dashboardData.summary?.netSavingsFullHorizon,
          dashboardData.summary?.netSavings
        ),
      },
      batteryStatus: {
        soc: (() => {
          if (!dashboardData.batterySoc) {
            throw new Error('MISSING DATA: batterySoc is required for battery status display');
          }
          return dashboardData.batterySoc as any;
        })(),
        soe: (() => {
          if (!dashboardData.batterySoe) {
            throw new Error('MISSING DATA: batterySoe is required for battery energy display');
          }
          return dashboardData.batterySoe as any;
        })(),
        power: batteryPower,
        status: batteryStatus,
        // Use the actual inverter battery mode instead of optimization schedule
        batteryMode: actualBatteryMode
      },
      realTimePower: (() => {
        if (!dashboardData.realTimePower) {
          throw new Error('MISSING DATA: realTimePower is required for power flow display');
        }
        return dashboardData.realTimePower as any;
      })(),
      batteryCapacity: (() => {
        if (!dashboardData.batteryCapacity) {
          throw new Error('MISSING DATA: batteryCapacity is required for battery capacity display');
        }
        return dashboardData.batteryCapacity;
      })()
    };
  }, [dashboardData, inverterData]);

  const isLoading = dashboardLoading || (!date && inverterLoading);
  const error = dashboardError || (!date && inverterError) || null;

  if (isLoading) {
    return (
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {[...Array(3)].map((_, i) => (
          <div key={i} className="border rounded-lg p-6 bg-gray-50 animate-pulse">
            <div className="h-8 bg-gray-200 rounded mb-4"></div>
            <div className="h-10 bg-gray-200 rounded mb-6"></div>
            <div className="space-y-3">
              <div className="h-5 bg-gray-200 rounded"></div>
              <div className="h-5 bg-gray-200 rounded"></div>
              <div className="h-5 bg-gray-200 rounded"></div>
            </div>
          </div>
        ))}
      </div>
    );
  }

  if (error) {
    return (
      <div className="text-red-600 text-center p-4 border border-red-200 rounded-lg bg-red-50">
        <AlertTriangle className="h-6 w-6 mx-auto mb-2" />
        {error}
      </div>
    );
  }

  // Historical day: show only the day's Cost & Savings (see the `date` prop
  // note). The live power/battery tiles and current inverter status don't
  // apply to a past day, and a persisted day's plan is always single-horizon.
  if (date) {
    const s = dashboardData?.summary;
    if (!s?.netGridCost) {
      return (
        <div className="text-gray-500 dark:text-gray-400 text-center p-4 border border-gray-200 dark:border-gray-700 rounded-lg">
          Ingen besparingssammanställning finns för dagen.
        </div>
      );
    }
    const savingsValue = s.netSavings?.value ?? 0;
    const pctValue = s.netSavingsPercentage?.value ?? 0;
    return (
      <div className={`grid grid-cols-1 lg:grid-cols-3 gap-6 ${className}`}>
        <StatusCard
          title={"Kostnad och besparing"}
          icon={DollarSign}
          color="blue"
          keyMetric={"Nettokostnad för elnät"}
          keyValue={s.netGridCost.text}
          keyUnit=""
          metrics={[
            { label: "Kostnad med enbart elnät", value: s.gridOnlyCost?.text ?? '—', unit: "", icon: DollarSign },
            {
              label: "Nettobesparing",
              value: s.netSavings?.text ?? '—',
              unit: "",
              icon: DollarSign,
              color: savingsValue >= 0 ? 'green' : 'red',
            },
            {
              label: "Besparing i procent",
              value: `${s.netSavingsPercentage?.text ?? '—'} sparat`,
              unit: "",
              icon: TrendingUp,
              color: pctValue >= 0 ? 'green' : 'red',
              pill: true,
            },
          ]}
          systemMode={systemMode}
        />
      </div>
    );
  }

  const cards = [
    {
      title: "Husets effekt",
      icon: Zap,
      color: "blue" as const,
      keyMetric: "Solproduktion",
      keyValue: statusData.realTimePower?.solarPower?.text || '0 W',
      keyUnit: "",
      keyAnnotation: undefined as string[] | undefined,
      keyBadge: undefined as string | undefined,
      metrics: [
        {
          label: "Husets förbrukning",
          value: statusData.realTimePower?.homeLoadPower?.text || '0 W',
          unit: "",
          icon: Home
        },
        {
          label: "Elnät",
          value: (statusData.realTimePower?.gridExportPower?.value || 0) > 0.1 ? `${statusData.realTimePower?.gridExportPower?.text} Export ↑` :
                 (statusData.realTimePower?.gridImportPower?.value || 0) > 0.1 ? `${statusData.realTimePower?.gridImportPower?.text} Import ↓` : "Balans",
          unit: "",
          icon: Zap,
          color: (statusData.realTimePower?.gridExportPower?.value || 0) > 0.1 ? 'green' as const :
                 (statusData.realTimePower?.gridImportPower?.value || 0) > 0.1 ? 'red' as const : 'blue' as const,
          pill: true
        },
        {
          label: "Batteri",
          value: (statusData.realTimePower?.netBatteryPower?.value || 0) > 0.1 ? `${statusData.realTimePower?.batteryChargePower?.text} Laddar ↑` :
                 (statusData.realTimePower?.netBatteryPower?.value || 0) < -0.1 ? `${statusData.realTimePower?.batteryDischargePower?.text} Urladdar ↓` : '0 W',
          unit: "",
          icon: Battery,
          color: (statusData.realTimePower?.netBatteryPower?.value || 0) > 0.1 ? 'green' as const :
                 (statusData.realTimePower?.netBatteryPower?.value || 0) < -0.1 ? 'yellow' as const : 'blue' as const,
          pill: true
        }
      ]
    },
    {
      title: "Batteri",
      icon: Battery,
      color: "blue" as const,
      keyMetric: "Livestatus",
      keyValue: statusData.batteryStatus.status,
      keyUnit: "",
      keyAnnotation: [`Planerat: ${statusData.strategicIntent}`],
      keyBadge: (statusData.strategicIntentCurtailed
        ? "Begränsad (ingen export)"
        : undefined) as string | undefined,
      metrics: [
        {
          label: "Laddningsnivå",
          value: (() => {
            if (!statusData.batteryStatus?.soc?.display) {
              throw new Error('MISSING DATA: batterySoc.display is required for SOC display');
            }
            return statusData.batteryStatus.soc.display;
          })(),
          unit: "%",
          icon: Battery
        },
        {
          label: "Energiinnehåll",
          value: (() => {
            if (!statusData.batteryStatus?.soe?.display) {
              throw new Error('MISSING DATA: batterySoe.display is required for SOE display');
            }
            if (!statusData.batteryCapacity) {
              throw new Error('MISSING DATA: batteryCapacity is required for SOE display');
            }
            return `${statusData.batteryStatus.soe.display}/${statusData.batteryCapacity}`;
          })(),
          unit: "kWh",
          icon: Zap
        },
        ...(statusData.batteryStatus?.batteryMode ? [{
          label: "Batteriläge",
          value: (() => {
            const mode = statusData.batteryStatus.batteryMode?.toLowerCase() ?? '';
            switch (mode) {
              case 'load_first': return 'Load First';
              case 'battery_first': return 'Battery First';
              case 'grid_first': return 'Grid First';
              default: return statusData.batteryStatus.batteryMode ?? "Okänd";
            }
          })(),
          unit: "",
          icon: Battery
        }] : [])
      ]
    },
    {
      title: statusData.costAndSavings?.horizonDays === 2
        ? "Kostnad och besparing (2 dygn)"
        : "Dagens kostnad och besparing",
      icon: DollarSign,
      color: "blue" as const,
      keyMetric: "Nettokostnad för elnät",
      // Issue #287: when a 2-day plan is active, the full-horizon total is
      // the headline (a decision that defers value to tomorrow shouldn't
      // look like a loss), with a Today/Tomorrow breakdown after it.
      keyValue: statusData.costAndSavings?.horizonDays === 2
        ? statusData.costAndSavings?.netGridCostFullHorizon?.text
        : statusData.costAndSavings?.todaysCost?.text,
      keyUnit: "",
      keyAnnotation: statusData.costAndSavings?.horizonDays === 2
        ? [
            `Idag: ${statusData.costAndSavings?.todaysCost?.text}`,
            `Imorgon: ${statusData.costAndSavings?.tomorrowCostText}`,
          ]
        : undefined,
      keyBadge: "Prognos" as string | undefined,
      metrics: [
        {
          label: "Kostnad med enbart elnät",
          value: statusData.costAndSavings?.gridOnlyCost?.text,
          unit: "",
          icon: DollarSign
        },
        {
          label: "Nettobesparing",
          value: statusData.costAndSavings?.horizonDays === 2
            ? statusData.costAndSavings?.netSavingsFullHorizon?.text
            : statusData.costAndSavings?.todaysSavings?.text,
          unit: "",
          icon: DollarSign,
          color: (
            (statusData.costAndSavings?.horizonDays === 2
              ? statusData.costAndSavings?.netSavingsFullHorizon?.value
              : statusData.costAndSavings?.todaysSavings?.value) || 0
          ) >= 0 ? 'green' as const : 'red' as const,
          breakdown: statusData.costAndSavings?.horizonDays === 2
            ? [
                `Idag: ${statusData.costAndSavings?.todaysSavings?.text}`,
                `Imorgon: ${statusData.costAndSavings?.tomorrowSavingsText}`,
              ]
            : undefined
        },
        {
          label: "Besparing i procent",
          value: `${statusData.costAndSavings?.percentageSaved?.text} sparat`,
          unit: "",
          icon: TrendingUp,
          color: (statusData.costAndSavings?.percentageSaved?.value || 0) >= 0 ? 'green' as const : 'red' as const,
          pill: true
        }
      ]
    }
  ];

  return (
    <div className={`grid grid-cols-1 lg:grid-cols-3 gap-6 ${className}`}>
      {cards.map((card, index) => (
        <StatusCard
          key={index}
          title={card.title}
          icon={card.icon}
          color={card.color}
          keyMetric={card.keyMetric}
          keyValue={card.keyValue}
          keyUnit={card.keyUnit}
          keyAnnotation={card.keyAnnotation}
          keyBadge={card.keyBadge}
          metrics={card.metrics}
          systemMode={systemMode}
        />
      ))}
    </div>
  );
};

export default SystemStatusCard;
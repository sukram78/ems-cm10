import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Activity, Battery, Download, Home, Settings, Sun, Zap } from 'lucide-react';
import api from '../lib/api';
import { downloadDebugBundle } from '../lib/reportProblem';
import SystemHealthComponent from '../components/SystemHealth';
import ConnectionHistory from '../components/ConnectionHistory';
import type { HealthStatus } from '../types';
import { HomeFormSection } from '../components/settings/HomeFormSection';
import type { HomeForm } from '../components/settings/HomeFormSection';
import { PricingFormSection } from '../components/settings/PricingFormSection';
import type { PricingForm } from '../components/settings/PricingFormSection';
import { BatteryFormSection } from '../components/settings/BatteryFormSection';
import type { BatteryForm } from '../components/settings/BatteryFormSection';
import { ExternalSourcesSection, configuredExternalSources } from '../components/settings/ExternalSourcesSection';
import type { InverterForm } from '../components/settings/SensorConfigSection';
import { SavingsHistorySection } from '../components/settings/SavingsHistorySection';
import { emptyPerPlatformSensors, getActiveSensorsFlat } from '../lib/sensorDefinitions';
import type { PerPlatformSensors } from '../lib/sensorDefinitions';

// ---------------------------------------------------------------------------
// Local types
// ---------------------------------------------------------------------------

type Tab = 'home' | 'pricing' | 'battery' | 'sensors' | 'system';

interface Toast {
  type: 'success' | 'error';
  message: string;
}

// ---------------------------------------------------------------------------
// Empty form defaults
// ---------------------------------------------------------------------------

const EMPTY_BATTERY: BatteryForm = {
  totalCapacity: 0, minSoc: 0, maxSoc: 100,
  maxChargeDischargePowerKw: 0,
  cycleCostPerKwh: 0,
  awakePowerW: 300,
  efficiencyCharge: 97, efficiencyDischarge: 97,
  inverterMaxAcPowerKw: 0, inverterAcPowerMargin: 0.05,
  exportCurtailmentEnabled: false, exportCurtailmentPriceFloor: 0,
};
const EMPTY_HOME: HomeForm = {
  consumption: 3.5, consumptionStrategy: 'weather_local',
  maxFuseCurrent: 25, voltage: 230, safetyMarginFactor: 1.0,
  phaseCount: 3, powerMonitoringEnabled: true,
  managedLoadSensors: [],
};
const EMPTY_PRICING: PricingForm = {
  currency: 'SEK',
  provider: 'nordpool_official', nordpoolConfigEntryId: '',
  nordpoolEntity: '',
  octopusImportTodayEntity: '', octopusImportTomorrowEntity: '',
  octopusExportTodayEntity: '', octopusExportTomorrowEntity: '',
  entsoeEntity: '',
  area: '', markupRate: 0, vatMultiplier: 1.25, additionalCosts: 0,
  taxReduction: 0, spotMultiplier: 1.0, exportSpotMultiplier: 1.0,
};
const EMPTY_INVERTER: InverterForm = { inverterPlatform: 'growatt_server_min', deviceId: '', controlMode: 'tou' };

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const SettingsPage: React.FC = () => {

  const [searchParams] = useSearchParams();

  // ── active tab ─────────────────────────────────────────────────────────
  const validTabs: Tab[] = ['home', 'pricing', 'battery', 'sensors', 'system'];
  const initialTab = searchParams.get('tab') as Tab;
  const [tab, setTab] = useState<Tab>(validTabs.includes(initialTab) ? initialTab : 'sensors');

  // ── form state ─────────────────────────────────────────────────────────
  const [batteryForm, setBatteryForm] = useState<BatteryForm>(EMPTY_BATTERY);
  const [homeForm, setHomeForm] = useState<HomeForm>(EMPTY_HOME);
  const [pricingForm, setPricingForm] = useState<PricingForm>(EMPTY_PRICING);
  const [directNordPool, setDirectNordPool] = useState(false);
  const [directSolar, setDirectSolar] = useState(false);
  const [standalone, setStandalone] = useState(false);
  const [inverterForm, setInverterForm] = useState<InverterForm>(EMPTY_INVERTER);
  const [sensors, setSensors] = useState<PerPlatformSensors>(emptyPerPlatformSensors());

  // ── saved snapshots (for dirty detection) ──────────────────────────────
  const savedBattery = useRef<string>('');
  const savedHome = useRef<string>('');
  const savedPricing = useRef<string>('');
  const savedInverter = useRef<string>('');
  const savedSensors = useRef<string>('');

  // Sensor keys arrive in arbitrary order from different sources (backend
  // load vs. auto-configure merge), so sort keys recursively before comparing.
  const stableStringify = (obj: unknown): string => {
    const sortKeys = (val: unknown): unknown => {
      if (val && typeof val === 'object' && !Array.isArray(val)) {
        const sorted: Record<string, unknown> = {};
        for (const k of Object.keys(val as Record<string, unknown>).sort()) {
          sorted[k] = sortKeys((val as Record<string, unknown>)[k]);
        }
        return sorted;
      }
      return val;
    };
    return JSON.stringify(sortKeys(obj));
  };

  const isDirty: Record<Tab, boolean> = {
    home: JSON.stringify(homeForm) !== savedHome.current,
    pricing: JSON.stringify(pricingForm) !== savedPricing.current,
    battery:
      JSON.stringify(batteryForm) !== savedBattery.current ||
      JSON.stringify(inverterForm) !== savedInverter.current,
    sensors: stableStringify(sensors) !== savedSensors.current,
    system: false,
  };

  // ── loading / saving / error state ────────────────────────────────────
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<Toast | null>(null);

  // ── health status map (sensor_key → status) ────────────────────────────
  const [sensorStatus, setSensorStatus] = useState<Record<string, HealthStatus>>({});


  // ── sensor group expand state ─────────────────────────────────────────

  // ── auto-configure ────────────────────────────────────────────────────

  // ── auto-dismiss toast ────────────────────────────────────────────────
  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 4000);
    return () => clearTimeout(t);
  }, [toast]);

  // ── load all settings on mount ────────────────────────────────────────
  const loadAll = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [settingsRes, healthRes] = await Promise.all([
        api.get('/api/settings'),
        api.get('/api/system-health').catch(() => ({ data: null })),
      ]);

      const s = settingsRes.data;
      const bat_s = s.battery ?? {};
      const home_s = s.home ?? {};
      const elec_s = s.electricityPrice ?? {};
      const prov_s = s.energyProvider ?? {};
      const growatt_s = s.growatt ?? {};
      const nordpool = prov_s.nordpoolOfficial ?? {};
      const nordpoolCustom = prov_s.nordpoolHacs ?? {};
      const octopus = prov_s.octopus ?? {};
      const entsoe = prov_s.entsoe ?? {};

      const bat: BatteryForm = {
        peakImportLimitKw: bat_s.peakImportLimitKw,
        peakExportLimitKw: bat_s.peakExportLimitKw,
        totalCapacity: bat_s.totalCapacity ?? 0,
        minSoc: bat_s.minSoc ?? 0,
        maxSoc: bat_s.maxSoc ?? 100,
        maxChargeDischargePowerKw: bat_s.maxChargePowerKw ?? 0,
        cycleCostPerKwh: bat_s.cycleCostPerKwh ?? 0,
        awakePowerW: bat_s.awakePowerW ?? 300,
        efficiencyCharge: (bat_s.efficiencyCharge ?? 0.97) * 100,
        efficiencyDischarge: (bat_s.efficiencyDischarge ?? 0.95) * 100,
        inverterMaxAcPowerKw: bat_s.inverterMaxAcPowerKw ?? 0,
        inverterAcPowerMargin: bat_s.inverterAcPowerMargin ?? 0.05,
        exportCurtailmentEnabled: bat_s.exportCurtailmentEnabled ?? false,
        exportCurtailmentPriceFloor: bat_s.exportCurtailmentPriceFloor ?? 0,
      };
      setBatteryForm(bat);
      savedBattery.current = JSON.stringify(bat);

      const h: HomeForm = {
        consumption: home_s.defaultHourly ?? 3.5,
        consumptionStrategy: home_s.consumptionStrategy ?? 'fixed',
        maxFuseCurrent: home_s.maxFuseCurrent ?? 25,
        voltage: home_s.voltage ?? 230,
        safetyMarginFactor: home_s.safetyMargin ?? 1.0,
        phaseCount: home_s.phaseCount ?? 3,
        powerMonitoringEnabled: home_s.powerMonitoringEnabled ?? true,
        managedLoadSensors: home_s.managedLoadSensors ?? [],
      };
      setHomeForm(h);
      savedHome.current = JSON.stringify(h);

      const p: PricingForm = {
        currency: home_s.currency ?? '',
        provider: prov_s.provider ?? 'nordpool_official',
        nordpoolConfigEntryId: nordpool.configEntryId ?? '',
        nordpoolEntity: nordpoolCustom.entity ?? '',
        octopusImportTodayEntity: octopus.importTodayEntity ?? '',
        octopusImportTomorrowEntity: octopus.importTomorrowEntity ?? '',
        octopusExportTodayEntity: octopus.exportTodayEntity ?? '',
        octopusExportTomorrowEntity: octopus.exportTomorrowEntity ?? '',
        entsoeEntity: entsoe.entity ?? '',
        area: elec_s.area ?? '',
        markupRate: elec_s.markupRate ?? 0,
        vatMultiplier: elec_s.vatMultiplier ?? 1.25,
        additionalCosts: elec_s.additionalCosts ?? 0,
        taxReduction: elec_s.taxReduction ?? 0,
        spotMultiplier: elec_s.spotMultiplier ?? 1.0,
        exportSpotMultiplier: elec_s.exportSpotMultiplier ?? 1.0,
      };
      setPricingForm(p);
      setDirectNordPool(s.electricityPriceSource?.source === 'nordpool_direct' && p.provider === 'nordpool_official');
      setDirectSolar(s.solarForecastSource?.source === 'solcast_direct');
      setStandalone(s.cm10Standalone === true);
      savedPricing.current = JSON.stringify(p);

      const invNew = s.inverter ?? {};
      const uiType = invNew.platform ?? 'growatt_server_min';
      // The Huawei battery device_id lives on the inverter section; every
      // other platform's device_id is the Growatt cloud one. Loading the
      // wrong one leaves the field blank on a Huawei install and a save
      // then cross-writes it into the other platform's section.
      const isHuawei = uiType === 'huawei_solar_luna2000';
      const inv: InverterForm = {
        inverterPlatform: uiType,
        deviceId: (isHuawei ? invNew.deviceId : growatt_s.deviceId) ?? '',
        controlMode: (invNew.controlMode as 'tou' | 'vpp' | undefined) ?? 'tou',
        serviceDomain: (invNew.serviceDomain as string | undefined) ?? '',
        resolvedServiceDomain: (invNew.resolvedServiceDomain as string | undefined) ?? '',
      };
      setInverterForm(inv);
      savedInverter.current = JSON.stringify(inv);

      const sen: PerPlatformSensors = s.sensors && 'platform' in s.sensors
        ? s.sensors as PerPlatformSensors
        : emptyPerPlatformSensors();
      setSensors(sen);
      savedSensors.current = stableStringify(sen);




      if (healthRes.data?.checks) {
        const map: Record<string, HealthStatus> = {};
        for (const component of healthRes.data.checks) {
          for (const check of component.checks ?? []) {
            if (check.key) map[check.key] = check.status;
          }
        }
        setSensorStatus(map);
      }
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Kunde inte hämta inställningarna");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { loadAll(); }, [loadAll]);

  // ── auto-configure (in-place discovery) ──────────────────────────────
  const checkAndUpdateSensorHealth = async (currentSensors: Record<string, string>): Promise<string[]> => {
    try {
      const res = await api.get('/api/system-health').catch(() => ({ data: null }));
      if (res.data?.checks) {
        const map: Record<string, HealthStatus> = {};
        for (const component of res.data.checks) {
          for (const check of component.checks ?? []) {
            if (check.key) map[check.key] = check.status;
          }
        }
        setSensorStatus(map);
        return Object.entries(currentSensors)
          .filter(([k, v]) => v && map[k] === 'ERROR')
          .map(([, v]) => v);
      }
    } catch { /* non-fatal */ }
    return [];
  };

  // ── save handlers ─────────────────────────────────────────────────────

  const saveHome = async () => {
    setSaving(true);
    try {
      await api.patch('/api/settings', {
        home: {
          defaultHourly: homeForm.consumption,
          consumptionStrategy: homeForm.consumptionStrategy,
          maxFuseCurrent: homeForm.maxFuseCurrent,
          voltage: homeForm.voltage,
          safetyMargin: homeForm.safetyMarginFactor,
          phaseCount: homeForm.phaseCount,
          powerMonitoringEnabled: homeForm.powerMonitoringEnabled,
          // Drop blank rows left by "+ Add managed load sensor" — the API
          // rejects an empty string as an invalid entity ID.
          managedLoadSensors: homeForm.managedLoadSensors.filter(Boolean),
          currency: pricingForm.currency,
        },
      });
      savedHome.current = JSON.stringify(homeForm);
      setToast({ type: 'success', message: "Husinställningarna har sparats." });
    } catch (err) {
      setToast({ type: 'error', message: err instanceof Error ? err.message : "Kunde inte spara." });
    } finally {
      setSaving(false);
    }
  };

  const savePricing = async () => {
    setSaving(true);
    try {
      await api.patch('/api/settings', {
        electricityPrice: {
          area: pricingForm.area,
          markupRate: pricingForm.markupRate,
          vatMultiplier: pricingForm.vatMultiplier,
          additionalCosts: pricingForm.additionalCosts,
          taxReduction: pricingForm.taxReduction,
          spotMultiplier: pricingForm.spotMultiplier,
          exportSpotMultiplier: pricingForm.exportSpotMultiplier,
          useActualPrice: false,
        },
        ...(!directNordPool && {
          energyProvider: {
            provider: pricingForm.provider,
            nordpoolOfficial: { configEntryId: pricingForm.nordpoolConfigEntryId },
            nordpoolHacs: { entity: pricingForm.nordpoolEntity },
            octopus: {
              importTodayEntity: pricingForm.octopusImportTodayEntity,
              importTomorrowEntity: pricingForm.octopusImportTomorrowEntity,
              exportTodayEntity: pricingForm.octopusExportTodayEntity,
              exportTomorrowEntity: pricingForm.octopusExportTomorrowEntity,
            },
            entsoe: { entity: pricingForm.entsoeEntity },
          },
          home: { currency: pricingForm.currency },
        }),
      });
      savedPricing.current = JSON.stringify(pricingForm);
      savedHome.current = JSON.stringify(homeForm);
      setToast({ type: 'success', message: "Elprisinställningarna har sparats." });
    } catch (err) {
      setToast({ type: 'error', message: err instanceof Error ? err.message : "Kunde inte spara." });
    } finally {
      setSaving(false);
    }
  };

  const saveBattery = async () => {
    setSaving(true);
    try {
      const previous: BatteryForm = JSON.parse(savedBattery.current || '{}');
      if (batteryForm.peakImportLimitKw !== previous.peakImportLimitKw ||
          batteryForm.peakExportLimitKw !== previous.peakExportLimitKw) {
        await api.patch('/api/cm10/peak-limits', {
          peakImportLimitKw: batteryForm.peakImportLimitKw,
          peakExportLimitKw: batteryForm.peakExportLimitKw,
        });
      }
      const saved = await api.patch('/api/settings', {
        battery: {
          totalCapacity: batteryForm.totalCapacity,
          minSoc: batteryForm.minSoc,
          maxSoc: batteryForm.maxSoc,
          maxChargePowerKw: batteryForm.maxChargeDischargePowerKw,
          maxDischargePowerKw: batteryForm.maxChargeDischargePowerKw,
          cycleCostPerKwh: batteryForm.cycleCostPerKwh,
          awakePowerW: batteryForm.awakePowerW,
          efficiencyCharge: batteryForm.efficiencyCharge / 100,
          efficiencyDischarge: batteryForm.efficiencyDischarge / 100,
          inverterMaxAcPowerKw: batteryForm.inverterMaxAcPowerKw,
          inverterAcPowerMargin: batteryForm.inverterAcPowerMargin,
          exportCurtailmentEnabled: batteryForm.exportCurtailmentEnabled,
          exportCurtailmentPriceFloor: batteryForm.exportCurtailmentPriceFloor,
        },
        ...(inverterForm.inverterPlatform === 'huawei_solar_luna2000'
          ? {}
          : { growatt: { deviceId: inverterForm.deviceId } }),
        inverter: {
          platform: inverterForm.inverterPlatform,
          controlMode: inverterForm.controlMode ?? 'tou',
          serviceDomain: inverterForm.serviceDomain ?? '',
          ...(inverterForm.inverterPlatform === 'huawei_solar_luna2000'
            ? { deviceId: inverterForm.deviceId }
            : {}),
        },
      });
      savedBattery.current = JSON.stringify(batteryForm);
      // The effective domain is computed server-side and changes when the
      // platform or override does — take it from the save response rather
      // than leaving the placeholder showing the value fetched at page load.
      const resolved = (saved as { inverter?: { resolvedServiceDomain?: string } })
        ?.inverter?.resolvedServiceDomain;
      const updatedInverter = resolved === undefined
        ? inverterForm
        : { ...inverterForm, resolvedServiceDomain: resolved };
      setInverterForm(updatedInverter);
      savedInverter.current = JSON.stringify(updatedInverter);
      setToast({ type: 'success', message: "Batteriinställningarna har sparats." });
    } catch (err) {
      setToast({ type: 'error', message: err instanceof Error ? err.message : "Kunde inte spara." });
    } finally {
      setSaving(false);
    }
  };

  const saveSensors = async () => {
    setSaving(true);
    try {
      await api.patch('/api/settings', { sensors });
      savedSensors.current = stableStringify(sensors);
      const failed = await checkAndUpdateSensorHealth(configuredExternalSources(sensors, directSolar));
      if (failed.length > 0) {
        setToast({
          type: 'error',
          message: `Sparat, men ${failed.length} sensorer hittades inte i HA: ${failed.slice(0, 2).join(', ')}${failed.length > 2 ? ` (+${failed.length - 2} till)` : ''}`,
        });
      } else {
        setToast({ type: 'success', message: "Sensorinställningarna har sparats." });
      }
    } catch (err) {
      setToast({ type: 'error', message: err instanceof Error ? err.message : "Kunde inte spara." });
    } finally {
      setSaving(false);
    }
  };

  const saveHandlers: Record<Tab, (() => Promise<void>) | null> = {
    home: saveHome,
    pricing: savePricing,
    battery: saveBattery,
    sensors: standalone ? null : saveSensors,
    system: null,
  };

  // ── tab definitions ───────────────────────────────────────────────────
  const tabs: { id: Tab; label: string; icon: React.ReactNode }[] = [
    { id: 'sensors', label: "Integrationer", icon: <Sun className="h-4 w-4" /> },
    { id: 'pricing', label: "Elpriser", icon: <Zap className="h-4 w-4" /> },
    { id: 'battery', label: "Batteri", icon: <Battery className="h-4 w-4" /> },
    { id: 'home', label: "Hus", icon: <Home className="h-4 w-4" /> },
    { id: 'system', label: "System", icon: <Activity className="h-4 w-4" /> },
  ];

  // ── render ────────────────────────────────────────────────────────────
  return (
    <div className="max-w-3xl mx-auto pb-12 space-y-4">
      {/* Page header */}
      <div>
        <div className="flex items-center space-x-2">
          <Settings className="h-5 w-5 text-gray-500 dark:text-gray-400" />
          <h1 className="text-2xl font-bold text-gray-900 dark:text-white">Inställningar</h1>
        </div>
        <p className="text-sm text-gray-500 dark:text-gray-400 mt-1">Hantera EMS-inställningar</p>
      </div>

      {/* Toast */}
      {toast && (
        <div className={`rounded-lg px-4 py-3 text-sm font-medium ${
          toast.type === 'success'
            ? 'bg-green-50 dark:bg-green-900/20 border border-green-200 dark:border-green-700 text-green-800 dark:text-green-300'
            : 'bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-700 text-red-800 dark:text-red-300'
        }`}>
          {toast.message}
        </div>
      )}

      {/* Load error */}
      {loadError && (
        <div className="rounded-lg bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 px-4 py-3 text-sm text-red-800 dark:text-red-300">
          {loadError}
          <button onClick={loadAll} className="ml-3 underline font-medium">Försök igen</button>
        </div>
      )}

      {loading ? (
        <div className="flex items-center space-x-3 text-gray-500 dark:text-gray-400 py-8">
          <div className="h-5 w-5 border-2 border-blue-500 rounded-full border-t-transparent animate-spin" />
          <span>Hämtar inställningar…</span>
        </div>
      ) : (
        <>
          {/* Tab navigation card */}
          <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 overflow-hidden">
            <div className="flex border-b border-gray-200 dark:border-gray-700 overflow-x-auto">
              {tabs.map(t => (
                <button
                  key={t.id}
                  onClick={() => {
                    setTab(t.id);
                    if (t.id === 'sensors' && !standalone && Object.keys(sensorStatus).length === 0) {
                      checkAndUpdateSensorHealth(configuredExternalSources(sensors, directSolar));
                    }
                  }}
                  className={`flex items-center space-x-2 px-4 py-3 text-sm font-medium whitespace-nowrap border-b-2 transition-colors ${
                    tab === t.id
                      ? 'border-blue-500 text-blue-600 dark:text-blue-400'
                      : 'border-transparent text-gray-600 dark:text-gray-400 hover:text-gray-900 dark:hover:text-gray-100'
                  }`}
                >
                  {t.icon}
                  <span>{t.label}</span>
                  {isDirty[t.id] && (
                    <span className="inline-block h-2 w-2 rounded-full bg-amber-400" title={"Osparade ändringar"} />
                  )}
                </button>
              ))}
            </div>
            <div className="px-4 py-2 bg-gray-50 dark:bg-gray-800/60 flex items-center justify-between gap-3">
              <p className="text-xs text-gray-500 dark:text-gray-400 flex-1 min-w-0 truncate">
                {tab === 'home' && "Förbrukningsprognos och väderplats."}
                {tab === 'pricing' && "Elpriskälla och kostnadsberäkning (påslag, moms och skattereduktion)."}
                {tab === 'battery' && "Inställningar för växelriktare och batteri."}
                {tab === 'sensors' && "Konfigurerade externa datakällor som EMS använder."}
                {tab === 'system' && "Diagnostik och underhåll."}
              </p>
              {tab !== 'home' && tab !== 'system' && <div className="flex items-center gap-2 flex-shrink-0">

                <button
                  onClick={() => saveHandlers[tab]?.()}
                  disabled={saving || !isDirty[tab] || !saveHandlers[tab]}
                  className="px-4 py-1 bg-blue-500 text-white rounded-lg hover:bg-blue-600 font-medium text-xs disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-1.5"
                >
                  {saving && <div className="h-3 w-3 border-2 border-white rounded-full border-t-transparent animate-spin" />}
                  <span>Spara</span>
                </button>
              </div>}
            </div>
          </div>

          {/* ── Home ─────────────────────────────────────────────────────── */}
          {tab === 'home' && (
            <HomeFormSection form={homeForm} onChange={setHomeForm} sensors={getActiveSensorsFlat(sensors)} />
          )}

          {/* ── Electricity Pricing ──────────────────────────────────────── */}
          {tab === 'pricing' && (
            <PricingFormSection form={pricingForm} onChange={setPricingForm} directNordPool={directNordPool}
              exportCurtailment={{ enabled: batteryForm.exportCurtailmentEnabled, priceFloor: batteryForm.exportCurtailmentPriceFloor }}
              onExportCurtailmentChange={({ enabled, priceFloor }) => setBatteryForm(previous => ({
                ...previous, exportCurtailmentEnabled: enabled, exportCurtailmentPriceFloor: priceFloor,
              }))} />
          )}

          {/* ── Battery ──────────────────────────────────────────────────── */}
          {tab === 'battery' && (
            <BatteryFormSection
              form={batteryForm}
              onChange={setBatteryForm}
              currency={pricingForm.currency}
            />
          )}

          {/* ── Sensors ──────────────────────────────────────────────────── */}
          {tab === 'sensors' && (
            <div className="space-y-3">
              <ExternalSourcesSection sensors={sensors} onChange={setSensors} directSolar={directSolar} />
            </div>
          )}

          {/* ── System ───────────────────────────────────────────────────── */}
          {tab === 'system' && (
            <div className="space-y-6">
              {/* Diagnostics */}
              <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 p-4 space-y-4">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-gray-900 dark:text-white">Diagnostik</h3>
                  <button
                    onClick={async () => {
                      try {
                        const filename = await downloadDebugBundle();
                        setToast({ type: 'success', message: `Diagnostikfilen sparades som ${filename}` });
                      } catch {
                        setToast({ type: 'error', message: "Kunde inte ladda ned diagnostiken." });
                      }
                    }}
                    className="px-3 py-1.5 text-xs font-medium text-gray-700 dark:text-gray-300 bg-gray-100 dark:bg-gray-700 rounded-lg hover:bg-gray-200 dark:hover:bg-gray-600 flex items-center gap-1.5"
                  >
                    <Download className="h-3.5 w-3.5" />
                    <span>Exportera diagnostik</span>
                  </button>
                </div>

                <SystemHealthComponent />
                <ConnectionHistory />
                <details className="rounded-lg border border-gray-200 dark:border-gray-600 p-3">
                  <summary className="cursor-pointer text-sm font-medium text-gray-900 dark:text-gray-100">Underhåll</summary>
                  <div className="mt-3"><SavingsHistorySection /></div>
                </details>
              </div>
            </div>
          )}
        </>
      )}

    </div>
  );
};

export default SettingsPage;

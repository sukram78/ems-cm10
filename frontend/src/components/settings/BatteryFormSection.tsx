import React from 'react';
import { numField, SectionCard } from './FormHelpers';

export interface BatteryForm {
  peakImportLimitKw?: number;
  peakExportLimitKw?: number;
  totalCapacity: number;
  minSoc: number;
  maxSoc: number;
  maxChargeDischargePowerKw: number;
  cycleCostPerKwh: number;
  awakePowerW: number;
  efficiencyCharge: number;
  efficiencyDischarge: number;
  inverterMaxAcPowerKw: number;
  inverterAcPowerMargin: number;
  exportCurtailmentEnabled: boolean;
  exportCurtailmentPriceFloor: number;
}

interface Props {
  form: BatteryForm;
  onChange: (f: BatteryForm) => void;
  currency?: string;
  /** Hide the advanced settings section (efficiency, cycle cost). Used by the wizard. */
  hideAdvanced?: boolean;
}

export function BatteryFormSection({
  form, onChange, currency = '', hideAdvanced = false,
}: Props) {

  return (
    <div className="space-y-3">
      <SectionCard
        title={"Kapacitet och SOC-gränser"}
        description={"Batteriets totala kapacitet i kWh. Ange batteriets verkliga kapacitet. Minsta och högsta SOC synkroniseras med växelriktaren och anger optimerarens arbetsområde."}
      >
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          {numField("Total kapacitet", form.totalCapacity,
            v => onChange({ ...form, totalCapacity: v }), { unit: 'kWh', min: 1, step: 0.1 })}
          {numField('Min SOC', form.minSoc,
            v => onChange({ ...form, minSoc: v }), { unit: '%', min: 0, max: 100, step: 1 })}
          {numField('Max SOC', form.maxSoc,
            v => onChange({ ...form, maxSoc: v }), { unit: '%', min: 0, max: 100, step: 1 })}
        </div>
      </SectionCard>

      <SectionCard
        title={"Effekt"}
        description={"Högsta laddnings- och urladdningseffekt som optimeraren får använda. Beräknas utifrån batteriets C-tal, exempelvis 30 kWh × 0,5C = 15 kW."}
      >
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          {numField("Maximal laddnings-/urladdningseffekt", form.maxChargeDischargePowerKw,
            v => onChange({ ...form, maxChargeDischargePowerKw: v }), { unit: 'kW', min: 0, step: 0.1 })}
        </div>
      </SectionCard>

      {!hideAdvanced && form.peakImportLimitKw != null && form.peakExportLimitKw != null && <SectionCard title="Nätets effektgränser">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          {numField("Peak Import Limit", form.peakImportLimitKw,
            v => onChange({ ...form, peakImportLimitKw: v }), { unit: 'kW', min: 0, max: 100, step: 0.1 })}
          {numField("Peak Export Limit", form.peakExportLimitKw,
            v => onChange({ ...form, peakExportLimitKw: v }), { unit: 'kW', min: 0, max: 100, step: 0.1 })}
        </div>
      </SectionCard>}

      {!hideAdvanced && <SectionCard title="Drift och verkningsgrad">
            {numField("Batteriets egenförbrukning när det är vaket", form.awakePowerW,
              v => onChange({ ...form, awakePowerW: v }),
              { unit: 'W', min: 0, step: 10 })}
            <p className="text-xs text-gray-500 dark:text-gray-400">
              Ingår vid laddning, urladdning och vila. Upphör när batteriet är tömt och sover.
            </p>
            {numField("Slitagekostnad", form.cycleCostPerKwh,
              v => onChange({ ...form, cycleCostPerKwh: v }),
              { unit: `${currency}/kWh`, min: 0, step: 0.001 })}
            <p className="text-xs text-gray-500 dark:text-gray-400 -mt-2">
              Kostnad för batterislitage per omsatt kWh. Optimeraren använder den för att avgöra om prisskillnaden motiverar laddning och urladdning. Ett högre värde minskar onödig battericykling.
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {numField("Verkningsgrad vid laddning", form.efficiencyCharge,
                v => onChange({ ...form, efficiencyCharge: v }), { unit: '%', min: 0, max: 100, step: 0.1 })}
              {numField("Verkningsgrad vid urladdning", form.efficiencyDischarge,
                v => onChange({ ...form, efficiencyDischarge: v }), { unit: '%', min: 0, max: 100, step: 0.1 })}
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {numField("Växelriktarens maximala AC-effekt", form.inverterMaxAcPowerKw,
                v => onChange({ ...form, inverterMaxAcPowerKw: v }),
                { unit: 'kW — 0 disables', min: 0, step: 0.1 })}

            </div>
            <p className="text-xs text-gray-500 dark:text-gray-400 -mt-2">
              För DC-anslutna solceller på en hybridväxelriktare med begränsad AC-effekt, exempelvis 5 kW för Growatt MIN 5000TL-XH. Optimeraren räknar solproduktion över gränsen som förlorad om batteriet saknar utrymme för DC-laddning. Laddning kan skjutas upp genom SOLAR_EXPORT för att lämna utrymme inför produktionstoppen. Kräver reglerbar laddeffekt per period (Growatt MIN).

            </p>

      </SectionCard>}
    </div>
  );
}

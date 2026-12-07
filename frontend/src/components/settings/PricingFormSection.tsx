import React from 'react';
import { numField, txtInput, radioGroup, SectionCard, toggle } from './FormHelpers';

export interface PricingForm {
  currency: string;
  provider: string;
  nordpoolConfigEntryId: string;
  nordpoolEntity: string;
  octopusImportTodayEntity: string;
  octopusImportTomorrowEntity: string;
  octopusExportTodayEntity: string;
  octopusExportTomorrowEntity: string;
  entsoeEntity: string;
  area: string;
  markupRate: number;
  vatMultiplier: number;
  additionalCosts: number;
  taxReduction: number;
  spotMultiplier: number;
  exportSpotMultiplier: number;
}

interface Props {
  form: PricingForm;
  onChange: (f: PricingForm) => void;
  directNordPool?: boolean;
  exportCurtailment?: { enabled: boolean; priceFloor: number };
  onExportCurtailmentChange?: (value: { enabled: boolean; priceFloor: number }) => void;
}

export function PricingFormSection({ form, onChange, directNordPool = false, exportCurtailment, onExportCurtailmentChange }: Props) {
  const isOctopus = form.provider === 'octopus';
  const isEntsoe = form.provider === 'entsoe';
  const currency = isOctopus ? 'GBP' : form.currency;

  const sm = form.spotMultiplier ?? 1.0;
  const esm = form.exportSpotMultiplier ?? 1.0;
  const previewSpot = 1.0;
  const previewBuy = Number(
    ((previewSpot * sm + form.markupRate) * form.vatMultiplier + form.additionalCosts).toFixed(4),
  );
  const previewSell = Number((previewSpot * esm + form.taxReduction).toFixed(4));

  return (
    <div className="space-y-3">
      {exportCurtailment && onExportCurtailmentChange && (
        <SectionCard title={"Begränsning av solexport"} description={"Begränsar exporten när beräknat säljpris understiger gränsen. Exportreglering måste redan vara aktiverad i växelriktaren."}>
          {toggle("Begränsa solexport vid negativt pris", exportCurtailment.enabled,
            enabled => onExportCurtailmentChange({ ...exportCurtailment, enabled }))}
          {exportCurtailment.enabled && numField("Prisgräns för exportbegränsning", exportCurtailment.priceFloor,
            priceFloor => onExportCurtailmentChange({ ...exportCurtailment, priceFloor }),
            { unit: `${currency}/kWh`, step: 0.01 })}
        </SectionCard>
      )}
      {directNordPool && (
        <SectionCard title="Elpriskälla" description="Nord Pool direkt">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {txtInput('Elområde', form.area, () => {}, '', { readOnly: true })}
            {txtInput('Valuta', form.currency, () => {}, '', { readOnly: true })}
          </div>
        </SectionCard>
      )}
      {!directNordPool && <SectionCard
        title={"Elpriskälla"}
        description={"Ange varifrån elpriser ska hämtas. Välj källa och relevanta Home Assistant-entiteter."}
      >
        {radioGroup(
          "Leverantör",
          [
            { value: 'nordpool_official', label: "Nord Pool (officiell HA-integration)" },
            { value: 'nordpool_hacs', label: "Nord Pool (HACS-sensor)" },
            { value: 'octopus', label: 'Octopus Energy' },
            { value: 'entsoe', label: 'ENTSO-e / Belpex (Transparency Platform)' },
          ],
          form.provider,
          v => onChange({ ...form, provider: v }),
        )}

        {form.provider === 'nordpool_official' && (
          <div className="space-y-3">
            {txtInput("Integrations-ID", form.nordpoolConfigEntryId,
              v => onChange({ ...form, nordpoolConfigEntryId: v }), "Identifieras automatiskt…")}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {txtInput("Elområde", form.area, () => {}, "Identifieras automatiskt…", { readOnly: true })}
              {txtInput("Valuta", form.currency,
                v => onChange({ ...form, currency: v }), "Identifieras automatiskt…",
                { readOnly: !!(form.area && form.area.length <= 5 && form.currency) })}
            </div>
          </div>
        )}

        {form.provider === 'nordpool_hacs' && (
          <div className="space-y-3">
            {txtInput("Sensor", form.nordpoolEntity,
              v => onChange({ ...form, nordpoolEntity: v }), 'sensor.nordpool_…')}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {txtInput("Elområde", form.area, () => {}, "Identifieras automatiskt…", { readOnly: true })}
              {txtInput("Valuta", form.currency,
                v => onChange({ ...form, currency: v }), "Identifieras automatiskt…",
                { readOnly: !!(form.area && form.area.length <= 5 && form.currency) })}
            </div>
          </div>
        )}

        {isOctopus && (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {txtInput("Import idag", form.octopusImportTodayEntity,
              v => onChange({ ...form, octopusImportTodayEntity: v }))}
            {txtInput("Import imorgon", form.octopusImportTomorrowEntity,
              v => onChange({ ...form, octopusImportTomorrowEntity: v }))}
            {txtInput("Export idag", form.octopusExportTodayEntity,
              v => onChange({ ...form, octopusExportTodayEntity: v }))}
            {txtInput("Export imorgon", form.octopusExportTomorrowEntity,
              v => onChange({ ...form, octopusExportTomorrowEntity: v }))}
          </div>
        )}

        {form.provider === 'entsoe' && (
          <div className="space-y-3">
            {txtInput("Sensor", form.entsoeEntity,
              v => onChange({ ...form, entsoeEntity: v }), 'sensor.…_average_electricity_price')}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {txtInput("Valuta", form.currency, () => {}, "Identifieras automatiskt…", { readOnly: true })}
            </div>
          </div>
        )}
      </SectionCard>}

      <SectionCard
        title={"Prisberäkning"}
        description={isOctopus
          ? "Octopus-priser är slutpriser inklusive moms i GBP/kWh. Endast skattereduktion tillämpas."
          : isEntsoe
            ? "Beräkna verklig elkostnad från ENTSO-e/Belpex spotpriser. Stöder både fasta påslag och prisfaktorer."
            : "Beräkna verklig elkostnad från spotpris, avgifter och skatter."}
      >
        {!isOctopus && (
          <>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {isEntsoe && numField("Spotprisfaktor för import", form.spotMultiplier,
                v => onChange({ ...form, spotMultiplier: v }),
                { unit: 'factor (1.0 = no adjustment)', min: 0.5, max: 2.0, step: 0.0001 })}
              {numField("Prispåslag", form.markupRate,
                v => onChange({ ...form, markupRate: v }),
                { unit: `${currency}/kWh (ex-VAT)`, min: 0, step: 0.001 })}
              {numField("Momsfaktor", form.vatMultiplier,
                v => onChange({ ...form, vatMultiplier: v }),
                { unit: 'factor', min: 1, step: 0.01 })}
              {numField("Övriga kostnader", form.additionalCosts,
                v => onChange({ ...form, additionalCosts: v }),
                { unit: `${currency}/kWh`, min: 0, step: 0.001 })}
              {isEntsoe && numField("Spotprisfaktor för export", form.exportSpotMultiplier,
                v => onChange({ ...form, exportSpotMultiplier: v }),
                { unit: 'factor (1.0 = no adjustment)', min: 0.5, max: 2.0, step: 0.0001 })}
              {numField("Exportersättning", form.taxReduction,
                v => onChange({ ...form, taxReduction: v }),
                { unit: `${currency}/kWh`, step: 0.001 })}
            </div>
            {isEntsoe ? (
              <div className="rounded-lg bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800/40 px-4 py-3 space-y-3 text-xs text-gray-600 dark:text-gray-400">
                <div className="space-y-2">
                  <div><span className="font-medium text-blue-900 dark:text-blue-200">Spotprisfaktor för import:</span> Avtalets faktor för spotpriset, exempelvis Luminus Dynamic 1,0175.</div>
                  <div><span className="font-medium text-blue-900 dark:text-blue-200">Prispåslag:</span> Fasta kostnader före moms, exempelvis leverantörspåslag, skatt och nätavgifter.</div>
                  <div><span className="font-medium text-blue-900 dark:text-blue-200">Momsfaktor:</span> Momsfaktor vid import. 1,06 = 6 % (Belgien), 1,21 = 21 % (Nederländerna).</div>
                  <div><span className="font-medium text-blue-900 dark:text-blue-200">Övriga kostnader:</span> Fasta kostnader efter moms. Ange 0 om alla kostnader redan ingår ovan.</div>
                  <div><span className="font-medium text-blue-900 dark:text-blue-200">Spotprisfaktor för export:</span> Avtalets spotprisfaktor vid export, exempelvis Luminus 1,018.</div>
                  <div><span className="font-medium text-blue-900 dark:text-blue-200">Exportersättning:</span> Fast ersättning eller avdrag per exporterad kWh. Ange avdrag som negativa värden.</div>
                </div>
                <div className="space-y-2 pt-2 border-t border-blue-200 dark:border-blue-700">
                  <p className="font-medium text-blue-900 dark:text-blue-200">Så räknas spotpriset om:</p>
                  <p className="pl-2 border-l-2 border-blue-300 dark:border-blue-600"><strong>Köppris:</strong> (spotpris × importfaktor + påslag) × momsfaktor + övriga kostnader</p>
                  <p className="pl-2 border-l-2 border-blue-300 dark:border-blue-600"><strong>Säljpris:</strong> spotpris × exportfaktor + exportersättning</p>
                </div>
              </div>
            ) : (
              <div className="rounded-lg bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800/40 px-4 py-3 space-y-3 text-xs text-gray-600 dark:text-gray-400">
                <div className="space-y-2">
                  <div><span className="font-medium text-blue-900 dark:text-blue-200">Prispåslag:</span> Elhandlarens påslag, exempelvis Tibber 0,08 (8 öre/kWh) eller Ellevio cirka 0,15. Läggs på före moms.</div>
                  <div><span className="font-medium text-blue-900 dark:text-blue-200">Momsfaktor:</span> Momsfaktor. 1,25 = 25 % (Sverige/Norge), 1,20 = 20 % (Storbritannien/EU).</div>
                  <div><span className="font-medium text-blue-900 dark:text-blue-200">Övriga kostnader:</span> Överföringsavgift och energiskatt, summerade före moms och sedan inklusive moms. Exempel E.ON: (0,2584 + 0,3600) × 1,25 = 0,773 SEK/kWh.</div>
                  <div><span className="font-medium text-blue-900 dark:text-blue-200">Exportersättning:</span> Elnätsbolagets nätnyttoersättning per såld kWh. Se fakturans avsnitt Producent/Självfaktura. Exempel E.ON: 0,1988 (19,88 öre/kWh).</div>
                </div>

                <div className="space-y-2 pt-2 border-t border-blue-200 dark:border-blue-700">
                  <p className="font-medium text-blue-900 dark:text-blue-200">Så räknas spotpriset om:</p>
                  <p className="pl-2 border-l-2 border-blue-300 dark:border-blue-600"><strong>Köppris:</strong> (spotpris + påslag) × momsfaktor + nätavgifter</p>
                  <p className="pl-2 border-l-2 border-blue-300 dark:border-blue-600"><strong>Säljpris:</strong> spotpris + exportersättning</p>
                  <p className="text-gray-500 dark:text-gray-500 italic">Påslaget anges före moms. Nätavgifterna anges inklusive moms.</p>
                </div>
              </div>
            )}
            <div className="rounded-lg bg-gray-50 dark:bg-gray-700/50 px-4 py-3 text-sm space-y-1.5">
              <p className="text-xs text-gray-500 dark:text-gray-400">
                Förhandsvisning vid spotpris 1,00
              </p>
              <div className="flex justify-between font-medium">
                <span className="text-gray-700 dark:text-gray-200">Köppris</span>
                <span className="text-blue-600 dark:text-blue-400">
                  {previewBuy.toFixed(2)} {currency}/kWh
                </span>
              </div>
              <div className="flex justify-between font-medium">
                <span className="text-gray-700 dark:text-gray-200">Säljpris</span>
                <span className="text-green-600 dark:text-green-400">
                  {previewSell.toFixed(2)} {currency}/kWh
                </span>
              </div>
            </div>
          </>
        )}
        {isOctopus && (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {numField("Skattereduktion", form.taxReduction,
              v => onChange({ ...form, taxReduction: v }),
              { unit: 'GBP/kWh credit on sold energy', min: 0, step: 0.001 })}
          </div>
        )}
      </SectionCard>
    </div>
  );
}

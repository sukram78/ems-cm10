import { useState } from 'react';
import { INTEGRATIONS, type PerPlatformSensors } from '../../lib/sensorDefinitions';

// Direct inverter readings and commands retain their internal mappings, but
// they are not editable external integrations in the CM10 application.
const EXTERNAL_IDS = new Set(['solar_forecast', 'consumption_overlay', 'discharge_inhibit']);

export function configuredExternalSources(sensors: PerPlatformSensors, directSolar = false): Record<string, string> {
  return Object.fromEntries(INTEGRATIONS.filter(group => EXTERNAL_IDS.has(group.id) && !(directSolar && group.id === 'solar_forecast'))
    .flatMap(group => group.sensorGroups.flatMap(section => section.sensors))
    .filter(sensor => sensors.shared?.[sensor.key]?.trim())
    .map(sensor => [sensor.key, sensors.shared[sensor.key]]));
}

interface Props {
  sensors: PerPlatformSensors;
  onChange: (sensors: PerPlatformSensors) => void;
  directSolar: boolean;
}

export function ExternalSourcesSection({ sensors, onChange, directSolar }: Props) {
  const [visibleKeys] = useState(() => new Set(Object.keys(configuredExternalSources(sensors, directSolar))));
  const groups = INTEGRATIONS.filter(group => EXTERNAL_IDS.has(group.id) && !(directSolar && group.id === 'solar_forecast'))
    .map(group => ({ ...group, fields: group.sensorGroups.flatMap(section => section.sensors).filter(sensor => visibleKeys.has(sensor.key)) }))
    .filter(group => group.fields.length > 0);

  return <div className="rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 divide-y divide-gray-100 dark:divide-gray-700">
    <div className="px-5 py-4">
      <h3 className="text-sm font-semibold text-gray-900 dark:text-white">Externa datakällor</h3>
    </div>
    {directSolar && <section className="px-5 py-4">
      <h4 className="text-sm font-medium text-gray-900 dark:text-white">Solprognos</h4>
      <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">Solcast direkt · Automatisk dämpning</p>
    </section>}
    {!directSolar && groups.length === 0 && <p className="px-5 py-4 text-sm text-gray-500">Inga externa datakällor är konfigurerade.</p>}
    {groups.map(group => <section key={group.id} className="px-5 py-4 space-y-3">
      <h4 className="text-sm font-medium text-gray-900 dark:text-white">{group.name}</h4>
      <p className="text-xs text-gray-500 dark:text-gray-400">
        {group.id === 'solar_forecast' ? "Solcast-prognoser från Home Assistant, inklusive prognoskorrigeringar. Används för solplanering och batterispararläget."
          : group.description}
      </p>
      {group.fields.map(sensor => <label key={sensor.key} className="block space-y-1">
        <span className="text-xs font-medium text-gray-600 dark:text-gray-300">{sensor.label}</span>
        <input type="text" value={sensors.shared[sensor.key] ?? ''}
          onChange={event => onChange({ ...sensors, shared: { ...sensors.shared, [sensor.key]: event.target.value } })}
          className="w-full rounded-lg border border-gray-200 dark:border-gray-600 bg-white dark:bg-gray-700 px-3 py-2 text-xs font-mono text-gray-900 dark:text-gray-100" />
      </label>)}
    </section>)}
  </div>;
}

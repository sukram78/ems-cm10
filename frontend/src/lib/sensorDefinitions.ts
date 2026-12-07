// Shared sensor integration definitions — used by SetupWizardPage and SettingsPage.

export interface SensorDef {
  key: string;
  label: string;
  required: boolean;
}

export interface SensorGroup {
  name: string;
  sensors: SensorDef[];
}

export interface IntegrationDef {
  id: string;
  name: string;
  required: boolean;
  description: string;
  sensorGroups: SensorGroup[];
}

// Platform IDs — one consistent string used everywhere.
// Maps platform → integration section ID (used to show the right sensor form).
export const INVERTER_INTEGRATION_IDS: Record<string, string> = {
  growatt_server_min: 'growatt_server_min',
  growatt_server_sph: 'growatt_server_sph',
  solax_modbus_growatt_min: 'solax_modbus_growatt_min',
  solax_modbus_growatt_sph: 'solax_modbus_growatt_sph',
  solax_modbus_native: 'solax_modbus_native',
  solis_modbus: 'solis_modbus',
  huawei_solar_luna2000: 'huawei_solar_luna2000',
};

// Platform IDs are now used consistently at all layers — no conversion needed.

// All valid platform IDs.
export const VALID_PLATFORMS = [
  'growatt_server_min',
  'growatt_server_sph',
  'solax_modbus_growatt_min',
  'solax_modbus_growatt_sph',
  'solax_modbus_native',
  'solis_modbus',
  'huawei_solar_luna2000',
] as const;

export type PlatformId = typeof VALID_PLATFORMS[number];

/**
 * Per-platform sensor storage structure (mirrors backend settings_store).
 * Each platform has its own independent sensor dict. Switching platform
 * just changes the `platform` field — no clearing or swapping.
 */
export interface PerPlatformSensors {
  [key: string]: string | Record<string, string>;
  platform: string;
  growatt_server_min: Record<string, string>;
  growatt_server_sph: Record<string, string>;
  solax_modbus_growatt_min: Record<string, string>;
  solax_modbus_growatt_sph: Record<string, string>;
  solax_modbus_native: Record<string, string>;
  solis_modbus: Record<string, string>;
  huawei_solar_luna2000: Record<string, string>;
  shared: Record<string, string>;
}

/** IDs of non-inverter (shared) integrations. */
export const SHARED_INTEGRATION_IDS = new Set([
  'nordpool', 'solar_forecast', 'consumption_overlay',
  'phase_current', 'discharge_inhibit', 'weather',
]);

/** Create an empty per-platform sensors structure. */
export function emptyPerPlatformSensors(platform = ''): PerPlatformSensors {
  return {
    platform,
    growatt_server_min: {},
    growatt_server_sph: {},
    solax_modbus_growatt_min: {},
    solax_modbus_growatt_sph: {},
    solax_modbus_native: {},
    solis_modbus: {},
    huawei_solar_luna2000: {},
    shared: {},
  };
}

/**
 * Merge the active platform's sensors with shared sensors into a flat dict.
 * Used when sending data to the backend (setup_complete) and for
 * checking if required sensors are filled.
 */
export function getActiveSensorsFlat(sensors: PerPlatformSensors): Record<string, string> {
  const platform = sensors.platform as PlatformId;
  return {
    ...(sensors.shared ?? {}),
    ...(sensors[platform] ?? {}),
  };
}

// Shared sensor groups used by multiple Growatt platforms.
const GROWATT_POWER_MONITORING: SensorGroup = {
  name: "Effektövervakning",
  sensors: [
    { key: 'pv_power', label: "Solcellseffekt", required: false },
    { key: 'local_load_power', label: "Husets förbrukningseffekt", required: false },
    { key: 'import_power', label: "Importerad effekt", required: false },
    { key: 'export_power', label: "Exporterad effekt", required: false },
  ],
};

const GROWATT_CLOUD_LIFETIME: SensorGroup = {
  name: "Totala energimätarställningar",
  sensors: [
    { key: 'lifetime_battery_charged', label: "Total batteriladdning", required: true },
    { key: 'lifetime_battery_discharged', label: "Total batteriurladdning", required: true },
    { key: 'lifetime_solar_energy', label: "Total solenergi", required: true },
    { key: 'lifetime_export_to_grid', label: "Total export till elnät", required: true },
    { key: 'lifetime_import_from_grid', label: "Total import från elnät", required: true },
    { key: 'lifetime_load_consumption', label: "Total förbrukning", required: false },
  ],
};

// MIN cloud: uses entity-based SOC limits, power rates, and grid_charge
const GROWATT_CLOUD_MIN_SENSOR_GROUPS: SensorGroup[] = [
  {
    name: "Batteristyrning",
    sensors: [
      { key: 'battery_soc', label: 'State of Charge (SOC)', required: true },
      { key: 'battery_charge_power', label: "Laddeffekt", required: true },
      { key: 'battery_discharge_power', label: "Urladdningseffekt", required: true },
      { key: 'battery_charge_stop_soc', label: 'Charge Stop SOC', required: true },
      { key: 'battery_discharge_stop_soc', label: 'Discharge Stop SOC', required: true },
      { key: 'battery_charging_power_rate', label: 'Charging Power Rate', required: true },
      { key: 'battery_discharging_power_rate', label: 'Discharging Power Rate', required: true },
      { key: 'grid_charge', label: 'Grid Charge Enable', required: true },
    ],
  },
  GROWATT_POWER_MONITORING,
  GROWATT_CLOUD_LIFETIME,
];

// SPH cloud: the growatt_server integration exposes NO number or switch
// entities for SPH — all control is via service calls (write_ac_charge_times,
// write_ac_discharge_times).  Only sensors (SOC, power, lifetime) exist.
// SPH also lacks local_load_power (no pac_to_local_load register),
// lifetime_system_production, and lifetime_self_consumption.
const GROWATT_CLOUD_SPH_POWER_MONITORING: SensorGroup = {
  name: "Effektövervakning",
  sensors: [
    { key: 'pv_power', label: "Solcellseffekt", required: false },
    { key: 'import_power', label: "Importerad effekt", required: false },
    { key: 'export_power', label: "Exporterad effekt", required: false },
  ],
};

const GROWATT_CLOUD_SPH_LIFETIME: SensorGroup = {
  name: "Totala energimätarställningar",
  sensors: [
    { key: 'lifetime_battery_charged', label: "Total batteriladdning", required: true },
    { key: 'lifetime_battery_discharged', label: "Total batteriurladdning", required: true },
    { key: 'lifetime_solar_energy', label: "Total solenergi", required: true },
    { key: 'lifetime_export_to_grid', label: "Total export till elnät", required: true },
    { key: 'lifetime_import_from_grid', label: "Total import från elnät", required: true },
    { key: 'lifetime_load_consumption', label: "Total förbrukning", required: false },
  ],
};

const GROWATT_CLOUD_SPH_SENSOR_GROUPS: SensorGroup[] = [
  {
    name: "Batteriövervakning",
    sensors: [
      { key: 'battery_soc', label: 'State of Charge (SOC)', required: true },
      { key: 'battery_charge_power', label: "Laddeffekt", required: true },
      { key: 'battery_discharge_power', label: "Urladdningseffekt", required: true },
    ],
  },
  GROWATT_CLOUD_SPH_POWER_MONITORING,
  GROWATT_CLOUD_SPH_LIFETIME,
];

export const INTEGRATIONS: IntegrationDef[] = [
  {
    id: 'growatt_server_min',
    name: 'Growatt Cloud (MIN)',
    required: true,
    description: 'Growatt MIN inverter controlled via the Growatt Server cloud integration',
    sensorGroups: GROWATT_CLOUD_MIN_SENSOR_GROUPS,
  },
  {
    id: 'growatt_server_sph',
    name: 'Growatt Cloud (SPH)',
    required: true,
    description: 'Growatt SPH inverter controlled via the Growatt Server cloud integration',
    sensorGroups: GROWATT_CLOUD_SPH_SENSOR_GROUPS,
  },
  {
    id: 'solax_modbus_native',
    name: 'SolaX Modbus (Native)',
    required: true,
    description: 'Native SolaX inverter controlled via VPP active-power commands (not for Growatt inverters)',
    sensorGroups: [
      {
        name: "Batteriövervakning",
        sensors: [
          { key: 'battery_soc', label: 'Battery Capacity (SOC)', required: true },
          // solax_modbus publishes one signed battery power entity
          // (battery_power_charge, negative while discharging) and no
          // discharge counterpart, so there is no second field to show —
          // the backend derives discharge power from this one by sign
          // (#542). Same shape as Solis grid power and Huawei battery power.
          { key: 'battery_charge_power', label: 'Battery Power (net, signed)', required: true },
        ],
      },
      {
        name: "Effektövervakning",
        sensors: [
          { key: 'pv_power', label: 'PV Power', required: false },
          { key: 'local_load_power', label: 'House Load', required: false },
          { key: 'import_power', label: 'Measured Power (Grid)', required: false },
          { key: 'export_power', label: "Exporterad effekt", required: false },
        ],
      },
      {
        name: 'Lifetime Energy',
        sensors: [
          { key: 'lifetime_battery_charged', label: 'Battery Input Energy Total', required: true },
          { key: 'lifetime_battery_discharged', label: 'Battery Output Energy Total', required: true },
          { key: 'lifetime_solar_energy', label: "Total solenergi", required: true },
          { key: 'lifetime_import_from_grid', label: 'Grid Import Total', required: true },
          { key: 'lifetime_export_to_grid', label: 'Grid Export Total', required: true },
        ],
      },
      {
        name: 'VPP Control',
        sensors: [
          { key: 'solax_power_control_mode', label: 'Power Control Mode', required: true },
          { key: 'solax_active_power', label: 'Active Power Target', required: true },
          { key: 'solax_autorepeat_duration', label: 'Autorepeat Duration', required: true },
          { key: 'solax_power_control_trigger', label: 'Power Control Trigger', required: true },
          { key: 'solax_battery_min_soc', label: 'Battery Minimum SOC', required: true },
          { key: 'solax_charger_use_mode', label: 'Charger Use Mode', required: false },
        ],
      },
    ],
  },
  {
    id: 'solax_modbus_growatt_min',
    name: 'SolaX Modbus (Growatt MIN)',
    required: true,
    description: 'Growatt MIN inverter controlled via the homeassistant-solax-modbus Growatt plugin (local Modbus, TOU entity writes)',
    sensorGroups: [
      {
        name: "Batteriövervakning",
        sensors: [
          { key: 'battery_soc', label: 'Battery Capacity (SOC)', required: true },
          { key: 'battery_charge_power', label: 'Battery Charge Power', required: true },
          { key: 'battery_discharge_power', label: 'Battery Discharge Power', required: true },
        ],
      },
      {
        name: 'EMS Control',
        sensors: [
          { key: 'battery_charging_power_rate', label: 'EMS Charging Rate', required: true },
          { key: 'battery_discharging_power_rate', label: 'EMS Discharging Rate', required: true },
          { key: 'battery_charge_stop_soc', label: 'EMS Charging Stop SOC', required: true },
          { key: 'battery_discharge_stop_soc', label: 'EMS Discharging Stop SOC', required: true },
          { key: 'grid_charge', label: 'Grid Charge Switch', required: true },
        ],
      },
      {
        name: "Effektövervakning",
        sensors: [
          { key: 'pv_power', label: 'PV Power', required: false },
          { key: 'local_load_power', label: 'House Load', required: false },
          { key: 'import_power', label: 'Measured Power (Grid)', required: false },
          { key: 'export_power', label: "Exporterad effekt", required: false },
        ],
      },
      {
        name: 'Lifetime Energy',
        sensors: [
          { key: 'lifetime_battery_charged', label: 'Battery Input Energy Total', required: true },
          { key: 'lifetime_battery_discharged', label: 'Battery Output Energy Total', required: true },
          { key: 'lifetime_solar_energy', label: "Total solenergi", required: true },
          { key: 'lifetime_import_from_grid', label: 'Grid Import Total', required: true },
          { key: 'lifetime_export_to_grid', label: 'Grid Export Total', required: true },
          { key: 'lifetime_load_consumption', label: 'Total Load Energy', required: false },
        ],
      },
      {
        name: 'TOU Schedule',
        sensors: [
          { key: 'tou_time_1_enabled', label: 'Time Slot 1 Enabled', required: true },
          { key: 'tou_time_1_begin', label: 'Time Slot 1 Begin', required: true },
          { key: 'tou_time_1_end', label: 'Time Slot 1 End', required: true },
          { key: 'tou_time_1_mode', label: 'Time Slot 1 Mode', required: true },
          { key: 'tou_time_1_update', label: 'Time Slot 1 Update', required: true },
        ],
      },
      {
        name: 'VPP Control (experimental — alternative to TOU Schedule)',
        sensors: [
          { key: 'growatt_vpp_status', label: 'VPP Status', required: false },
          { key: 'growatt_vpp_remote_control', label: 'VPP Remote Control', required: false },
          { key: 'growatt_vpp_allow_ac_charging', label: 'VPP Allow AC Charging', required: false },
          { key: 'growatt_vpp_time', label: 'VPP Time (Fallback Timer)', required: false },
          { key: 'growatt_vpp_power', label: 'VPP Power', required: false },
        ],
      },
      {
        name: 'Grid Charging Limit (optional — read only)',
        sensors: [
          { key: 'growatt_peak_import_limit', label: 'Peak Import Limit', required: false },
        ],
      },
      {
        name: 'Export Limit Curtailment (optional — requires a grid CT/smart meter)',
        sensors: [
          { key: 'growatt_export_limit_value', label: 'Peak Export Limit', required: false },
        ],
      },
    ],
  },
  {
    id: 'solax_modbus_growatt_sph',
    name: 'SolaX Modbus (Growatt SPH)',
    required: true,
    description: 'Growatt MIX/SPA/SPH inverter (GEN3) controlled via the homeassistant-solax-modbus Growatt plugin (local Modbus)',
    sensorGroups: [
      {
        name: "Batteriövervakning",
        sensors: [
          { key: 'battery_soc', label: 'Battery Capacity (SOC)', required: true },
          { key: 'battery_charge_power', label: 'Battery Charge Power', required: true },
          { key: 'battery_discharge_power', label: 'Battery Discharge Power', required: true },
        ],
      },
      {
        name: 'EMS Control',
        sensors: [
          { key: 'battery_charging_power_rate', label: 'Battery First Charge Rate', required: true },
          { key: 'battery_discharging_power_rate', label: 'Grid First Discharge Rate', required: true },
          { key: 'battery_charge_stop_soc', label: 'Battery First Maximum SOC', required: true },
          { key: 'battery_discharge_stop_soc', label: 'Load First Battery Minimum SOC', required: true },
          { key: 'grid_charge', label: 'Charger Switch', required: true },
        ],
      },
      {
        name: "Effektövervakning",
        sensors: [
          { key: 'pv_power', label: 'PV Power', required: false },
          { key: 'local_load_power', label: 'House Load', required: false },
          { key: 'import_power', label: 'Measured Power (Grid)', required: false },
          { key: 'export_power', label: "Exporterad effekt", required: false },
        ],
      },
      {
        name: 'Lifetime Energy',
        sensors: [
          { key: 'lifetime_battery_charged', label: 'Battery Input Energy Total', required: true },
          { key: 'lifetime_battery_discharged', label: 'Battery Output Energy Total', required: true },
          { key: 'lifetime_solar_energy', label: "Total solenergi", required: true },
          { key: 'lifetime_import_from_grid', label: 'Grid Import Total', required: true },
          { key: 'lifetime_export_to_grid', label: 'Grid Export Total', required: true },
          { key: 'lifetime_load_consumption', label: 'Total Load', required: false },
        ],
      },
      {
        name: 'VPP Control (experimental)',
        sensors: [
          { key: 'growatt_vpp_status', label: 'VPP Status', required: true },
          { key: 'growatt_vpp_remote_control', label: 'VPP Remote Control', required: true },
          { key: 'growatt_vpp_allow_ac_charging', label: 'VPP Allow AC Charging', required: true },
          { key: 'growatt_vpp_time', label: 'VPP Time (Fallback Timer)', required: true },
          { key: 'growatt_vpp_power', label: 'VPP Power', required: true },
        ],
      },
      {
        name: 'Export Limit Curtailment (optional — requires a grid CT/smart meter)',
        sensors: [
          { key: 'growatt_export_limit_value', label: 'Peak Export Limit', required: false },
        ],
      },
    ],
  },
  {
    id: 'solis_modbus',
    name: 'Solis Modbus',
    required: true,
    description: 'Solis hybrid inverter controlled via the Pho3niX90/solis_modbus integration (local Modbus, Grid Time of Use v2 schedule — 6 charge + 6 discharge periods).',
    sensorGroups: [
      {
        name: "Batteriövervakning",
        sensors: [
          { key: 'battery_soc', label: "Batterinivå", required: true },
          { key: 'battery_charge_power', label: 'Battery Charge Power', required: true },
          { key: 'battery_discharge_power', label: 'Battery Discharge Power', required: true },
        ],
      },
      {
        name: "Effektövervakning",
        sensors: [
          { key: 'pv_power', label: 'PV Power (string 1)', required: false },
          { key: 'local_load_power', label: 'Household Load Power', required: false },
          { key: 'import_power', label: 'Grid Power (net, signed)', required: false },
        ],
      },
      {
        name: 'Lifetime Energy',
        sensors: [
          { key: 'lifetime_battery_charged', label: 'Total Battery Charge Energy', required: true },
          { key: 'lifetime_battery_discharged', label: 'Total Battery Discharge Energy', required: true },
          { key: 'lifetime_solar_energy', label: 'PV Total Energy Generation', required: true },
          { key: 'lifetime_import_from_grid', label: 'Total Energy Imported From Grid', required: true },
          { key: 'lifetime_export_to_grid', label: 'Total Energy Fed Into Grid', required: true },
          { key: 'lifetime_load_consumption', label: 'Total Energy Consumption', required: false },
        ],
      },
      {
        name: 'Grid Time of Use — Charge Slots',
        sensors: [
          { key: 'solis_charge_start_1', label: 'Charge Slot 1 Start', required: true },
          { key: 'solis_charge_end_1', label: 'Charge Slot 1 End', required: true },
          { key: 'solis_charge_enable_1', label: 'Charge Slot 1 Enable', required: true },
          { key: 'solis_charge_start_2', label: 'Charge Slot 2 Start', required: false },
          { key: 'solis_charge_end_2', label: 'Charge Slot 2 End', required: false },
          { key: 'solis_charge_enable_2', label: 'Charge Slot 2 Enable', required: false },
          { key: 'solis_charge_start_3', label: 'Charge Slot 3 Start', required: false },
          { key: 'solis_charge_end_3', label: 'Charge Slot 3 End', required: false },
          { key: 'solis_charge_enable_3', label: 'Charge Slot 3 Enable', required: false },
          { key: 'solis_charge_start_4', label: 'Charge Slot 4 Start', required: false },
          { key: 'solis_charge_end_4', label: 'Charge Slot 4 End', required: false },
          { key: 'solis_charge_enable_4', label: 'Charge Slot 4 Enable', required: false },
          { key: 'solis_charge_start_5', label: 'Charge Slot 5 Start', required: false },
          { key: 'solis_charge_end_5', label: 'Charge Slot 5 End', required: false },
          { key: 'solis_charge_enable_5', label: 'Charge Slot 5 Enable', required: false },
          { key: 'solis_charge_start_6', label: 'Charge Slot 6 Start', required: false },
          { key: 'solis_charge_end_6', label: 'Charge Slot 6 End', required: false },
          { key: 'solis_charge_enable_6', label: 'Charge Slot 6 Enable', required: false },
        ],
      },
      {
        name: 'Grid Time of Use — Discharge Slots',
        sensors: [
          { key: 'solis_discharge_start_1', label: 'Discharge Slot 1 Start', required: true },
          { key: 'solis_discharge_end_1', label: 'Discharge Slot 1 End', required: true },
          { key: 'solis_discharge_enable_1', label: 'Discharge Slot 1 Enable', required: true },
          { key: 'solis_discharge_start_2', label: 'Discharge Slot 2 Start', required: false },
          { key: 'solis_discharge_end_2', label: 'Discharge Slot 2 End', required: false },
          { key: 'solis_discharge_enable_2', label: 'Discharge Slot 2 Enable', required: false },
          { key: 'solis_discharge_start_3', label: 'Discharge Slot 3 Start', required: false },
          { key: 'solis_discharge_end_3', label: 'Discharge Slot 3 End', required: false },
          { key: 'solis_discharge_enable_3', label: 'Discharge Slot 3 Enable', required: false },
          { key: 'solis_discharge_start_4', label: 'Discharge Slot 4 Start', required: false },
          { key: 'solis_discharge_end_4', label: 'Discharge Slot 4 End', required: false },
          { key: 'solis_discharge_enable_4', label: 'Discharge Slot 4 Enable', required: false },
          { key: 'solis_discharge_start_5', label: 'Discharge Slot 5 Start', required: false },
          { key: 'solis_discharge_end_5', label: 'Discharge Slot 5 End', required: false },
          { key: 'solis_discharge_enable_5', label: 'Discharge Slot 5 Enable', required: false },
          { key: 'solis_discharge_start_6', label: 'Discharge Slot 6 Start', required: false },
          { key: 'solis_discharge_end_6', label: 'Discharge Slot 6 End', required: false },
          { key: 'solis_discharge_enable_6', label: 'Discharge Slot 6 Enable', required: false },
        ],
      },
    ],
  },
  {
    id: 'huawei_solar_luna2000',
    name: 'Huawei LUNA2000',
    required: true,
    description: 'Huawei LUNA2000 battery controlled via the huawei_solar integration (local Modbus)',
    sensorGroups: [
      {
        name: "Batteriövervakning",
        sensors: [
          { key: 'battery_soc', label: 'State of Capacity', required: true },
          { key: 'battery_charge_power', label: 'Charge/Discharge Power', required: true },
        ],
      },
      {
        name: "Batteristyrning",
        sensors: [
          // EMMA-fronted SUN2000 installs expose no LUNA2000 working-mode
          // select (the energy manager owns the mode), so requiring it would
          // block wizard completion for exactly the installs this serves.
          { key: 'huawei_working_mode', label: 'Working Mode (select)', required: false },
          { key: 'huawei_tou_periods', label: 'TOU Charging/Discharging Periods (readback)', required: false },
          { key: 'battery_charging_power_rate', label: 'Maximum Charging Power', required: false },
          { key: 'battery_discharging_power_rate', label: 'Maximum Discharging Power', required: false },
          { key: 'battery_charge_stop_soc', label: 'Charging Cutoff Capacity', required: true },
          { key: 'battery_discharge_stop_soc', label: 'Discharging Cutoff Capacity', required: true },
          { key: 'grid_charge', label: 'Charge From Grid Function', required: false },
        ],
      },
      {
        name: "Effektövervakning",
        sensors: [
          { key: 'local_load_power', label: 'Inverter Active Power', required: false },
          { key: 'pv_power', label: 'Solar PV Power (Input Power)', required: false },
          { key: 'import_power', label: 'Grid Power (power meter, net signed)', required: false },
        ],
      },
      {
        name: 'Lifetime Energy',
        sensors: [
          { key: 'lifetime_solar_energy', label: 'Accumulated Yield Energy', required: true },
          { key: 'lifetime_battery_charged', label: 'Battery Total Charge', required: true },
          { key: 'lifetime_battery_discharged', label: 'Battery Total Discharge', required: true },
          { key: 'lifetime_export_to_grid', label: 'Grid Exported Energy (power meter)', required: true },
          { key: 'lifetime_import_from_grid', label: 'Grid Accumulated Energy (power meter)', required: true },
          // EMMA-only, disabled by default in HA — enable "Total Energy
          // Consumption" on the EMMA device, then re-run discovery (#730).
          { key: 'lifetime_load_consumption', label: 'Total Energy Consumption (EMMA)', required: false },
        ],
      },
    ],
  },
  {
    id: 'nordpool',
    name: 'Nord Pool Official',
    required: true,
    description: 'Electricity spot price data (HA Nord Pool official integration — config entry ID is auto-detected from the integration credentials)',
    sensorGroups: [],
  },
  {
    id: 'solar_forecast',
    name: "Solprognos (Solcast)",
    required: false,
    description: "Prognos för solproduktion från Solcast via Home Assistant. Används för att planera laddning och urladdning utifrån väntad solproduktion.",
    sensorGroups: [
      {
        name: "Dygnsprognoser",
        sensors: [
          { key: 'solar_forecast_today', label: "Prognos idag (kWh)", required: false },
          { key: 'solar_forecast_tomorrow', label: "Prognos imorgon (kWh)", required: false },
        ],
      },
    ],
  },
  {
    id: 'consumption_overlay',
    name: "Planerade förbrukningsändringar",
    required: false,
    description:
      "Valfri mallsensor vars attribut ”blocks” anger kända kommande förbrukningsändringar, exempelvis billaddning eller en avstängd poolpump. Tillämpas ovanpå vald förbrukningsprognos.",
    sensorGroups: [
      {
        name: "Planerade ändringar",
        sensors: [
          { key: 'consumption_overlay', label: "Planerade förbrukningsändringar", required: false },
        ],
      },
    ],
  },
  {
    id: 'phase_current',
    name: "Fasströmsövervakning",
    required: false,
    description: "Strömsensorer per fas, exempelvis Tibber Pulse eller Shelly 3EM, för säkringsskydd. Identifieras från entiteterna current_l1/l2/l3.",
    sensorGroups: [
      {
        name: "Fasströmmar",
        sensors: [
          { key: 'current_l1', label: "Ström fas L1", required: false },
          { key: 'current_l2', label: "Ström fas L2", required: false },
          { key: 'current_l3', label: "Ström fas L3", required: false },
        ],
      },
    ],
  },
  {
    id: 'discharge_inhibit',
    name: "Blockering av urladdning",
    required: false,
    description: "Binärsensor som blockerar batteriurladdning vid billaddning. Sensorer vars namn slutar med _charging eller _is_charging identifieras automatiskt. Ange annars sensorn manuellt.",
    sensorGroups: [
      {
        name: "Begränsning",
        sensors: [
          { key: 'discharge_inhibit', label: "Sensor för urladdningsblockering", required: false },
        ],
      },
    ],
  },

];

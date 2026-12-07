import WeatherLocationSettings from './WeatherLocationSettings';
import React from 'react';
import { SectionCard } from './FormHelpers';

export interface HomeForm {
  consumption: number;
  consumptionStrategy: string;
  maxFuseCurrent: number;
  voltage: number;
  safetyMarginFactor: number;
  phaseCount: number;
  powerMonitoringEnabled: boolean;
  /** Cumulative/lifetime energy sensors for loads (typically EV chargers)
   * to exclude from the ha_statistics baseline before it is computed —
   * see issue #706. Empty by default; only meaningful for that strategy. */
  managedLoadSensors: string[];
}

interface Props {
  form: HomeForm;
  onChange: (f: HomeForm) => void;
  sensors?: Record<string, string>;
}

export function HomeFormSection(_props: Props) {
  return (
    <SectionCard title="Förbrukningsprognos" description="Väderanpassad · CM10">
      <WeatherLocationSettings />
    </SectionCard>
  );
}

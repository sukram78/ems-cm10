import SavingsHistory from '../components/SavingsHistory';
import React, { useState } from 'react';
import { SavingsAggregateView, SAVINGS_PERIOD_LABELS } from '../components/SavingsAggregateView';
import DateSelector from '../components/DateSelector';
import { useAvailableDashboardDates } from '../hooks/useAvailableDashboardDates';
import { SavingsAggregatePeriod } from '../api/scheduleApi';
import { toISODate } from '../utils/timeUtils';

type SavingsResolution = SavingsAggregatePeriod;

const RESOLUTIONS: SavingsResolution[] = ['day', 'week', 'month', 'year'];

const SavingsPage: React.FC = () => {
  const [resolution, setResolution] = useState<SavingsResolution>('day');
  const [selectedDate, setSelectedDate] = useState<Date>(new Date());
  const availableDates = useAvailableDashboardDates();

  const isLive = toISODate(selectedDate) === toISODate(new Date());

  return (
    <div className="space-y-6">
      <div className="bg-white dark:bg-gray-800 p-6 rounded-lg shadow">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div>
            <h1 className="text-2xl font-bold text-gray-900 dark:text-white mb-2">Besparingsrapport</h1>
            <p className="text-gray-600 dark:text-gray-300">
              Registrerad nettokostnad för el och beräknad besparing från solceller och batteri jämfört med enbart elnät över tid.
            </p>

          </div>

          <div className="flex flex-col items-end gap-3">
            <DateSelector
              selectedDate={selectedDate}
              onDateChange={setSelectedDate}
              availableDates={availableDates}
              resolution={resolution}
            />
            <div className="flex bg-gray-100 dark:bg-gray-700 rounded-lg p-1 w-fit">
              {RESOLUTIONS.map((r) => (
                <button
                  key={r}
                  onClick={() => setResolution(r)}
                  className={`px-3 py-1 rounded-md text-sm font-medium capitalize transition-colors ${
                    resolution === r
                      ? 'bg-white dark:bg-gray-600 text-gray-900 dark:text-white shadow-sm'
                      : 'text-gray-600 dark:text-gray-300'
                  }`}
                >
                  {SAVINGS_PERIOD_LABELS[r]}
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>



      <SavingsAggregateView
        afterHero={<SavingsHistory />}
        period={resolution}
        date={isLive ? undefined : toISODate(selectedDate)}
      />
    </div>
  );
};

export default SavingsPage;

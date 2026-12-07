import React from 'react';
import { useNavigate } from 'react-router-dom';
import { AlertCircle, Zap } from 'lucide-react';
import SystemHealthComponent from '../components/SystemHealth';
import { useReportProblem } from '../components/ReportProblemContext';

const SystemHealthPage: React.FC = () => {
  const navigate = useNavigate();
  const { openReportProblem } = useReportProblem();

  return (
    <div className="p-6 space-y-6 bg-gray-50 dark:bg-gray-900 min-h-screen">
      <div className="mb-6 flex justify-between items-start">
        <div>
          <h1 className="text-2xl font-bold text-gray-900 dark:text-white">Systemstatus</h1>
          <p className="text-gray-600 dark:text-gray-300">
            Kontrollera att systemets delar har tillgång till nödvändiga sensorer och fungerar korrekt.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={() => navigate('/setup')}
            className="flex items-center gap-2 px-4 py-2 rounded-lg bg-green-600 hover:bg-green-700 text-white font-medium transition-colors"
            title={"Kör automatisk konfiguration för att hitta sensorer och integrationer"}
          >
            <Zap className="w-4 h-4" />
            Konfigurera automatiskt
          </button>

          <button
            onClick={() => openReportProblem()}
            className="flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white font-medium transition-colors"
            title={"Rapportera problem – felhistorik och nedladdning av diagnostik"}
          >
            <AlertCircle className="w-4 h-4" />
            Rapportera problem
          </button>
        </div>
      </div>
      
      <div className="mb-6">
        <SystemHealthComponent />
      </div>
      
      <div className="mt-8 bg-gray-100 dark:bg-gray-800/50 p-4 rounded-lg border border-gray-200 dark:border-gray-700">
        <h3 className="text-sm font-medium text-gray-700 dark:text-gray-300 mb-3">Statusindikatorer</h3>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
          <div>
            <ul className="space-y-1 text-gray-600 dark:text-gray-400">
              <li><span className="text-green-600 dark:text-green-400 font-medium">OK</span>: Fungerar med alla nödvändiga sensorer.</li>
              <li><span className="text-amber-600 dark:text-amber-400 font-medium">WARNING</span>: Har mindre problem men kan fungera med begränsningar.</li>
              <li><span className="text-red-600 dark:text-red-400 font-medium">ERROR</span>: Har allvarliga problem och kan fungera felaktigt.</li>
            </ul>
          </div>
          <div>
            <ul className="space-y-1 text-gray-600 dark:text-gray-400">
              <li><span className="font-medium">Obligatorisk</span>: Krävs för systemets grundfunktion.</li>
              <li><span className="font-medium">Valfri</span>: Utökar funktionen men krävs inte för grundläggande drift.</li>
            </ul>
          </div>
        </div>
      </div>
    </div>
  );
};

export default SystemHealthPage;
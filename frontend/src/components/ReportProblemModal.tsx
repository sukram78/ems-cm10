import { useEffect, useRef, useState } from 'react';
import { X, Download } from 'lucide-react';
import { downloadDebugBundle } from '../lib/reportProblem';

interface Props {
  open: boolean;
  onClose: () => void;
  initialTitle?: string;
  initialDescription?: string;
}

export default function ReportProblemModal({ open, onClose, initialTitle = '', initialDescription = '' }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filename, setFilename] = useState<string | null>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    setError(null);
    setFilename(null);
    closeRef.current?.focus();
  }, [open, initialTitle, initialDescription]);
  useEffect(() => {
    if (!open) return;
    const handler = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [open, onClose]);
  if (!open) return null;
  const download = async () => {
    setBusy(true); setError(null);
    try { setFilename(await downloadDebugBundle({ title: initialTitle, description: initialDescription })); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Kunde inte skapa diagnostikfilen."); }
    finally { setBusy(false); }
  };
  return <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50" onClick={onClose}>
    <div role="dialog" aria-modal="true" aria-labelledby="report-problem-title" onClick={event => event.stopPropagation()}
      className="mx-4 w-full max-w-xl max-h-[90dvh] overflow-y-auto rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 shadow-xl">
      <div className="flex items-center justify-between border-b border-gray-200 dark:border-gray-700 px-5 py-4">
        <h2 id="report-problem-title" className="text-lg font-semibold text-gray-900 dark:text-gray-100">Rapportera problem</h2>
        <button ref={closeRef} onClick={onClose} aria-label={"Stäng"} className="text-gray-500 hover:text-gray-900 dark:hover:text-white"><X className="h-5 w-5" /></button>
      </div>
      <div className="space-y-4 px-5 py-4">
        <p className="text-sm text-gray-600 dark:text-gray-300">Ladda ned diagnostik för felsökning.</p>
        {error && <p role="alert" className="text-sm text-red-700 dark:text-red-300">{error}</p>}
        {filename && <p role="status" className="text-sm text-green-700 dark:text-green-300">Sparad som {filename}</p>}
      </div>
      <div className="flex justify-end border-t border-gray-200 dark:border-gray-700 px-5 py-3">
        <button onClick={download} disabled={busy} className="flex items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm text-white hover:bg-blue-700 disabled:opacity-50"><Download className="h-4 w-4" />{busy ? "Skapar…" : "Ladda ned diagnostik"}</button>
      </div>
    </div>
  </div>;
}

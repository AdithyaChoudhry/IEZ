/** Master Process DB: synchronisation, coverage, a paged view (columns of the filtered instruments only), download and history. */
import { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, Download } from 'lucide-react';
import api from '@/services/api';
import Card from '../../ui/Card';
import Button from '../../ui/Button';
import Alert from '../../ui/Alert';
import SyncPanel from './SyncPanel';
import StartAfresh from './StartAfresh';
import { Stats, downloadFile, errorText, inputClass, inputStyle, muted, strong, type MasterStatus } from './shared';

interface Row { s_no: number; tag: string; standard: Record<string, string>; type: string; flag: string | null; values: Record<string, string | number>;
  applicable: string[]; sources: Record<string, string>; coverage: { status: string; mapped: number; filled: number; placeholders: number; missing: string[] } }
interface View { total: number; page: number; pages: number; columns: string[]; rows: Row[];
  facets: { names: string[]; measuring: string[]; profiles: { key: string; label: string }[] } }
interface Entry { batch_id: number; tag: string; field: string; previous: any; new: any; action: string; file: string; row: number; by: string; at: string }
const LABELS: Record<string, string> = { complete: 'All mapped fields filled', partial: 'Partly filled', pending: 'Pending', unmapped: 'No profile' };
const MAX_COLUMNS = 60;

export default function MasterTab({ file, project, status, onChanged }: {
  file: File | null; project: string; status: MasterStatus | null; onChanged: () => void;
}) {
  const [view, setView] = useState<View | null>(null);
  const [q, setQ] = useState({ search: '', name: '', measuring: '', profile: '', coverage: '', page: 1 });
  const [history, setHistory] = useState<Entry[] | null>(null);
  const [historyTag, setHistoryTag] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => { setView(null); setHistory(null); setQ({ search: '', name: '', measuring: '', profile: '', coverage: '', page: 1 }); }, [project]);
  useEffect(() => { setHistory(null); }, [status?.version]);
  const load = useCallback(() => {
    if (!project || !status?.initialised) { setView(null); return; }
    api.get<View>(`/process-db/projects/${project}/master`, { params: { ...q, size: 25 } })
      .then((r) => { setView(r.data); setError(''); })
      .catch((e) => setError(errorText(e, 'The Master Process DB could not be read.')));
  }, [project, status?.initialised, status?.version, q]);
  useEffect(() => { const timer = window.setTimeout(load, 250); return () => window.clearTimeout(timer); }, [load]);

  const download = async () => {
    setBusy(true); setError('');
    try { await downloadFile('get', `/process-db/projects/${project}/master/download`); }
    catch (e: any) { setError(errorText(e, 'Download failed.')); }
    finally { setBusy(false); }
  };
  const loadHistory = (tag = historyTag) => api.get(`/process-db/projects/${project}/history`, { params: { tag } })
    .then((r) => setHistory(r.data.entries)).catch((e) => setError(errorText(e, 'The history could not be read.')));
  const reviewed = async (tag: string) => {
    const form = new FormData(); form.append('tag', tag);
    await api.post(`/process-db/projects/${project}/instruments/reviewed`, form, { headers: { 'Content-Type': 'multipart/form-data' } });
    load(); onChanged();
  };
  const set = (patch: Partial<typeof q>) => setQ((x) => ({ ...x, page: 1, ...patch }));
  const select = (key: 'name' | 'measuring' | 'profile' | 'coverage', label: string, options: [string, string][]) => (
    <select className={inputClass} style={inputStyle} value={q[key]} aria-label={label} onChange={(e) => set({ [key]: e.target.value })}>
      <option value="">{label}: all</option>
      {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
    </select>
  );
  const columns = view?.columns.slice(0, MAX_COLUMNS) || [];

  if (!project) return <Alert variant="warning" title="No project selected">Select a project to open its Master Process DB.</Alert>;
  const c = status?.coverage;

  return (
    <div className="space-y-4">
      {error && <Alert variant="error" onClose={() => setError('')}>{error}</Alert>}
      {status?.initialised && c && (
        <Card title="Master Process DB" description={`Version ${status.version} · IODB ${status.iodb_filename} · synchronised by ${status.synced_by}`}>
          <Stats items={[['Total physical instruments', status.instruments], ['Instruments with process data', status.with_data],
            ['All mapped fields filled', c.complete], ['Partly filled', c.partial], ['Pending', c.pending], ['No mapping profile', c.unmapped],
            ['Retired (kept separately)', status.retired], ['Flagged for review', status.flagged]]} />
          <p className="text-xs mt-2" style={muted}>Coverage counts the columns mapped to each instrument's profile (REMARKS excluded). The mapping does not say which are mandatory, so this is not confirmed engineering completeness.</p>
          {!status.template?.current && <p className="text-sm text-amber-600 mt-2">The Process DB template changed since the last synchronisation: synchronise the IODB again.</p>}
          {!!status.values_outside_schema?.length && <p className="text-sm text-amber-600 mt-2">Data kept for columns the template no longer has: {status.values_outside_schema.join(', ')}</p>}
          <Button className="mt-3" onClick={download} loading={busy}><Download className="w-4 h-4" />Download Master Process DB</Button>
        </Card>
      )}

      <SyncPanel file={file} project={project} status={status} onSynced={onChanged} />
      <StartAfresh file={file} project={project} status={status} onDone={onChanged} />

      {view && (
        <Card title={`Instruments (${view.total})`}>
          <div className="flex flex-wrap gap-2 mb-3">
            <input className={inputClass} style={inputStyle} placeholder="Search tag number" value={q.search} onChange={(e) => set({ search: e.target.value })} />
            {select('name', 'Instrument name', view.facets.names.map((v) => [v, v]))}
            {view.facets.measuring.length > 0 && select('measuring', 'Measuring type', view.facets.measuring.map((v) => [v, v]))}
            {select('profile', 'Profile', [...view.facets.profiles.map((p) => [p.key, p.label] as [string, string]), ['none', 'No profile']])}
            {select('coverage', 'Process data', Object.entries(LABELS))}
          </div>
          <div className="overflow-auto max-h-[32rem] border rounded-lg" style={{ borderColor: 'var(--b1)' }}>
            <table className="text-xs whitespace-nowrap" data-testid="master-table">
              <thead className="sticky top-0 z-20" style={{ background: 'var(--s2)', color: 'var(--t1)' }}>
                <tr>
                  <th className="px-2 py-1.5 text-left sticky left-0 z-30" style={{ background: 'var(--s2)' }}>Tag number</th>
                  {['Instrument name', 'Service', 'Mapped fields'].map((h) => <th key={h} className="px-2 py-1.5 text-left">{h}</th>)}
                  {columns.map((h) => <th key={h} className="px-2 py-1.5 text-left">{h}</th>)}
                </tr>
              </thead>
              <tbody>
                {view.rows.map((r) => (
                  <tr key={r.tag} className="border-t" style={{ borderColor: 'var(--b1)', color: 'var(--t0)' }}>
                    <td className="px-2 py-1 font-mono sticky left-0 z-10" style={{ background: 'var(--s1)' }}>{r.tag}
                      {r.flag && <button className="block text-amber-600 underline" title={`${r.flag} Click when reviewed.`} onClick={() => reviewed(r.tag)}><AlertTriangle className="inline w-3 h-3 mr-1" />Review</button>}</td>
                    <td className="px-2 py-1">{r.standard['INSTRUMENT NAME']}</td>
                    <td className="px-2 py-1">{r.standard.SERVICE}</td>
                    <td className="px-2 py-1" title={r.coverage.missing.length ? `Missing: ${r.coverage.missing.join(', ')}` : ''}>
                      {r.coverage.status === 'unmapped' ? 'No profile' : `${r.coverage.filled} / ${r.coverage.mapped}${r.coverage.placeholders ? ` · ${r.coverage.placeholders} to confirm` : ''}`}</td>
                    {columns.map((h) => (
                      <td key={h} className="px-2 py-1" title={r.sources[h] || ''}>
                        {r.values[h] !== undefined ? String(r.values[h]) : <span style={muted}>{r.applicable.includes(h) ? '—' : r.coverage.status === 'unmapped' ? '' : 'n/a'}</span>}</td>))}
                  </tr>))}
              </tbody>
            </table>
          </div>
          <div className="flex flex-wrap items-center gap-3 mt-2 text-xs" style={muted}>
            <button className="underline" disabled={view.page <= 1} onClick={() => setQ((x) => ({ ...x, page: view.page - 1 }))}>Previous</button>
            Page {view.page} of {view.pages}
            <button className="underline" disabled={view.page >= view.pages} onClick={() => setQ((x) => ({ ...x, page: view.page + 1 }))}>Next</button>
            <span>{view.columns.length === 0 ? 'No process data yet: choose a profile to see its columns.'
              : view.columns.length > MAX_COLUMNS ? `Showing ${MAX_COLUMNS} of ${view.columns.length} process columns: filter by profile, or download the workbook.`
              : '— = missing · hover a value to see the file it came from'}</span>
          </div>
        </Card>
      )}

      {status?.initialised && (
        <Card title="Consolidation history">
          <div className="flex gap-2 mb-2">
            <input className={inputClass} style={inputStyle} placeholder="Tag number (optional)" value={historyTag} onChange={(e) => setHistoryTag(e.target.value)} />
            <Button variant="secondary" size="sm" onClick={() => loadHistory()}>Show history</Button>
          </div>
          {history && (history.length === 0 ? <p className="text-sm" style={strong}>No consolidation recorded.</p> : (
            <div className="overflow-auto max-h-72">
              <table className="w-full text-xs min-w-[720px]" data-testid="history-table">
                <thead><tr style={muted}>{['When', 'Tag', 'Parameter', 'Previous', 'Uploaded', 'Action', 'File and row', 'By'].map((h) => <th key={h} className="text-left px-2 py-1">{h}</th>)}</tr></thead>
                <tbody>{history.map((h, i) => (
                  <tr key={i} className="border-t" style={{ borderColor: 'var(--b1)', color: 'var(--t0)' }}>
                    <td className="px-2 py-1">{new Date(h.at).toLocaleString()}</td><td className="px-2 py-1 font-mono">{h.tag}</td><td className="px-2 py-1">{h.field}</td>
                    <td className="px-2 py-1">{h.previous ?? 'Blank'}</td><td className="px-2 py-1">{String(h.new)}</td><td className="px-2 py-1">{h.action}</td>
                    <td className="px-2 py-1">{h.file}, row {h.row}</td><td className="px-2 py-1">{h.by}</td>
                  </tr>))}</tbody>
              </table>
            </div>))}
        </Card>
      )}
    </div>
  );
}

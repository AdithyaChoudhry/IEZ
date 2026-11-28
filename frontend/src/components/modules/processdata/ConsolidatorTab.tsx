/** Process DB Consolidator: completed files -> validation -> review -> committed into the Master Process DB. */
import { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, CheckCircle2, Download, Trash2, Upload, XCircle } from 'lucide-react';
import api from '@/services/api';
import Card from '../../ui/Card';
import Button from '../../ui/Button';
import Alert from '../../ui/Alert';
import { Stats, downloadFile, errorText, inputClass, inputStyle, muted, strong, type MasterStatus } from './shared';

interface Option { value: string | number; file: string; sheet: string; row: number; revision: string; also_in: string[] }
interface Item { id: string; tag: string; field: string; existing: string | number | null; options: Option[]; kind: 'new' | 'changed' | 'conflict';
  flags: string[]; note: string; default: 'accept' | 'retain' }
interface FileReport { file: string; valid: boolean; error: string; note: string; rows?: number; matched_tags?: number; filled_values?: number;
  unknown_columns?: { column: string; heading: string; filled_cells: number }[]; warnings?: string[] }
interface Preview { batch_id: number; items: Item[]; files: FileReport[]; summary: Record<string, number>;
  unmatched: { tag: string; file: string; row: number; reason: string }[];
  discrepancies: { tag: string; field: string; master: string; uploaded: string; file: string; row: number }[] }
interface Result { accepted_values: number; updated_instruments: number; unresolved_conflicts: number; retained: number }
type Decision = number | 'retain';
const PAGE = 50;

export default function ConsolidatorTab({ project, status, onChanged, onViewMaster }: {
  project: string; status: MasterStatus | null; onChanged: () => void; onViewMaster: () => void;
}) {
  const [files, setFiles] = useState<File[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [decisions, setDecisions] = useState<Record<string, Decision>>({});
  const [result, setResult] = useState<Result | null>(null);
  const [filter, setFilter] = useState('all');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [drag, setDrag] = useState(false);

  const clear = () => { setPreview(null); setDecisions({}); setResult(null); setPage(0); };
  useEffect(() => { setFiles([]); clear(); setError(''); }, [project]);
  useEffect(() => { clear(); }, [status?.iodb_sha256]); // eslint-disable-line react-hooks/exhaustive-deps

  const add = (list: FileList | null) => {
    if (!list?.length) return;
    const fresh = Array.from(list).filter((f) => !files.some((g) => g.name === f.name && g.size === f.size && g.lastModified === f.lastModified));
    setFiles([...files, ...fresh]); clear(); setError('');
  };

  const validate = async () => {
    setBusy(true); setError(''); clear();
    try {
      const form = new FormData();
      files.forEach((f) => form.append('files', f));
      const r = await api.post<Preview>(`/process-db/projects/${project}/consolidate/preview`, form, { headers: { 'Content-Type': 'multipart/form-data' } });
      setPreview(r.data);
      setDecisions(Object.fromEntries(r.data.items.map((i) => [i.id, i.default === 'accept' ? 0 : 'retain'])));
    } catch (e: any) { setError(errorText(e, 'The files could not be validated.')); }
    finally { setBusy(false); }
  };
  const apply = async () => {
    if (!preview) return;
    setBusy(true); setError('');
    try {
      const form = new FormData();
      form.append('decisions', JSON.stringify(decisions));
      const r = await api.post<Result>(`/process-db/projects/${project}/consolidate/${preview.batch_id}/apply`, form, { headers: { 'Content-Type': 'multipart/form-data' } });
      setResult(r.data); setPreview(null); setFiles([]); onChanged();
    } catch (e: any) {
      setError(errorText(e, 'Nothing was consolidated.'));
      if (e?.response?.status === 409 || e?.response?.status === 404) clear();
    } finally { setBusy(false); }
  };

  const shown = useMemo(() => (preview?.items || []).filter((i) =>
    (filter === 'all' || (filter === 'review' ? i.default === 'retain' : i.kind === filter))
    && `${i.tag} ${i.field}`.toLowerCase().includes(search.toLowerCase())), [preview, filter, search]);
  useEffect(() => { setPage(0); }, [filter, search]);
  const accepted = Object.values(decisions).filter((d) => d !== 'retain').length;
  const bulk = (value: 'accept' | 'retain') => setDecisions((d) => ({ ...d, ...Object.fromEntries(shown
    .filter((i) => value === 'retain' || i.options.length === 1).map((i) => [i.id, value === 'retain' ? 'retain' as const : 0])) }));
  const text = (v: string | number | null) => (v === null ? 'Blank' : String(v));

  if (!project) return <Alert variant="warning" title="No project selected">Select a project to consolidate completed Process DB files.</Alert>;
  if (!status?.initialised) return <Alert variant="warning" title="No Master Process DB yet">Initialise it from the project's IODB in the Master Process DB tab first.</Alert>;

  return (
    <div className="space-y-4">
      {error && <Alert variant="error" title="Consolidation" onClose={() => setError('')}>{error}</Alert>}
      <Stats items={[['Current project', project], ['Master Process DB', `Initialised · version ${status.version}`], ['Physical instruments', status.instruments ?? '-'],
        ['Instruments with process data', status.with_data ?? '-']]} />
      <p className="text-xs" style={muted}>Current IODB: {status.iodb_filename}</p>

      <Card title="Upload completed Process DB files">
        <label className="block border-2 border-dashed rounded-xl p-6 text-center cursor-pointer" data-testid="drop-zone"
               style={{ borderColor: drag ? 'var(--em)' : 'var(--b2)' }}
               onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
               onDrop={(e) => { e.preventDefault(); setDrag(false); add(e.dataTransfer.files); }}>
          <Upload className="w-6 h-6 mx-auto mb-1" style={muted} />
          <span className="text-sm" style={strong}>Drag and drop Excel files here, or click to choose (several at once)</span>
          <input type="file" multiple accept=".xlsx,.xlsm" className="hidden" onChange={(e) => { add(e.target.files); e.target.value = ''; }} />
        </label>
        {files.length > 0 && (
          <ul className="mt-3 space-y-1" data-testid="file-list">
            {files.map((f, i) => (
              <li key={`${f.name}-${f.lastModified}`} className="flex items-center gap-2 text-sm" style={strong}>
                <CheckCircle2 className="w-4 h-4" style={muted} /><span className="flex-1">{f.name}</span>
                <button aria-label={`Remove ${f.name}`} onClick={() => { setFiles(files.filter((_, j) => j !== i)); clear(); }}><Trash2 className="w-4 h-4" style={muted} /></button>
              </li>))}
          </ul>
        )}
        <Button className="mt-3" onClick={validate} disabled={files.length === 0} loading={busy && !preview}>Validate files and review changes</Button>
      </Card>

      {result && (
        <Card title="Consolidation complete">
          <Stats items={[['Accepted process values', result.accepted_values], ['Updated instruments', result.updated_instruments],
            ['Unresolved conflicts', result.unresolved_conflicts], ['Values kept as they were', result.retained]]} />
          <div className="flex flex-wrap gap-2 mt-3">
            <Button variant="secondary" onClick={onViewMaster}>View Master Process DB</Button>
            <Button onClick={() => downloadFile('get', `/process-db/projects/${project}/master/download`).catch((e) => setError(errorText(e, 'Download failed.')))}>
              <Download className="w-4 h-4" />Download Master Process DB</Button>
          </div>
        </Card>
      )}

      {preview && (
        <>
          <Card title="File validation">
            <ul className="space-y-2 text-sm" data-testid="file-report">
              {preview.files.map((f) => (
                <li key={f.file} style={strong}>
                  {f.valid ? <CheckCircle2 className="inline w-4 h-4 mr-1 text-green-600" /> : <XCircle className="inline w-4 h-4 mr-1 text-red-500" />}
                  <b>{f.file}</b>{f.valid ? ` — ${f.rows} row(s), ${f.matched_tags} matched tag(s), ${f.filled_values} value(s)` : <span className="text-red-500"> — {f.error}</span>}
                  {f.note && <span className="block text-xs text-amber-600">{f.note}</span>}
                  {(f.unknown_columns || []).map((u) => <span key={u.column} className="block text-xs text-amber-600">Column {u.column} "{u.heading}" is not a master column: not transferred ({u.filled_cells} filled cell(s)).</span>)}
                  {(f.warnings || []).map((w) => <span key={w} className="block text-xs text-amber-600">{w}</span>)}
                </li>))}
            </ul>
          </Card>

          <Card title="Consolidation preview">
            <Stats items={[['Matched instruments', preview.summary.matched_instruments], ['New values', preview.summary.new_values],
              ['Identical existing values', preview.summary.identical_values], ['Revised values', preview.summary.changed_values],
              ['Conflicting values', preview.summary.conflicts], ['Unmatched tags', preview.summary.unmatched_tags],
              ['Unrecognised columns', preview.summary.unknown_columns], ['Standard field differences', preview.summary.standard_discrepancies]]} />
            {preview.unmatched.length > 0 && (
              <details className="text-xs mt-3"><summary className="cursor-pointer text-amber-600">Unmatched tags — not transferred</summary>
                <ul className="mt-1 ml-4 list-disc max-h-40 overflow-auto" style={muted}>{preview.unmatched.map((u) => <li key={`${u.file}-${u.row}`}><b>{u.tag}</b> ({u.file}, row {u.row}): {u.reason}</li>)}</ul></details>)}
            {preview.discrepancies.length > 0 && (
              <details className="text-xs mt-2" open><summary className="cursor-pointer text-amber-600">Columns A–N differ from the IODB — the master is not changed; that tag's values need your decision</summary>
                <ul className="mt-1 ml-4 list-disc max-h-40 overflow-auto" style={muted}>{preview.discrepancies.map((d) => <li key={`${d.file}-${d.row}-${d.field}`}><b>{d.tag}</b> {d.field}: master "{d.master}" · uploaded "{d.uploaded}" ({d.file}, row {d.row})</li>)}</ul></details>)}
          </Card>

          <Card title={`Review changes (${preview.items.length})`}>
            <div className="flex flex-wrap items-center gap-2 mb-3">
              <select className={inputClass} style={inputStyle} value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Show">
                <option value="all">All changes</option><option value="review">Needs review</option><option value="conflict">Conflicts</option>
                <option value="changed">Revised values</option><option value="new">New values</option>
              </select>
              <input className={inputClass} style={inputStyle} placeholder="Search tag or parameter" value={search} onChange={(e) => setSearch(e.target.value)} />
              <button type="button" className="text-sm underline" onClick={() => bulk('accept')}>Accept all shown</button>
              <button type="button" className="text-sm underline" onClick={() => bulk('retain')}>Keep existing for all shown</button>
              <span className="text-xs" style={muted}>Conflicts are always chosen one by one.</span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs min-w-[760px]" data-testid="review-table">
                <thead><tr style={muted}>{['Tag number', 'Process parameter', 'Existing value', 'Action (uploaded value and source)', 'Check'].map((h) => <th key={h} className="text-left px-2 py-1">{h}</th>)}</tr></thead>
                <tbody>
                  {shown.slice(page * PAGE, (page + 1) * PAGE).map((i) => (
                    <tr key={i.id} className="border-t align-top" style={{ borderColor: 'var(--b1)', color: 'var(--t0)' }}>
                      <td className="px-2 py-1 font-mono">{i.tag}</td><td className="px-2 py-1">{i.field}</td><td className="px-2 py-1">{text(i.existing)}</td>
                      <td className="px-2 py-1">
                        <select className={`${inputClass} w-full`} style={inputStyle} aria-label={`Action for ${i.tag} ${i.field}`} value={String(decisions[i.id] ?? 'retain')}
                                onChange={(e) => setDecisions((d) => ({ ...d, [i.id]: e.target.value === 'retain' ? 'retain' : Number(e.target.value) }))}>
                          <option value="retain">{i.existing === null ? 'Leave blank' : `Keep existing: ${i.existing}`}</option>
                          {i.options.map((o, n) => <option key={n} value={n}>Accept {String(o.value)} — {o.file}, {o.sheet} row {o.row}{o.revision ? `, rev ${o.revision}` : ''}{o.also_in.length ? ` (+${o.also_in.length} same)` : ''}</option>)}
                        </select>
                      </td>
                      <td className="px-2 py-1">
                        <span className="font-semibold">{{ new: 'New', changed: 'Revised', conflict: 'Conflict' }[i.kind]}</span>
                        {i.flags.map((f) => <span key={f} className="block text-amber-600"><AlertTriangle className="inline w-3 h-3 mr-1" />{f}</span>)}
                        {i.note && <span className="block" style={muted}>{i.note}</span>}
                      </td>
                    </tr>))}
                </tbody>
              </table>
            </div>
            {shown.length > PAGE && (
              <div className="flex items-center gap-3 mt-2 text-xs" style={muted}>
                <button disabled={page === 0} onClick={() => setPage(page - 1)} className="underline">Previous</button>
                Page {page + 1} of {Math.ceil(shown.length / PAGE)}
                <button disabled={(page + 1) * PAGE >= shown.length} onClick={() => setPage(page + 1)} className="underline">Next</button>
              </div>)}
            <Button className="mt-4" fullWidth onClick={apply} disabled={preview.items.length === 0} loading={busy}>
              Consolidate into Master Process DB — accept {accepted} value(s)
            </Button>
            {preview.items.length === 0 && <p className="text-sm mt-2" style={strong}>Nothing to change: the information in these files is already in the Master Process DB.</p>}
          </Card>
        </>
      )}
    </div>
  );
}

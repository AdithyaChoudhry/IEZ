/**
 * The project's Process DB as one thing, shown above the Consolidator and the Master Process DB tabs: what is active and saved
 * on the server, and the four actions on it - create from an IODB, upload an existing Process DB, download and reset.
 * Nothing changes before it has been reviewed, and an active database is never replaced or reset without confirmation.
 */
import { useState } from 'react';
import { AlertTriangle, CheckCircle2, Download, FilePlus2, FileUp, Loader2, RotateCcw, XCircle } from 'lucide-react';
import api from '@/services/api';
import Card from '../../ui/Card';
import Button from '../../ui/Button';
import Alert from '../../ui/Alert';
import Dialog from './Dialog';
import { Stats, downloadFile, errorText, inputClass, inputStyle, muted, strong, type MasterStatus } from './shared';

interface Active { instruments: number; with_data: number; source_filename: string }
interface CreateReview { filename: string; sha256: string; base_version: number; instruments: number; without_profile: number;
  review: { tag: string; issue: string }[]; notes: string[]; active: Active | null; summary: Record<string, number> }
interface UploadReview {
  file: string; sha256: string; sheet: string; sheets: string[]; needs_sheet: boolean; base_version: number; active: Active | null;
  errors: string[]; warnings: string[]; acknowledge: string[]; instrument_total: number;
  instruments: { tag: string; name: string; measuring: string; values: number; row: number }[];
  columns: { recognised: number; historical: { column: string; heading: string; read_as: string }[]; missing_mandatory: string[];
    missing_optional: string[]; duplicate: string[];
    unknown: { column: string; heading: string; filled_cells: number; samples: { tag: string; value: string | number }[] }[] };
  counts: { records: number; instruments: number; identical_duplicates: number; conflicting_duplicates: number; untagged: number;
    populated_values: number; empty_mapped_values: number };
  duplicates: { tag: string; rows: number[]; differs: { field: string; values: (string | number | null)[] }[] }[];
  coverage: { percent: number | null; filled: number; mapped: number };
}
type Mode = null | 'create' | 'upload';
type Confirm = null | 'reset' | 'replace';

const SOURCE: Record<string, string> = { iodb: 'Created from IODB', process_db: 'Existing Process DB Upload' };
const when = (s?: string | null) => (s ? new Date(s).toLocaleString() : '-');
const form = (fields: Record<string, string | Blob>) => {
  const f = new FormData();
  Object.entries(fields).forEach(([k, v]) => f.append(k, v));
  return f;
};
const multipart = { headers: { 'Content-Type': 'multipart/form-data' } };

export default function DatabasePanel({ project, status, statusError, sharedIodb, onRetry, onChanged }: {
  project: string; status: MasterStatus | null; statusError: string; sharedIodb: File | null; onRetry: () => void; onChanged: () => void;
}) {
  const [mode, setMode] = useState<Mode>(null);
  const [iodb, setIodb] = useState<File | null>(null);
  const [workbook, setWorkbook] = useState<File | null>(null);
  const [createReview, setCreateReview] = useState<CreateReview | null>(null);
  const [upload, setUpload] = useState<UploadReview | null>(null);
  const [acknowledged, setAcknowledged] = useState(false);
  const [search, setSearch] = useState('');
  const [confirm, setConfirm] = useState<Confirm>(null);
  const [backup, setBackup] = useState<number | null>(null);         // version of the backup whose download was started
  const [busy, setBusy] = useState('');                              // what is running, in words
  const [saveFailed, setSaveFailed] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState('');

  if (!project) return null;
  const base = `/process-db/projects/${project}`;
  const iodbFile = iodb || sharedIodb;
  const active = !!status?.initialised;
  const db = status?.database;

  const close = () => { setMode(null); setIodb(null); setWorkbook(null); setCreateReview(null); setUpload(null);
    setAcknowledged(false); setSearch(''); setConfirm(null); setBackup(null); };
  const open = (m: Mode) => { close(); setMode(m); setError(''); setDone(''); };

  /** A request; a refused or failed one leaves everything as it was and reloads what the server really holds. */
  const run = async (what: string, saving: boolean, fallback: string, work: () => Promise<void>) => {
    setBusy(what); setError(''); setDone('');
    if (saving) setSaveFailed(false);
    try { await work(); }
    catch (e: any) {
      setError(errorText(e, fallback));
      if (saving && (!e?.response || e.response.status >= 500)) setSaveFailed(true);
      if (e?.response?.status === 409) { setCreateReview(null); setUpload(null); setConfirm(null); setBackup(null); }
      else setConfirm(null);
      onChanged();
    } finally { setBusy(''); }
  };
  const finished = (message: string) => { close(); setDone(message); onChanged(); };

  const download = () => run('Generating the Excel workbook', false, 'Download failed.', async () => {
    await downloadFile('get', `${base}/master/download`);
  });
  const reviewIodb = () => iodbFile && run('Validating the IODB', false,
    'Unable to initialize the Master Process DB. Please review the uploaded IODB.', async () => {
      setCreateReview((await api.post<CreateReview>(`${base}/create/preview`, form({ iodb_file: iodbFile }), multipart)).data);
    });
  const reviewWorkbook = (file = workbook, sheet = '') => file && run('Validating the Process DB workbook', false,
    'Unable to restore the uploaded Process DB. Please review the validation errors.', async () => {
      setAcknowledged(false);
      setUpload((await api.post<UploadReview>(`${base}/restore/preview`, form({ file, sheet }), multipart)).data);
    });

  /** The reviewed IODB or workbook becomes the active database (`version` = what the user saw when confirming). */
  const activate = (replace: boolean, version?: number) => {
    if (mode === 'create' && iodbFile && createReview) {
      return run('Saving the Master Process DB', true, 'Unable to save the Master Process DB. The last successfully saved database has been retained.', async () => {
        const r = await api.post(`${base}/create`, form({ iodb_file: iodbFile, iodb_sha256: createReview.sha256,
          base_version: String(version ?? createReview.base_version), replace: String(replace) }), multipart);
        finished(r.data.message);
      });
    }
    if (mode === 'upload' && workbook && upload) {
      return run('Saving the Master Process DB', true, 'Unable to replace the Master Process DB. The existing database has been retained.', async () => {
        const r = await api.post(`${base}/restore`, form({ file: workbook, sha256: upload.sha256, sheet: upload.sheet,
          base_version: String(version ?? upload.base_version), replace: String(replace), acknowledged: String(acknowledged) }), multipart);
        finished(r.data.message);
      });
    }
  };
  const doReset = (version: number) => run('Resetting the Master Process DB', true, 'Unable to reset the Master Process DB. Please try again.', async () => {
    const r = await api.post(`${base}/reset`, form({ base_version: String(version) }), multipart);
    finished(r.data.message);
  });
  /** Start the backup download; the destructive step is a second, separate confirmation. */
  const backupFirst = () => run('Generating the backup workbook', false, 'The backup could not be downloaded. Nothing was changed.', async () => {
    const got = await downloadFile('get', `${base}/master/download`);
    setBackup(Number(got.info?.version ?? status?.version));
  });

  const reviewed = mode === 'create' ? createReview : upload;
  const proceed = () => {
    if (!reviewed) return;
    if (reviewed.active) { setBackup(null); setConfirm('replace'); } else activate(false);
  };
  const shownInstruments = (upload?.instruments || []).filter((i) => `${i.tag} ${i.name}`.toLowerCase().includes(search.toLowerCase()));

  const saveState = busy && saveFailed === false && /Saving|Resetting/.test(busy) ? ['Saving', 'var(--gold)']
    : saveFailed ? ['Save Failed', 'var(--bad)'] : active ? ['Saved to Server', 'var(--ok)'] : ['No Active Database', 'var(--t2)'];

  const notices = (
    <>
      {busy && <p className="text-sm" style={muted} role="status"><Loader2 className="inline w-4 h-4 mr-1 animate-spin" />{busy}…</p>}
      {done && <Alert variant="success" onClose={() => setDone('')}>{done}</Alert>}
      {error && <Alert variant="error" onClose={() => setError('')}>{error}</Alert>}
    </>
  );

  if (!status) {                          // a failed request is never shown as "no database"
    return (
      <Card title="Process DB">
        {statusError ? (
          <div className="space-y-2"><Alert variant="error">{statusError}</Alert><Button variant="secondary" onClick={onRetry}>Retry</Button></div>
        ) : <p className="text-sm" style={muted}><Loader2 className="inline w-4 h-4 mr-1 animate-spin" />Retrieving the saved database…</p>}
      </Card>
    );
  }

  return (
    <div className="space-y-4" data-testid="database-panel">
      {notices}

      {!active && !mode && (
        <Card title="No Master Process DB Initialized"
              description="Create a new Master Process DB using an IODB or upload an existing Process DB workbook to resume previous engineering work.">
          <div className="grid md:grid-cols-2 gap-3" data-testid="empty-state">
            {([['create', FilePlus2, 'Create New Process DB', 'Upload an IODB to initialize a new Master Process DB with eligible instruments and applicable process parameters.'],
              ['upload', FileUp, 'Upload Existing Process DB', 'Upload a previously generated Master Process DB Excel workbook to restore existing process values and continue engineering work.']] as const)
              .map(([key, Icon, title, text]) => (
                <div key={key} className="rounded-xl p-4 flex flex-col gap-2" style={{ border: '1px solid var(--b2)' }}>
                  <Icon className="w-6 h-6" style={{ color: 'var(--em)' }} />
                  <p className="text-sm" style={muted}>{text}</p>
                  <Button className="mt-auto" onClick={() => open(key)}><Icon className="w-4 h-4" />{title}</Button>
                </div>))}
          </div>
        </Card>
      )}

      {active && db && (
        <Card title="Active Process DB">
          <dl className="grid grid-cols-2 md:grid-cols-4 gap-x-4 gap-y-2 text-sm" data-testid="database-info">
            {([['Database Status', 'Active'], ['Database Source', SOURCE[db.source_type] || db.source_type], ['Source Filename', db.source_filename || '-'],
              ['Total Instruments', status.instruments], ['Process Data Completeness', status.completeness?.percent == null ? '-' : `${status.completeness.percent}%`],
              ['Last Updated', when(db.updated_at)], ['Last Updated By', db.updated_by || '-'],
              ['Server Save Status', <span key="s" style={{ color: saveState[1] }}>● {saveState[0]}</span>]] as const).map(([label, value]) => (
              <div key={label as string} className="min-w-0">
                <dt className="text-xs" style={muted}>{label}</dt>
                <dd className="font-semibold break-words" style={strong}>{value}</dd>
              </div>))}
          </dl>
          <p className="text-xs mt-2" style={muted}>Completeness: filled share of the columns mapped to each instrument's profile ({status.completeness?.filled ?? 0} of {status.completeness?.mapped ?? 0}).</p>
          <div className="flex flex-wrap gap-2 mt-3">
            <Button variant="secondary" onClick={() => open('create')} disabled={!!busy}><FilePlus2 className="w-4 h-4" />Create New Process DB</Button>
            <Button variant="secondary" onClick={() => open('upload')} disabled={!!busy}><FileUp className="w-4 h-4" />Upload Existing Process DB</Button>
            <Button onClick={download} disabled={!!busy}><Download className="w-4 h-4" />Download Master Process DB</Button>
            <Button variant="danger" onClick={() => { close(); setError(''); setDone(''); setConfirm('reset'); }} disabled={!!busy}>
              <RotateCcw className="w-4 h-4" />Reset Master Process DB</Button>
          </div>
        </Card>
      )}

      {mode === 'create' && (
        <Card title="Create New Process DB" description="Builds an empty Process DB from the IODB's eligible instruments. No process value of an earlier database is carried over.">
          <div className="space-y-3">
            <label className="block text-sm" style={strong}>IODB Excel workbook
              <input type="file" accept=".xlsx,.xlsm,.xls" className="block mt-1 text-sm" data-testid="create-file"
                     onChange={(e) => { setIodb(e.target.files?.[0] || null); setCreateReview(null); }} />
            </label>
            {!iodb && sharedIodb && <p className="text-xs" style={muted}>Using the IODB chosen on this page: {sharedIodb.name}</p>}
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={reviewIodb} disabled={!iodbFile || !!busy}>Validate IODB</Button>
              <Button variant="secondary" onClick={close} disabled={!!busy}>Cancel</Button>
            </div>
            {createReview && (
              <div className="space-y-2" data-testid="create-review">
                <Stats items={[['Eligible physical instruments', createReview.instruments], ['Without a mapping profile', createReview.without_profile],
                  ['Deleted records excluded', createReview.summary.deleted_records], ['SOFT records excluded', createReview.summary.soft_records]]} />
                {createReview.review.length > 0 && (
                  <details className="text-xs"><summary className="cursor-pointer text-amber-600">{createReview.review.length} item(s) to review</summary>
                    <ul className="mt-1 ml-4 list-disc max-h-40 overflow-auto" style={muted}>{createReview.review.map((r, i) => <li key={i}><b>{r.tag}</b>: {r.issue}</li>)}</ul></details>)}
                <Button onClick={proceed} disabled={!!busy || createReview.instruments === 0}>Create Process DB</Button>
              </div>)}
          </div>
        </Card>
      )}

      {mode === 'upload' && (
        <Card title="Upload Existing Process DB" description="Restores a whole Process DB, with its process values, from an Excel workbook. No IODB is needed. This is not the upload of completed requisitions.">
          <div className="space-y-3">
            <label className="block text-sm" style={strong}>Process DB workbook (.xlsx or .xlsm)
              <input type="file" accept=".xlsx,.xlsm" className="block mt-1 text-sm" data-testid="upload-file"
                     onChange={(e) => { const f = e.target.files?.[0] || null; setWorkbook(f); setUpload(null); reviewWorkbook(f); }} />
            </label>
            {upload?.needs_sheet && (
              <label className="block text-sm" style={strong}>Several worksheets hold Process DB headings. Which one is the database?
                <select className={`${inputClass} block mt-1`} style={inputStyle} defaultValue="" onChange={(e) => e.target.value && reviewWorkbook(workbook, e.target.value)}>
                  <option value="">Choose a worksheet</option>{upload.sheets.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
              </label>)}
            {upload && !upload.needs_sheet && (
              <div className="space-y-3" data-testid="upload-review">
                <p className="text-sm" style={strong}>{upload.file} · worksheet {upload.sheet}</p>
                <Stats items={[['Instrument records', upload.counts.records], ['Unique instrument tags', upload.counts.instruments],
                  ['Repeated rows merged', upload.counts.identical_duplicates], ['Conflicting duplicate tags', upload.counts.conflicting_duplicates],
                  ['Recognised columns', upload.columns.recognised], ['Historical headings', upload.columns.historical.length],
                  ['Mandatory columns missing', upload.columns.missing_mandatory.length], ['Optional columns missing', upload.columns.missing_optional.length],
                  ['Unknown columns', upload.columns.unknown.length], ['Rows without a valid tag', upload.counts.untagged],
                  ['Populated process values', upload.counts.populated_values], ['Empty mapped values', upload.counts.empty_mapped_values],
                  ['Completeness', upload.coverage.percent == null ? '-' : `${upload.coverage.percent}%`],
                  ['Import errors', upload.errors.length], ['Import warnings', upload.warnings.length + upload.acknowledge.length]]} />
                {upload.errors.map((m) => <p key={m} className="text-sm text-red-500"><XCircle className="inline w-4 h-4 mr-1" />{m}</p>)}
                {[...upload.acknowledge, ...upload.warnings].map((m) => <p key={m} className="text-sm text-amber-600"><AlertTriangle className="inline w-4 h-4 mr-1" />{m}</p>)}
                {upload.columns.historical.map((h) => <p key={h.column} className="text-xs" style={muted}>Column {h.column} "{h.heading}" is read as "{h.read_as}".</p>)}
                {upload.columns.unknown.map((u) => (
                  <p key={u.column} className="text-xs" style={muted}>Unknown column {u.column} "{u.heading}": {u.filled_cells} filled cell(s)
                    {u.samples.length ? ` — e.g. ${u.samples.map((s) => `${s.tag}: ${s.value}`).join('; ')}` : ''}</p>))}
                {upload.columns.missing_optional.length > 0 && (
                  <details className="text-xs"><summary className="cursor-pointer underline">Missing optional columns (they start empty)</summary>
                    <p className="mt-1 max-h-32 overflow-auto" style={muted}>{upload.columns.missing_optional.join(', ')}</p></details>)}
                {upload.duplicates.map((d) => (
                  <details key={d.tag} className="text-xs" open><summary className="cursor-pointer text-red-500">{d.tag} on rows {d.rows.join(', ')} disagrees</summary>
                    <ul className="mt-1 ml-4 list-disc" style={muted}>{d.differs.map((x) => <li key={x.field}>{x.field}: {x.values.map((v) => (v ?? 'blank')).join(' | ')}</li>)}</ul></details>))}
                <details className="text-xs"><summary className="cursor-pointer underline">Instrument records ({upload.instrument_total})</summary>
                  <input className={`${inputClass} my-1`} style={inputStyle} placeholder="Search tag or instrument" value={search} onChange={(e) => setSearch(e.target.value)} />
                  <div className="overflow-auto max-h-56">
                    <table className="w-full text-xs min-w-[480px]">
                      <thead><tr style={muted}>{['Row', 'Tag number', 'Instrument name', 'Measuring type', 'Process values'].map((h) => <th key={h} className="text-left px-2 py-1">{h}</th>)}</tr></thead>
                      <tbody>{shownInstruments.map((i) => (
                        <tr key={i.tag} className="border-t" style={{ borderColor: 'var(--b1)', ...strong }}>
                          <td className="px-2 py-1">{i.row}</td><td className="px-2 py-1 font-mono">{i.tag}</td><td className="px-2 py-1">{i.name}</td><td className="px-2 py-1">{i.measuring}</td><td className="px-2 py-1">{i.values}</td></tr>))}</tbody>
                    </table>
                  </div>
                </details>
                {upload.acknowledge.length > 0 && upload.errors.length === 0 && (
                  <label className="flex gap-2 text-sm" style={strong}>
                    <input type="checkbox" checked={acknowledged} onChange={(e) => setAcknowledged(e.target.checked)} />
                    I have reviewed what will not be imported.
                  </label>)}
              </div>)}
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={close} disabled={!!busy}>Cancel</Button>
              {upload && !upload.needs_sheet && (
                <Button onClick={proceed} disabled={!!busy || upload.errors.length > 0 || (upload.acknowledge.length > 0 && !acknowledged)}>
                  <CheckCircle2 className="w-4 h-4" />Import Process DB</Button>)}
            </div>
          </div>
        </Card>
      )}

      {confirm === 'reset' && status.version !== undefined && (
        <Dialog title="Reset Master Process DB?" onCancel={() => { setConfirm(null); setBackup(null); }} actions={
          backup === null ? (<>
            <Button variant="secondary" onClick={() => setConfirm(null)} disabled={!!busy}>Cancel</Button>
            <Button variant="secondary" onClick={backupFirst} disabled={!!busy}><Download className="w-4 h-4" />Download &amp; Reset</Button>
            <Button variant="danger" onClick={() => doReset(status.version!)} loading={!!busy}><RotateCcw className="w-4 h-4" />Reset Database</Button>
          </>) : (<>
            <Button variant="secondary" onClick={() => { setConfirm(null); setBackup(null); }} disabled={!!busy}>Cancel</Button>
            <Button variant="danger" onClick={() => doReset(backup)} loading={!!busy}>I have the file – Reset Database</Button>
          </>)}>
          {backup === null ? (<>
            <p>This action will clear the currently active Master Process DB and its associated working consolidation data. You can create a new Process DB using an IODB or upload an existing Process DB workbook to resume previous engineering work.</p>
            <p>Please download the current Master Process DB before resetting if you wish to retain a copy.</p>
          </>) : <p>The download of the current Master Process DB (version {backup}) was started. iEZ cannot see whether your browser saved it: check the file before you reset.</p>}
        </Dialog>
      )}

      {confirm === 'replace' && reviewed?.active && (
        <Dialog title="Replace Existing Master Process DB?" onCancel={() => { setConfirm(null); setBackup(null); }} actions={
          backup === null ? (<>
            <Button variant="secondary" onClick={close} disabled={!!busy}>Cancel</Button>
            <Button variant="secondary" onClick={backupFirst} disabled={!!busy}><Download className="w-4 h-4" />Download Current DB &amp; Replace</Button>
            <Button variant="danger" onClick={() => activate(true)} loading={!!busy}>Replace Database</Button>
          </>) : (<>
            <Button variant="secondary" onClick={close} disabled={!!busy}>Cancel</Button>
            <Button variant="danger" onClick={() => activate(true, backup)} loading={!!busy}>I have the file – Replace Database</Button>
          </>)}>
          {backup === null ? (<>
            <p>A Master Process DB is already active. Continuing will replace the current active database with the newly initialized or uploaded Process DB. Download the current database before proceeding if you wish to retain a copy.</p>
            <p style={muted}>Current: {reviewed.active.instruments} instruments, {reviewed.active.with_data} with process data ({reviewed.active.source_filename || 'no source filename'}).</p>
          </>) : <p>The download of the current Master Process DB (version {backup}) was started. iEZ cannot see whether your browser saved it: check the file before you replace the database.</p>}
        </Dialog>
      )}
    </div>
  );
}

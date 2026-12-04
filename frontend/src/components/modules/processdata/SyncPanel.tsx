/** Initialise or synchronise the project's Master Process DB from the IODB: always reviewed first. */
import { useEffect, useState } from 'react';
import { CheckCircle2, RefreshCw } from 'lucide-react';
import api from '@/services/api';
import Card from '../../ui/Card';
import Button from '../../ui/Button';
import Alert from '../../ui/Alert';
import { Stats, errorText, muted, strong, type MasterStatus } from './shared';

interface Preview {
  initialisation: boolean; base_version: number; iodb_sha256: string; differs: boolean; same_iodb: boolean; template_changed: boolean;
  removed_template_columns_with_data: string[];
  counts: { new: number; returning: number; unchanged: number; revised: number; classification_changed: number; removed: number; total: number };
  new: string[]; returning: string[]; revised: { tag: string; changes: { field: string; from: string; to: string }[] }[];
  classification_changed: { tag: string; from: string; to: string; has_data: boolean }[]; removed: { tag: string; reason: string; has_data: boolean }[];
}

export default function SyncPanel({ file, project, status, onSynced }: {
  file: File | null; project: string; status: MasterStatus | null; onSynced: () => void;
}) {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState('');
  useEffect(() => { setPreview(null); setError(''); setDone(''); }, [file, project]);

  const run = async (apply: boolean) => {
    if (!file) return;
    setBusy(true); setError(''); setDone('');
    try {
      const form = new FormData();
      form.append('iodb_file', file);
      if (apply && preview) { form.append('base_version', String(preview.base_version)); form.append('iodb_sha256', preview.iodb_sha256); }
      const r = await api.post(`/process-db/projects/${project}/sync${apply ? '' : '/preview'}`, form, { headers: { 'Content-Type': 'multipart/form-data' } });
      if (apply) { setPreview(null); setDone(r.data.message); onSynced(); } else setPreview(r.data);
    } catch (e: any) { setError(errorText(e, 'The Master Process DB could not be synchronised.')); if (e?.response?.status === 409) setPreview(null); }
    finally { setBusy(false); }
  };
  const list = (title: string, rows: string[]) => rows.length > 0 && (
    <details className="text-xs"><summary className="cursor-pointer underline">{title}</summary>
      <ul className="mt-1 ml-4 list-disc max-h-40 overflow-auto" style={muted}>{rows.map((r) => <li key={r}>{r}</li>)}</ul></details>);

  return (
    <Card title={status?.initialised ? 'Synchronise with a revised IODB' : 'Initialise the Master Process DB'}
          description="The IODB is the only source of columns A–N. Synchronising keeps the collected process data; for an empty database use Create New Process DB above.">
      <div className="space-y-3">
        {error && <Alert variant="error" onClose={() => setError('')}>{error}</Alert>}
        {done && <p className="text-sm text-green-600"><CheckCircle2 className="inline w-4 h-4 mr-1" />{done}</p>}
        {!project && <p className="text-sm text-amber-600">Select a project first.</p>}
        {!file && <p className="text-sm" style={muted}>Choose the project's IODB above.</p>}
        <Button variant="secondary" onClick={() => run(false)} disabled={!file || !project} loading={busy && !preview}>
          <RefreshCw className="w-4 h-4" />Review IODB changes
        </Button>
        {preview && (
          <div className="space-y-3" data-testid="sync-preview">
            <Stats items={[['Physical instruments', preview.counts.total], ['New', preview.counts.new], ['Unchanged', preview.counts.unchanged],
              ['Revised details', preview.counts.revised], ['Type changed', preview.counts.classification_changed],
              ['Deleted or removed', preview.counts.removed], ['Returning', preview.counts.returning]]} />
            {list('New instruments', preview.initialisation ? [] : preview.new)}
            {list('Revised details', preview.revised.map((r) => `${r.tag}: ${r.changes.map((c) => `${c.field} "${c.from}" → "${c.to}"`).join(', ')}`))}
            {list('Classification changes', preview.classification_changed.map((r) => `${r.tag}: ${r.from} → ${r.to}${r.has_data ? ' (has process data: review)' : ''}`))}
            {list('Deleted or removed (kept outside the current DB)', preview.removed.map((r) => `${r.tag}: ${r.reason}${r.has_data ? ' (process data is kept)' : ''}`))}
            {preview.removed_template_columns_with_data.length > 0 && <p className="text-sm text-amber-600">The template no longer has these columns that hold data (kept, not exported): {preview.removed_template_columns_with_data.join(', ')}</p>}
            {preview.differs || !preview.same_iodb
              ? <Button onClick={() => run(true)} loading={busy}>{preview.initialisation ? 'Initialise Master Process DB' : 'Apply synchronisation'}</Button>
              : <p className="text-sm" style={strong}>The Master Process DB is already up to date with this IODB.</p>}
          </div>
        )}
      </div>
    </Card>
  );
}

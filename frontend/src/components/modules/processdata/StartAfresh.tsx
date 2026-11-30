/** Start the Master Process DB afresh: the current one is removed for good and rebuilt from the chosen IODB. */
import { useEffect, useState } from 'react';
import { CheckCircle2, Download, Trash2 } from 'lucide-react';
import api from '@/services/api';
import Card from '../../ui/Card';
import Button from '../../ui/Button';
import Alert from '../../ui/Alert';
import { downloadFile, errorText, inputClass, inputStyle, muted, strong, type MasterStatus } from './shared';

export default function StartAfresh({ file, project, status, onDone }: {
  file: File | null; project: string; status: MasterStatus | null; onDone: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState('');
  useEffect(() => { setOpen(false); setTyped(''); setError(''); setDone(''); }, [project]);
  useEffect(() => { setOpen(false); setTyped(''); setError(''); }, [file, status?.version]);

  if (!project || !status?.initialised) return null;

  const download = async () => {
    setError('');
    try { await downloadFile('get', `/process-db/projects/${project}/master/download`); }
    catch (e: any) { setError(errorText(e, 'Download failed.')); }
  };
  const rebuild = async () => {
    if (!file) return;
    setBusy(true); setError(''); setDone('');
    try {
      const form = new FormData();
      form.append('iodb_file', file);
      form.append('base_version', String(status.version));
      form.append('confirm', typed);
      const r = await api.post(`/process-db/projects/${project}/rebuild`, form, { headers: { 'Content-Type': 'multipart/form-data' } });
      setDone(r.data.message); setOpen(false); setTyped(''); onDone();
    } catch (e: any) { setError(errorText(e, 'The Master Process DB could not be rebuilt. Nothing was removed.')); }
    finally { setBusy(false); }
  };

  return (
    <Card title="Start afresh"
          description="Removes this project's Master Process DB with all its process data, then builds a new one from the IODB chosen above.">
      <div className="space-y-3">
        {error && <Alert variant="error" onClose={() => setError('')}>{error}</Alert>}
        {done && <p className="text-sm text-green-600" data-testid="afresh-done"><CheckCircle2 className="inline w-4 h-4 mr-1" />{done}</p>}
        {!file && <p className="text-sm" style={muted}>Choose the new IODB above.</p>}
        {!open && (
          <Button variant="secondary" onClick={() => { setOpen(true); setDone(''); }} disabled={!file}>
            <Trash2 className="w-4 h-4" />Start the master afresh
          </Button>)}
        {open && file && (
          <div className="rounded-lg border p-3 space-y-3" style={{ borderColor: '#dc2626' }} data-testid="afresh-confirm">
            <p className="text-sm font-semibold text-red-600">This cannot be undone.</p>
            <ul className="text-sm list-disc ml-5" style={strong}>
              <li>Removed: {status.instruments} instruments, the process data of {status.with_data} of them, and the consolidation history of project {project}.</li>
              <li>Built again from: <b>{file.name}</b>. Process data starts empty.</li>
              {status.iodb_filename && <li>The current master was built from {status.iodb_filename}.</li>}
            </ul>
            <Button variant="secondary" size="sm" onClick={download}><Download className="w-4 h-4" />Download the current master first</Button>
            <label className="block text-sm" style={strong}>
              Type the project ID <b className="font-mono">{project}</b> to confirm
              <input className={`${inputClass} block mt-1`} style={inputStyle} value={typed} onChange={(e) => setTyped(e.target.value)}
                     aria-label="Project ID to confirm" autoComplete="off" />
            </label>
            <div className="flex flex-wrap gap-2">
              <Button onClick={rebuild} loading={busy} disabled={typed.trim() !== project}>Remove and build afresh</Button>
              <Button variant="secondary" onClick={() => { setOpen(false); setTyped(''); }} disabled={busy}>Cancel</Button>
            </div>
          </div>)}
      </div>
    </Card>
  );
}

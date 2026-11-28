/** Requisition Generator: instrument types -> tags -> columns -> a PROCESS_DB workbook for the Process Engineering team. */
import { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, CheckCircle2, Download } from 'lucide-react';
import Card from '../../ui/Card';
import Button from '../../ui/Button';
import Alert from '../../ui/Alert';
import { Stats, downloadFile, errorText, inputClass, inputStyle, muted, strong, type Analysis, type MasterStatus, type TemplateInfo } from './shared';

export default function RequisitionTab({ file, analysis, template, project, status }: {
  file: File | null; analysis: Analysis | null; template: TemplateInfo | null; project: string; status: MasterStatus | null;
}) {
  const [all, setAll] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [removed, setRemoved] = useState<Set<string>>(new Set());          // tags the user unticked
  const [extra, setExtra] = useState<string[]>([]);
  const [typeSearch, setTypeSearch] = useState('');
  const [tagSearch, setTagSearch] = useState('');
  const [extraSearch, setExtraSearch] = useState('');
  const [existing, setExisting] = useState(false);
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState<string[]>([]);

  // a new IODB (or its analysis) starts the selection again; another project cannot reuse "existing data"
  useEffect(() => { setAll(false); setPicked([]); setRemoved(new Set()); setExtra([]); setAck(false); setError(''); setDone([]); }, [analysis?.sha256]);
  useEffect(() => { setExisting(false); }, [project]);
  useEffect(() => { setRemoved(new Set()); setAck(false); }, [all, picked.join('|')]); // eslint-disable-line react-hooks/exhaustive-deps

  const chosen = useMemo(() => (analysis?.profiles || []).filter((p) => picked.includes(p.key)), [analysis, picked]);
  const tags = useMemo(() => chosen.flatMap((p) => p.tags), [chosen]);
  const selected = useMemo(() => tags.filter((t) => !removed.has(t)), [tags, removed]);
  const mapped = useMemo(() => {
    const set = new Set(chosen.flatMap((p) => p.fields));
    return (template?.process || []).filter((h) => set.has(h));
  }, [chosen, template]);
  const provisional = (all ? analysis?.profiles || [] : chosen).filter((p) => p.provisional);
  if (!analysis || !template) {
    return <Card><p className="text-sm" style={muted}>Choose the IODB above and press <b>Analyse IODB</b> to start a requisition.</p></Card>;
  }
  const s = analysis.summary;
  const additional = extra.filter((h) => !mapped.includes(h));
  const processCount = all ? template.process.length : mapped.length + additional.length;
  const instruments = all ? s.eligible_instruments : selected.length;
  const ready = instruments > 0 && (all || picked.length > 0) && (!provisional.length || ack);

  const generate = async () => {
    if (!file) return;
    setBusy(true); setError('');
    try {
      const form = new FormData();
      form.append('iodb_file', file);
      form.append('selection', JSON.stringify({ all, profiles: all ? [] : picked, tags: all || removed.size === 0 ? null : selected,
        additional: all ? [] : additional, include_existing: existing, acknowledge_provisional: ack }));
      form.append('project_id', project);
      const { name, info } = await downloadFile('post', '/process-db/requisition', form);
      setDone((d) => [`${name} — ${info?.instruments} instrument(s), ${info?.columns} columns${info?.existing_values ? `, ${info.existing_values} existing value(s) included` : ''}`, ...d]);
    } catch (e: any) { setError(errorText(e, 'The requisition could not be generated.')); }
    finally { setBusy(false); }
  };

  const types = analysis.profiles.filter((p) => p.label.toLowerCase().includes(typeSearch.toLowerCase()));
  const shownTags = tags.filter((t) => t.toLowerCase().includes(tagSearch.toLowerCase()));
  const toggleTag = (t: string) => setRemoved((r) => { const n = new Set(r); if (n.has(t)) n.delete(t); else n.add(t); return n; });

  return (
    <div className="space-y-4">
      {error && <Alert variant="error" title="Requisition" onClose={() => setError('')}>{error}</Alert>}

      <Card title="Step 2 — Select instrument type">
        <label className="flex items-center gap-2 text-sm font-semibold mb-3" style={strong}>
          <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />
          Select All Instrument Types <span className="font-normal" style={muted}>— all {s.eligible_instruments} instruments with all {template.column_count} master columns</span>
        </label>
        {!all && (
          <>
            <input className={`${inputClass} w-full max-w-sm mb-2`} style={inputStyle} placeholder="Search instrument types" value={typeSearch} onChange={(e) => setTypeSearch(e.target.value)} />
            <div className="grid grid-cols-1 md:grid-cols-2 gap-x-6" data-testid="profile-list">
              {types.map((p) => (
                <label key={p.key} className="flex items-start gap-2 py-1 text-sm" style={strong}>
                  <input type="checkbox" className="mt-1" checked={picked.includes(p.key)} aria-label={p.label}
                         onChange={(e) => setPicked((x) => (e.target.checked ? [...x, p.key] : x.filter((k) => k !== p.key)))} />
                  <span className="flex-1">{p.label}
                    <span className="block text-xs" style={muted}>IODB: {p.iodb_types.join('; ')}</span>
                    {p.provisional && <span className="block text-xs text-amber-600">Provisional mapping — engineering review required</span>}
                  </span>
                  <span className="font-mono">{p.count}</span>
                </label>))}
            </div>
          </>
        )}
        {analysis.unsupported.length > 0 && (
          <details className="mt-3 text-xs">
            <summary className="cursor-pointer text-amber-600">{s.without_profile} instrument(s) have no mapping profile (included only with Select All)</summary>
            <ul className="mt-1 ml-4 list-disc max-h-40 overflow-auto" style={muted}>
              {analysis.unsupported.map((u) => <li key={u.type + u.reason}><b>{u.type}</b> ({u.count}) — {u.reason}</li>)}
            </ul>
          </details>
        )}
      </Card>

      {!all && picked.length > 0 && (
        <Card title="Step 3 — Select tags">
          <div className="flex flex-wrap items-center gap-3 mb-2">
            <input className={`${inputClass} flex-1 min-w-[14rem]`} style={inputStyle} placeholder="Search tags" value={tagSearch} onChange={(e) => setTagSearch(e.target.value)} />
            <button type="button" className="text-sm underline" onClick={() => setRemoved(new Set())}>Select all eligible tags</button>
            <button type="button" className="text-sm underline" onClick={() => setRemoved(new Set(tags))}>Clear selection</button>
            <span className="text-sm" style={muted} data-testid="tag-count">{selected.length} of {tags.length} selected</span>
          </div>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-x-4 max-h-56 overflow-auto">
            {shownTags.map((t) => (
              <label key={t} className="flex items-center gap-2 text-xs font-mono py-0.5" style={strong}>
                <input type="checkbox" checked={!removed.has(t)} onChange={() => toggleTag(t)} />{t}
              </label>))}
            {shownTags.length === 0 && <p className="text-sm" style={muted}>No eligible tag matches the search.</p>}
          </div>
        </Card>
      )}

      {(all || picked.length > 0) && (
        <Card title="Step 4 — Process parameter preview">
          <p className="text-sm" style={strong} data-testid="column-count">Standard columns: {template.standard.length} · {all ? 'All' : 'Mapped'} process columns: {all ? processCount : mapped.length}{!all && additional.length > 0 && ` · Additional: ${additional.length}`}</p>
          <details className="text-xs mt-1">
            <summary className="cursor-pointer underline">View selected columns</summary>
            <p className="mt-1" style={muted}>{[...template.standard, ...(all ? template.process : template.process.filter((h) => mapped.includes(h) || additional.includes(h)))].join(' · ')}</p>
          </details>
          {!all && (
            <details className="text-xs mt-2">
              <summary className="cursor-pointer underline">Select additional parameters ({additional.length} selected)</summary>
              <input className={`${inputClass} mt-2 w-full max-w-sm`} style={inputStyle} placeholder="Search master columns" value={extraSearch} onChange={(e) => setExtraSearch(e.target.value)} />
              <div className="grid grid-cols-1 md:grid-cols-3 gap-x-4 max-h-48 overflow-auto mt-2">
                {template.process.filter((h) => !mapped.includes(h) && h.toLowerCase().includes(extraSearch.toLowerCase())).map((h) => (
                  <label key={h} className="flex items-center gap-2 py-0.5" style={strong}>
                    <input type="checkbox" checked={extra.includes(h)} onChange={(e) => setExtra((x) => (e.target.checked ? [...x, h] : x.filter((y) => y !== h)))} />{h}
                  </label>))}
              </div>
            </details>
          )}
          <label className="flex items-center gap-2 text-sm mt-3" style={status?.initialised ? strong : muted}>
            <input type="checkbox" checked={existing} disabled={!status?.initialised} onChange={(e) => setExisting(e.target.checked)} />
            Include existing collected process data
            {!status?.initialised && <span className="text-xs">(needs a project with a Master Process DB)</span>}
          </label>
        </Card>
      )}

      <Card title="Step 5 — Generate">
        {provisional.length > 0 && (
          <label className="flex items-start gap-2 text-sm mb-3 text-amber-600">
            <input type="checkbox" className="mt-1" checked={ack} onChange={(e) => setAck(e.target.checked)} data-testid="ack" />
            <span><AlertTriangle className="inline w-4 h-4 mr-1" />I understand that these column mappings are provisional and need engineering review: {provisional.map((p) => p.label).join(', ')}.</span>
          </label>
        )}
        <Button onClick={generate} disabled={!ready || !file} loading={busy} fullWidth>
          <Download className="w-4 h-4" />Generate Process Data Requisition{instruments > 0 && (all || picked.length > 0) ? ` (${instruments} instruments)` : ''}
        </Button>
        {done.map((d) => <p key={d} className="text-sm mt-2 text-green-600"><CheckCircle2 className="inline w-4 h-4 mr-1" />{d}</p>)}
      </Card>

      <Stats items={[['Standard columns', template.standard.length], ['Process columns', all || picked.length ? processCount : '-'],
        ['Instruments selected', all || picked.length ? instruments : '-'], ['Template', `${template.name} (${template.version.slice(0, 8)})`]]} />
    </div>
  );
}

/** Requisition Generator: instrument types -> tags -> columns -> a PROCESS_DB workbook for the Process Engineering team. */
import { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, CheckCircle2, Download } from 'lucide-react';
import Card from '../../ui/Card';
import Button from '../../ui/Button';
import Alert from '../../ui/Alert';
import Collapsible from './Collapsible';
import ColumnChecklist from './ColumnChecklist';
import { Stats, downloadFile, errorText, inputClass, inputStyle, muted, strong, type Analysis, type MasterStatus, type TemplateInfo } from './shared';

type Output = 'combined' | 'separate' | 'both';
const accent = { color: 'var(--em)' };

export default function RequisitionTab({ file, analysis, template, project, status }: {
  file: File | null; analysis: Analysis | null; template: TemplateInfo | null; project: string; status: MasterStatus | null;
}) {
  const [all, setAll] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [removed, setRemoved] = useState<Set<string>>(new Set());          // tags the user unticked
  const [extra, setExtra] = useState<string[]>([]);
  const [excluded, setExcluded] = useState<string[]>([]);                  // mapped columns the user unticked
  const [output, setOutput] = useState<Output>('combined');
  const [columnSearch, setColumnSearch] = useState('');
  const [typeSearch, setTypeSearch] = useState('');
  const [tagSearch, setTagSearch] = useState('');
  const [existing, setExisting] = useState(false);
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState<string[]>([]);

  // a new IODB (or its analysis) starts the selection again; another project cannot reuse "existing data"
  useEffect(() => { setAll(false); setPicked([]); setRemoved(new Set()); setExtra([]); setExcluded([]); setOutput('combined'); setAck(false); setError(''); setDone([]); }, [analysis?.sha256]);
  useEffect(() => { setExisting(false); }, [project]);
  useEffect(() => { setRemoved(new Set()); setExcluded([]); setAck(false); }, [all, picked.join('|')]); // eslint-disable-line react-hooks/exhaustive-deps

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
  const included = mapped.filter((h) => !excluded.includes(h));
  const processCount = all ? template.process.length : included.length + additional.length;
  const shownColumns = all ? template.process : mapped;
  // separate files are offered when more than one instrument type is selected
  const multiple = all || picked.length > 1;
  const mode: Output = multiple ? output : 'combined';
  const typeFiles = all ? analysis.profiles.length + (s.without_profile > 0 ? 1 : 0)
    : chosen.filter((p) => p.tags.some((t) => !removed.has(t))).length;
  const instruments = all ? s.eligible_instruments : selected.length;
  const ready = instruments > 0 && (all || picked.length > 0) && (!provisional.length || ack);

  const generate = async () => {
    if (!file) return;
    setBusy(true); setError('');
    try {
      const form = new FormData();
      form.append('iodb_file', file);
      form.append('selection', JSON.stringify({ all, profiles: all ? [] : picked, tags: all || removed.size === 0 ? null : selected,
        additional: all ? [] : additional, excluded: all ? [] : excluded.filter((h) => mapped.includes(h)), output: mode,
        include_existing: existing, acknowledge_provisional: ack }));
      form.append('project_id', project);
      const { name, info } = await downloadFile('post', '/process-db/requisition', form);
      setDone((d) => [`${name} — ${info?.instruments} instrument(s), ${info?.files > 1 || mode !== 'combined' ? `${info?.files} Excel file(s)` : `${info?.columns} columns`}${info?.existing_values ? `, ${info.existing_values} existing value(s) included` : ''}`, ...d]);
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
          <p className="text-sm mb-3" style={strong} data-testid="column-count">Standard columns: {template.standard.length} · {all ? 'All' : 'Mapped'} process columns: {all ? processCount : mapped.length}{!all && excluded.length > 0 && ` · Left out: ${mapped.length - included.length}`}{!all && additional.length > 0 && ` · Additional: ${additional.length}`}</p>
          <Collapsible title="View selected columns" badge={`${template.standard.length + processCount} columns`}>
            <ColumnChecklist title="Standard columns — always included" headings={template.standard} checked={() => true} locked />
            <div className="flex flex-wrap items-center gap-4 mt-4 mb-2">
              <p className="text-sm font-semibold" style={strong}>{all ? 'Process columns — Select All includes every one' : 'Mapped process columns — untick to leave a column out'}</p>
              {!all && <>
                <button type="button" className="text-sm font-medium" style={accent} onClick={() => setExcluded([])}>Tick all</button>
                <button type="button" className="text-sm font-medium" style={accent} onClick={() => setExcluded(mapped)}>Untick all</button>
              </>}
            </div>
            <ColumnChecklist headings={shownColumns} groups={template.groups} locked={all} checked={(h) => all || !excluded.includes(h)}
                             onToggle={(h) => setExcluded((x) => (x.includes(h) ? x.filter((y) => y !== h) : [...x, h]))} />
          </Collapsible>
          {!all && (
            <Collapsible title="Select additional parameters" badge={`${additional.length} selected`}>
              <input className={`${inputClass} w-full max-w-sm mb-3`} style={inputStyle} placeholder="Search master columns" value={columnSearch} onChange={(e) => setColumnSearch(e.target.value)} />
              <ColumnChecklist headings={template.process.filter((h) => !mapped.includes(h) && h.toLowerCase().includes(columnSearch.toLowerCase()))}
                               groups={template.groups} checked={(h) => extra.includes(h)}
                               onToggle={(h) => setExtra((x) => (x.includes(h) ? x.filter((y) => y !== h) : [...x, h]))} />
            </Collapsible>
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
        {multiple && (
          <fieldset className="mb-4" data-testid="output-mode">
            <legend className="text-sm font-semibold mb-2" style={strong}>Output files</legend>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              {([['combined', 'Combined', 'One Excel file holding all selected instruments'],
                 ['separate', 'Separate', `One Excel file for each instrument type (${typeFiles}), in a ZIP`],
                 ['both', 'Combined and separate', `The combined file and the ${typeFiles} separate files, in a ZIP`]] as const).map(([value, label, hint]) => (
                <label key={value} className="flex items-start gap-2 rounded-xl px-3 py-2.5 cursor-pointer"
                       style={{ border: `1px solid ${output === value ? 'var(--em)' : 'var(--b2)'}`, background: output === value ? 'var(--em-dim)' : 'var(--s1)' }}>
                  <input type="radio" name="pdb-output" className="mt-1" aria-label={label} checked={output === value} onChange={() => setOutput(value)} />
                  <span><span className="block text-sm font-semibold" style={strong}>{label}</span>
                    <span className="block text-xs" style={muted}>{hint}</span></span>
                </label>))}
            </div>
          </fieldset>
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

/**
 * TemplateCoverSheet - "Use Uploaded Excel Coversheet Template" workflow of the Coversheet Generator.
 *
 *   MDL          -> WHAT document(s) to generate   (number + description, resolved server-side)
 *   Template     -> HOW the coversheet looks       (layout, logos, merges, formulas, print setup)
 *   User input   -> revision, date, prepared / checked / approved by
 *
 * The template File stays in the browser and is sent with each request; the confirmed field mapping is kept in
 * sessionStorage only (it disappears with the browser session). Nothing is written to a template cell that has
 * not been confirmed here.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Download, Eye, FileUp, Loader2, Search, AlertTriangle } from 'lucide-react';
import api from '@/services/api';
import { getCurrentProject, subscribeProject } from '@/services/projectContext';
import Alert from '../../ui/Alert';
import Button from '../../ui/Button';
import type { MdlRecord } from './MdlSelector';
import VisualCellMapper from './VisualCellMapper';
import type { CustomMapping } from './CustomMappingList';
import { applySavedCustom, applySavedFields, useMappingConfig, type Loaded } from './useMappingConfig';

type Confidence = 'high' | 'medium' | 'none';
interface Target { cell: string; mode: string; current?: string; confirmed: boolean; label?: string; where?: string; note?: string; optional?: boolean }
interface Part { cell: string; label?: string; current?: string; confirmed: boolean }
interface FieldMap {
  label: string; required: boolean; confidence: Confidence; reason: string; needs_review: boolean;
  targets: Target[]; parts?: Record<string, Part>; skipped?: boolean;
}
interface Analysis {
  sheet: string; sheets: string[]; dimensions: string; merged_ranges: number; images: number; print_area: string;
  orientation: string; protected: boolean; formulas: number; fields: Record<string, FieldMap>;
  table: { header_row: number; direction: string } | null;
}
interface ModelCell {
  r: number; c: number; rs: number; cs: number; t: string; bg: string | null; h: string; v: string; w: boolean; rot: number;
  b: Record<string, [string, string]>; f: { n: string; s: number; b: boolean; i: boolean; u: boolean; c: string };
}
export interface Model {
  width: number; height: number; xs: number[]; ys: number[]; cells: ModelCell[];
  images: { x: number; y: number; w: number; h: number; mime: string; b64: string }[]; orientation: string;
}

const FIELD_ORDER = ['document_number', 'document_description', 'revision', 'date', 'prepared_by', 'checked_by', 'approved_by'];
const MAP_KEY = 'iez_cs_template_mapping';
const errText = (e: any, fallback: string) => {
  const d = e?.response?.data?.detail;
  if (typeof d === 'string') return d;
  return fallback;
};
const blobError = async (e: any, fallback: string) => {
  try {
    const d = e?.response?.data;
    if (d instanceof Blob) return JSON.parse(await d.text())?.detail || fallback;
  } catch { /* fall through */ }
  return errText(e, fallback);
};
const sigOf = (f: File) => `${f.name}|${f.size}|${f.lastModified}`;
const todayIso = () => new Date().toISOString().slice(0, 10);

/** The cells and pictures of a layout model, in the model's own pixel coordinates. */
export function SheetCells({ model }: { model: Model }) {
  const edge = (s: [string, string] | undefined) => s ? `${/medium|thick|double/.test(s[0]) ? 2 : 1}px ${s[0] === 'dashed' || s[0] === 'mediumDashed' ? 'dashed' : s[0] === 'dotted' ? 'dotted' : 'solid'} ${s[1]}` : undefined;
  return (<>
    {model.cells.map((c, i) => {
      const x = model.xs[c.c], y = model.ys[c.r];
      const w = model.xs[Math.min(c.c + c.cs, model.xs.length - 1)] - x, h = model.ys[Math.min(c.r + c.rs, model.ys.length - 1)] - y;
      if (w <= 0 || h <= 0) return null;                       // hidden row or column
      return (
        <div key={i} style={{
          position: 'absolute', left: x, top: y, width: w, height: h, boxSizing: 'border-box', overflow: 'hidden',
          background: c.bg || undefined, borderLeft: edge(c.b.l), borderRight: edge(c.b.r), borderTop: edge(c.b.t), borderBottom: edge(c.b.b),
          display: 'flex', padding: '0 3px',
          alignItems: c.v === 'center' || c.v === 'centre' ? 'center' : c.v === 'top' ? 'flex-start' : 'flex-end',
          justifyContent: c.h === 'center' || c.h === 'centerContinuous' ? 'center' : c.h === 'right' ? 'flex-end' : 'flex-start',
          textAlign: c.h === 'center' ? 'center' : c.h === 'right' ? 'right' : 'left',
          fontFamily: `${c.f.n}, Arial, sans-serif`, fontSize: c.f.s * 1.333, fontWeight: c.f.b ? 700 : 400, fontStyle: c.f.i ? 'italic' : 'normal',
          textDecoration: c.f.u ? 'underline' : undefined, color: c.f.c, whiteSpace: c.w || c.t.includes('\n') ? 'pre-wrap' : 'pre', lineHeight: 1.15,
        }}>{c.t}</div>
      );
    })}
    {model.images.map((im, i) => (
      <img key={i} src={`data:${im.mime};base64,${im.b64}`} alt="" style={{ position: 'absolute', left: im.x, top: im.y, width: im.w, height: im.h }} />
    ))}
  </>);
}

/** Draws the layout model the server built from the generated workbook (the same model the fallback PDF uses). */
export function ModelPreview({ model }: { model: Model }) {
  const wrap = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(1);
  useEffect(() => {
    const fit = () => { if (wrap.current) setScale(Math.min(1, (wrap.current.clientWidth - 2) / model.width)); };
    fit(); window.addEventListener('resize', fit); return () => window.removeEventListener('resize', fit);
  }, [model.width]);
  return (
    <div ref={wrap} className="w-full overflow-hidden rounded-lg" style={{ background: '#e5e7eb', padding: 1 }}>
      <div style={{ width: model.width * scale, height: model.height * scale, position: 'relative', background: '#fff', margin: '0 auto' }}>
        <div style={{ width: model.width, height: model.height, transform: `scale(${scale})`, transformOrigin: 'top left', position: 'absolute' }}>
          <SheetCells model={model} />
        </div>
      </div>
    </div>
  );
}

interface Props {
  mdlActive: boolean;
  /** changes when the MDL is replaced (or documents are added to it): earlier results and picks are discarded */
  mdlKey?: string;
}

export default function TemplateCoverSheet({ mdlActive, mdlKey = '' }: Props) {
  const [projectId, setProjectId] = useState(getCurrentProject());
  const [file, setFile] = useState<File | null>(null);
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [query, setQuery] = useState('');
  const [results, setResults] = useState<MdlRecord[]>([]);
  const [searching, setSearching] = useState(false);
  const [picked, setPicked] = useState<Record<string, MdlRecord>>({});

  const [vals, setVals] = useState({ revision: '', date: todayIso(), prepared_by: '', checked_by: '', approved_by: '' });
  const [formats, setFormats] = useState({ xlsx: true, pdf: true });
  const [clearHistory, setClearHistory] = useState(true);

  const [preview, setPreview] = useState<{ model: Model; extra: { sheet: string; model: Model }[]; warnings: string[]; doc: string } | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [previewDoc, setPreviewDoc] = useState('');
  const [generating, setGenerating] = useState(false);
  const [done, setDone] = useState<{ filename: string; kind: string; files: string[]; warnings: string[]; engine: string | null; message: string } | null>(null);
  const [mappingIssues, setMappingIssues] = useState<string[]>([]);
  const [custom, setCustom] = useState<CustomMapping[]>([]);
  const fromSession = useRef(false);                        // the browser session holds a newer mapping than the saved one
  const mapperRef = useRef<HTMLDivElement>(null);
  const documentsRef = useRef<HTMLDivElement>(null);
  const outputRef = useRef<HTMLDivElement>(null);

  useEffect(() => subscribeProject(setProjectId), []);
  const pickedList = useMemo(() => Object.values(picked), [picked]);

  // ── template upload + analysis ──
  const analyze = useCallback(async (f: File, sheet?: string, useSession = true) => {
    setAnalyzing(true); setError(null); setPreview(null); setDone(null);
    try {
      const fd = new FormData(); fd.append('file', f); if (sheet) fd.append('sheet', sheet);
      const r = await api.post<Analysis>('/coversheet/template/analyze', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
      let a = r.data;
      fromSession.current = false;
      try {                                                      // confirmed mapping of this browser session
        const saved = JSON.parse(sessionStorage.getItem(MAP_KEY) || 'null');
        if (useSession && saved && saved.sig === sigOf(f) && saved.sheet === a.sheet && (saved.project || '') === getCurrentProject()) {
          a = { ...a, fields: saved.fields };
          setCustom(saved.custom || []);
          fromSession.current = true;
        }
      } catch { /* optional */ }
      setAnalysis(a);
      return a;
    } catch (e: any) { setAnalysis(null); setError(errText(e, 'The template could not be analysed.')); return null; }
    finally { setAnalyzing(false); }
  }, []);

  const onFile = (f: File | null) => { setFile(f); setAnalysis(null); setCustom([]); if (f) analyze(f); };

  const remember = (a: Analysis, next: CustomMapping[]) => {
    if (!file) return;
    try { sessionStorage.setItem(MAP_KEY, JSON.stringify({ sig: sigOf(file), project: getCurrentProject(), sheet: a.sheet, fields: a.fields, custom: next })); } catch { /* optional */ }
  };
  const updateFields = (next: Record<string, FieldMap>) => {
    if (!analysis || !file) return;
    const a = { ...analysis, fields: next };
    setAnalysis(a); setPreview(null); setDone(null); remember(a, custom);
  };
  const updateCustom = (next: CustomMapping[]) => {
    setCustom(next); setPreview(null); setDone(null);
    if (analysis) remember(analysis, next);
  };

  // the mapping saved for this project and template
  const restore = async (c: Loaded) => {
    if (!file || !analysis) return;
    const a = c.sheet && c.sheet !== analysis.sheet && analysis.sheets.includes(c.sheet) ? await analyze(file, c.sheet, false) : analysis;
    if (!a) return;
    const check = c.match !== 'file';
    setAnalysis({ ...a, fields: applySavedFields(a.fields, c.fields, check) });
    setCustom(applySavedCustom(c.custom, check));
    setVals(v => ({ ...v, ...Object.fromEntries(Object.entries(c.values || {}).filter(([k, x]) => k in v && x)) }));
    setPreview(null); setDone(null);
  };
  const switched = () => {
    setCustom([]); setVals({ revision: '', date: todayIso(), prepared_by: '', checked_by: '', approved_by: '' });
    if (file) { const sheet = analysis?.sheet; setAnalysis(null); analyze(file, sheet, false); }
  };
  const config = useMappingConfig('template', file, !!analysis, restore, switched, () => fromSession.current);
  /** the automatic mapping of this template again; the mapper decides what to apply */
  const reanalyse = async () => {
    if (!file || !analysis) return null;
    try {
      const fd = new FormData(); fd.append('file', file); fd.append('sheet', analysis.sheet);
      const r = await api.post<Analysis>('/coversheet/template/analyze', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
      return r.data.fields;
    } catch (e: any) { setError(errText(e, 'The template could not be analysed.')); return null; }
  };

  // ── MDL search / multi-select ──
  useEffect(() => {
    if (!mdlActive || !projectId) { setResults([]); return; }
    let cancelled = false;
    const h = setTimeout(async () => {
      setSearching(true);
      try {
        const r = await api.get(`/projects/${encodeURIComponent(projectId)}/coversheet/mdl/search`, { params: { q: query, limit: 50 } });
        if (!cancelled) setResults(r.data.items || []);
      } catch { if (!cancelled) setResults([]); }
      finally { if (!cancelled) setSearching(false); }
    }, 250);
    return () => { cancelled = true; clearTimeout(h); };
  }, [query, projectId, mdlActive, mdlKey]);
  const mdlId = mdlKey.split(':')[0];
  useEffect(() => { setPicked({}); setPreview(null); setDone(null); }, [projectId, mdlId]);   // never keep documents of a replaced MDL

  const toggle = (r: MdlRecord) => { setPicked(p => { const n = { ...p }; if (n[r.mdl_record_id]) delete n[r.mdl_record_id]; else n[r.mdl_record_id] = r; return n; }); setPreview(null); setDone(null); };

  // ── readiness ──
  const problems = useMemo(() => {
    const out: string[] = [];
    if (!file || !analysis) return ['Upload a coversheet template.'];
    const f = analysis.fields;
    for (const k of FIELD_ORDER) {
      const fm = f[k];
      const has = fm.targets.some(t => t.confirmed && t.cell.trim()) || Object.values(fm.parts || {}).some(p => p.confirmed && p.cell.trim());
      if (fm.required && !has) out.push(`${fm.label}: confirm or assign the template cell.`);
      else if (!fm.required && !has && !fm.skipped && fm.confidence !== 'none') out.push(`${fm.label}: confirm the detected cell or skip the field.`);
    }
    if (!pickedList.length) out.push('Select at least one document from the MDL.');
    for (const [k, label] of [['revision', 'Revision'], ['date', 'Date'], ['prepared_by', 'Prepared By'], ['checked_by', 'Checked By'], ['approved_by', 'Approved By']] as const) {
      const fm = f[k];
      const has = fm.targets.some(t => t.confirmed && t.cell.trim());
      if (has && !fm.skipped && !(vals as any)[k].trim()) out.push(`${label} is required (or skip the field).`);
    }
    if (!formats.xlsx && !formats.pdf) out.push('Choose Excel and/or PDF output.');
    return [...mappingIssues, ...out];
  }, [file, analysis, pickedList.length, vals, formats, mappingIssues]);

  const first = pickedList.find(d => d.mdl_record_id === previewDoc) || pickedList[0];
  const fieldValues = {
    document_number: { source: 'MDL', value: first?.document_number || '' },
    document_description: { source: 'MDL', value: first?.document_name || '' },
    revision: { source: 'Your input', value: vals.revision },
    date: { source: 'Your input', value: vals.date },
    prepared_by: { source: 'Your input', value: vals.prepared_by },
    checked_by: { source: 'Your input', value: vals.checked_by },
    approved_by: { source: 'Your input', value: vals.approved_by },
  };

  const body = (docs: MdlRecord[]) => JSON.stringify({
    project_id: projectId, record_ids: docs.map(d => d.mdl_record_id), sheet: analysis?.sheet,
    mapping: analysis?.fields, custom_mappings: custom, values: vals, clear_history: clearHistory,
    formats: [formats.xlsx && 'xlsx', formats.pdf && 'pdf'].filter(Boolean),
  });

  const runPreview = async () => {
    if (!file || !analysis || !pickedList.length) return;
    const doc = pickedList.find(d => d.mdl_record_id === previewDoc) || pickedList[0];
    setPreviewing(true); setError(null);
    try {
      const fd = new FormData(); fd.append('file', file); fd.append('data', body([doc]));
      const r = await api.post('/coversheet/template/preview', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
      setPreview({ model: r.data.model, extra: r.data.extra_sheets || [], warnings: r.data.warnings || [], doc: doc.document_number });
    } catch (e: any) { setPreview(null); setError(errText(e, 'Preview failed.')); }
    finally { setPreviewing(false); }
  };

  const runGenerate = useCallback(async () => {
    if (!file || !analysis) return;
    setGenerating(true); setError(null); setDone(null);
    try {
      const fd = new FormData(); fd.append('file', file); fd.append('data', body(pickedList));
      const r = await api.post('/coversheet/template/generate', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
      setDone(r.data);
    } catch (e: any) { setError(errText(e, 'Generation failed.')); }
    finally { setGenerating(false); }
  }, [file, analysis, custom, pickedList, vals, formats, clearHistory, projectId]); // eslint-disable-line react-hooks/exhaustive-deps

  const onGenerate = () => { if (problems.length) return; runGenerate(); };

  const download = async (kind?: string) => {
    try {
      const r = await api.get('/coversheet/template/download', { params: kind ? { kind } : {}, responseType: 'blob' });
      const cd: string = r.headers['content-disposition'] || '';
      const name = /filename="?([^";]+)"?/.exec(cd)?.[1] || done?.filename || 'Coversheet';
      const url = URL.createObjectURL(r.data); const a = document.createElement('a'); a.href = url; a.download = name; a.click(); URL.revokeObjectURL(url);
    } catch (e: any) { setError(await blobError(e, 'Download failed.')); }
  };

  const card = { background: 'var(--s2)', border: '1px solid var(--b1)' } as const;
  const input = 'rounded-lg px-2.5 py-1.5 text-xs outline-none';
  const inputStyle = { background: 'var(--s3)', color: 'var(--t0)', border: '1px solid var(--b1)' } as const;

  return (
    <div className="space-y-5">
      {error && <Alert variant="error" onClose={() => setError(null)}>{error}</Alert>}

      {/* 1. template */}
      <div className="rounded-2xl p-5 space-y-3" style={card}>
        <p className="text-sm font-bold" style={{ color: 'var(--t0)' }}>1 · Coversheet template (Excel)</p>
        <label className="flex items-center gap-3 rounded-xl px-4 py-3 cursor-pointer" style={{ border: '1px dashed var(--b1)', color: 'var(--t1)' }}>
          <FileUp className="w-4 h-4" />
          <span className="text-sm">{file ? file.name : 'Upload your Excel coversheet template (.xlsx)'}</span>
          <input type="file" accept=".xlsx" className="hidden" onChange={e => { onFile(e.target.files?.[0] || null); e.target.value = ''; }} />
          {analyzing && <Loader2 className="w-4 h-4 animate-spin ml-auto" />}
        </label>
        {analysis && (
          <div className="text-xs grid gap-1 sm:grid-cols-2" style={{ color: 'var(--t2)' }}>
            <p>Sheet: {analysis.sheets.length > 1 ? (
              <select className={input} style={inputStyle} value={analysis.sheet} onChange={e => file && analyze(file, e.target.value)}>
                {analysis.sheets.map(s => <option key={s}>{s}</option>)}</select>) : <b style={{ color: 'var(--t0)' }}>{analysis.sheet}</b>}</p>
            <p>Range {analysis.dimensions} · {analysis.merged_ranges} merged ranges · {analysis.images} image(s) · {analysis.orientation}
              {analysis.print_area ? ` · print area ${analysis.print_area}` : ''}{analysis.protected ? ' · protected sheet' : ''}{analysis.formulas ? ` · ${analysis.formulas} formula(s)` : ''}</p>
          </div>
        )}
        <p className="text-xs" style={{ color: 'var(--t2)' }}>Your master template is only read - every output is a new file. The mapping below is kept for this browser session; "Save Mapping Configuration" keeps it for the project and this template.</p>
      </div>

      {/* 2. visual cell mapping */}
      {analysis && file && (
        <div ref={mapperRef} className="rounded-2xl p-5 space-y-3" style={card}>
          <p className="text-sm font-bold" style={{ color: 'var(--t0)' }}>2 · Visual cell mapping</p>
          <p className="text-xs" style={{ color: 'var(--t2)' }}>Press <b>Select Cell</b> beside a field, then click the cell on the template. Only confirmed cells are written; you can also type a cell address.</p>
          <VisualCellMapper
            file={file} sheet={analysis.sheet} sheets={analysis.sheets} onSheetChange={s => analyze(file, s)}
            fields={analysis.fields} order={FIELD_ORDER} onChange={updateFields} table={analysis.table}
            values={fieldValues} onReanalyse={reanalyse}
            onPreview={() => { runPreview(); setTimeout(() => outputRef.current?.scrollIntoView({ behavior: 'smooth' }), 300); }}
            previewBlocked={problems[0] || ''} previewing={previewing}
            onContinue={() => documentsRef.current?.scrollIntoView({ behavior: 'smooth' })}
            onIssues={setMappingIssues}
            custom={custom} onCustomChange={updateCustom}
            onSave={() => config.save({ sheet: analysis.sheet, fields: analysis.fields, custom, values: vals })}
            saving={config.saving} saveNote={config.note}
            saveBlocked={config.project ? '' : 'Select a project (Master Document List section) to save this mapping configuration.'}
          />
          {analysis.table && (
            <label className="flex items-center gap-2 text-xs" style={{ color: 'var(--t1)' }}>
              <input type="checkbox" checked={clearHistory} onChange={e => { setClearHistory(e.target.checked); setPreview(null); }} />
              Clear the template's existing revision-history rows (they belong to the template's own document)
            </label>
          )}
        </div>
      )}

      {/* 3. documents */}
      <div ref={documentsRef} className="rounded-2xl p-5 space-y-3" style={card}>
        <p className="text-sm font-bold" style={{ color: 'var(--t0)' }}>3 · Documents from the MDL</p>
        {!mdlActive ? <Alert variant="warning">Upload this project's Master Document List in the section above to select documents.</Alert> : (<>
          <div className="relative">
            <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2" style={{ color: 'var(--t2)' }} />
            <input className={`${input} w-full pl-8`} style={inputStyle} placeholder="Search by document number, description or discipline" value={query} onChange={e => setQuery(e.target.value)} />
            {searching && <Loader2 className="w-3.5 h-3.5 animate-spin absolute right-3 top-1/2 -translate-y-1/2" />}
          </div>
          <div className="flex gap-2 text-xs">
            <button className="underline" style={{ color: 'var(--t2)' }} onClick={() => setPicked(p => ({ ...p, ...Object.fromEntries(results.map(r => [r.mdl_record_id, r])) }))}>Select all shown</button>
            <button className="underline" style={{ color: 'var(--t2)' }} onClick={() => setPicked({})}>Clear selection</button>
            <span className="ml-auto" style={{ color: 'var(--t2)' }}>{pickedList.length} selected</span>
          </div>
          <div className="max-h-56 overflow-y-auto rounded-lg" style={{ border: '1px solid var(--b1)' }}>
            {results.length === 0 && <p className="p-3 text-xs" style={{ color: 'var(--t2)' }}>No documents match.</p>}
            {results.map(r => (
              <label key={r.mdl_record_id} className="flex items-start gap-2 px-3 py-1.5 text-xs cursor-pointer" style={{ borderBottom: '1px solid var(--b1)', color: 'var(--t1)' }}>
                <input type="checkbox" className="mt-0.5" checked={!!picked[r.mdl_record_id]} onChange={() => toggle(r)} />
                <span className="font-mono whitespace-nowrap" style={{ color: 'var(--t0)' }}>{r.document_number}</span>
                <span className="flex-1">{r.document_name}{r.revision && <span className="font-mono" style={{ color: 'var(--t2)' }}> · Rev {r.revision}</span>}{r.duplicate_document_number && <span style={{ color: 'var(--gold)' }}> · duplicate number</span>}</span>
                <span style={{ color: 'var(--t2)' }}>{r.discipline}</span>
              </label>
            ))}
          </div>
        </>)}
      </div>

      {/* 4. user input */}
      <div className="rounded-2xl p-5 space-y-3" style={card}>
        <p className="text-sm font-bold" style={{ color: 'var(--t0)' }}>4 · Revision, date and sign-off</p>
        <div className="grid gap-3 sm:grid-cols-3">
          {([['revision', 'Revision'], ['date', 'Date'], ['prepared_by', 'Prepared By'], ['checked_by', 'Checked By'], ['approved_by', 'Approved By']] as const).map(([k, label]) => (
            <label key={k} className="text-xs space-y-1" style={{ color: 'var(--t2)' }}>{label}
              <input className={`${input} w-full`} style={inputStyle} type={k === 'date' ? 'date' : 'text'} value={(vals as any)[k]}
                onChange={e => { setVals(v => ({ ...v, [k]: e.target.value })); setPreview(null); setDone(null); }} /></label>
          ))}
        </div>
        <p className="text-xs" style={{ color: 'var(--t2)' }}>The date is written in the template's own date format.</p>
        {pickedList.length === 1 && pickedList[0].revision && pickedList[0].revision !== vals.revision && (
          <p className="text-xs" style={{ color: 'var(--t2)' }}>The MDL lists revision <b style={{ color: 'var(--t1)' }}>{pickedList[0].revision}</b> for this document.
            <button className="underline ml-1.5" onClick={() => { setVals(v => ({ ...v, revision: pickedList[0].revision || '' })); setPreview(null); setDone(null); }}>Use it</button></p>)}
        {pickedList.length > 1 && new Set(pickedList.map(d => d.revision || '')).size > 1 && (
          <p className="text-xs" style={{ color: 'var(--gold)' }}>The selected documents have different revisions in the MDL; the one revision entered here is written to all of them.</p>)}
      </div>

      {/* 5. output + preview + generate */}
      <div ref={outputRef} className="rounded-2xl p-5 space-y-4" style={card}>
        <p className="text-sm font-bold" style={{ color: 'var(--t0)' }}>5 · Output</p>
        <div className="flex flex-wrap gap-4 text-xs" style={{ color: 'var(--t1)' }}>
          <label className="flex items-center gap-1.5"><input type="checkbox" checked={formats.xlsx} onChange={e => setFormats(f => ({ ...f, xlsx: e.target.checked }))} /> Excel (.xlsx)</label>
          <label className="flex items-center gap-1.5"><input type="checkbox" checked={formats.pdf} onChange={e => setFormats(f => ({ ...f, pdf: e.target.checked }))} /> PDF (A4)</label>
          {pickedList.length > 1 && <span style={{ color: 'var(--t2)' }}>Several documents are delivered as one ZIP.</span>}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {pickedList.length > 1 && (
            <select className={input} style={inputStyle} value={previewDoc} onChange={e => { setPreviewDoc(e.target.value); setPreview(null); }}>
              <option value="">Preview: {pickedList[0].document_number}</option>
              {pickedList.map(d => <option key={d.mdl_record_id} value={d.mdl_record_id}>{d.document_number}</option>)}
            </select>)}
          <Button variant="secondary" onClick={runPreview} loading={previewing} disabled={!!problems.length}><Eye className="w-4 h-4" /> Preview</Button>
          <Button onClick={onGenerate} loading={generating} disabled={!!problems.length}>
            Generate
          </Button>
          {done && done.kind !== 'zip' && done.files.length > 1 && <>
            <Button variant="secondary" onClick={() => download('xlsx')}><Download className="w-4 h-4" /> Excel</Button>
            <Button variant="secondary" onClick={() => download('pdf')}><Download className="w-4 h-4" /> PDF</Button></>}
          {done && !(done.kind !== 'zip' && done.files.length > 1) && <Button variant="secondary" onClick={() => download()}><Download className="w-4 h-4" /> Download {done.filename}</Button>}
        </div>
        {!!problems.length && <ul className="text-xs list-disc pl-5" style={{ color: 'var(--t2)' }}>{problems.slice(0, 6).map(p => <li key={p}>{p}</li>)}</ul>}
        {done && <Alert variant="success">{done.message} {done.filename}{done.engine ? ` · PDF via ${done.engine === 'libreoffice' ? 'LibreOffice' : 'built-in renderer'}` : ''}</Alert>}
        {done?.warnings?.map(w => <p key={w} className="text-xs flex gap-1.5" style={{ color: 'var(--gold)' }}><AlertTriangle className="w-3.5 h-3.5 flex-shrink-0" />{w}</p>)}
        {preview && (
          <div className="space-y-2">
            <div className="flex items-center gap-3">
              <p className="text-xs flex-1" style={{ color: 'var(--t2)' }}>Preview of {preview.doc} - the generated sheet, not an approximation.</p>
              <Button size="sm" variant="secondary" onClick={() => mapperRef.current?.scrollIntoView({ behavior: 'smooth' })}>Edit Mapping</Button>
            </div>
            {preview.warnings.map(w => <p key={w} className="text-xs" style={{ color: 'var(--gold)' }}>{w}</p>)}
            <ModelPreview model={preview.model} />
            {preview.extra.map(x => (
              <div key={x.sheet} className="space-y-1">
                <p className="text-xs" style={{ color: 'var(--t2)' }}>Worksheet {x.sheet} (has custom mappings)</p>
                <ModelPreview model={x.model} />
              </div>))}
          </div>
        )}
      </div>
    </div>
  );
}

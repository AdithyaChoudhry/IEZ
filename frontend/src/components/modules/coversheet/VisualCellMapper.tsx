/**
 * VisualCellMapper - choose the cells of an uploaded Excel cover sheet by clicking them on a picture of the sheet.
 *
 * Left: every field of the workflow with its cell(s), status, value and source. Right: the template drawn with its real column
 * widths, row heights, merged cells, borders and logos, with column letters and row numbers.
 *
 * It edits the same `fields` structure the analysis returns and the server fills from (targets / parts with `confirmed`), so
 * nothing about generation changes. Extra property `by` ('select' | 'typed' | 'user') only drives the status shown here.
 * Nothing is written to the template: the server only reads it to draw the view.
 *
 * Below the standard fields the engineer adds custom mappings (CustomMappingList): name, worksheet, cell, value. Any mapped
 * cell may hold a formula - it is replaced by the value in the generated sheet. Two mappings of one cell (or of one merged
 * range, on the same worksheet) are a conflict.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, Check, Eye, Loader2, Maximize2, Minimize2, MousePointerClick, RotateCcw, Wand2, X, ZoomIn, ZoomOut } from 'lucide-react';
import api from '@/services/api';
import Button from '../../ui/Button';
import Alert from '../../ui/Alert';
import { SheetCells, type Model } from './TemplateCoverSheet';
import CustomMappingList, { FORMULA_NOTE, newMapping, type CustomMapping, type RowInfo } from './CustomMappingList';

export type By = 'select' | 'typed' | 'user';
export interface MapTarget { cell?: string; confirmed: boolean; current?: string; where?: string; note?: string; mode?: string; by?: By }
export interface MapPart { cell: string; confirmed: boolean; current?: string; label?: string; by?: By }
export interface MapField {
  label: string; required: boolean; targets: MapTarget[]; parts?: Record<string, MapPart>; skipped?: boolean;
  kind?: string; confidence?: string; reason?: string;
}
type Fields = Record<string, MapField>;
// F = the workflow's own field type; the mapper only changes the parts MapField describes

interface View {
  sheet: string; sheets: string[]; rows: number; cols: number; model: Model; merges: number[][]; texts: Record<string, string>;
  formulas: string[]; protected: boolean; has_shapes: boolean; fingerprint: string;
}

interface Props<F extends MapField> {
  file: File;
  sheet: string;
  sheets: string[];
  onSheetChange: (sheet: string) => void;
  fields: Record<string, F>;
  order: string[];
  onChange: (next: Record<string, F>) => void;
  /** current value and where it comes from, per field */
  values: Record<string, { value: string; source: string }>;
  table?: { header_row: number; direction: string; entry_rows?: number[] } | null;
  /** run the automatic mapping again (does not apply it) */
  onReanalyse: () => Promise<Record<string, F> | null>;
  onPreview: () => void;
  previewBlocked: string;
  previewing: boolean;
  onContinue: () => void;
  /** conflicts and invalid references - generation must wait for these */
  onIssues: (issues: string[]) => void;
  custom: CustomMapping[];
  onCustomChange: (next: CustomMapping[]) => void;
  /** saving the configuration needs a project; `saveBlocked` says why it cannot be saved */
  onSave: () => void;
  saving: boolean;
  saveBlocked: string;
  saveNote: string;
}

const PART_LABEL: Record<string, string> = { job_no: 'Job No.', project_no: 'Project', doc_code: 'Doc. Code', serial_no: 'Serial No.' };
const PART_ORDER = ['job_no', 'project_no', 'doc_code', 'serial_no'];
const HEAD_W = 40, HEAD_H = 22, MIN_ZOOM = 0.25, MAX_ZOOM = 3;

export const colName = (n: number): string => (n > 26 ? colName(Math.floor((n - 1) / 26)) : '') + String.fromCharCode(65 + ((n - 1) % 26));
const colNumber = (s: string) => s.split('').reduce((a, ch) => a * 26 + ch.charCodeAt(0) - 64, 0);
const parseRef = (ref: string): [number, number] | null => {
  const m = /^([A-Z]{1,3})([1-9]\d{0,6})$/.exec(ref.split(':')[0].trim().toUpperCase());
  if (!m || (ref.includes(':') && !/^[A-Z]{1,3}[1-9]\d*:[A-Z]{1,3}[1-9]\d*$/.test(ref.trim().toUpperCase()))) return null;
  return [Number(m[2]), colNumber(m[1])];
};
const mergeAt = (v: View, r: number, c: number) => v.merges.find(m => r >= m[0] && r <= m[2] && c >= m[1] && c <= m[3]);
/** the writable (top-left) cell of whatever is at r, c */
const anchorAt = (v: View, r: number, c: number) => { const m = mergeAt(v, r, c); return m ? `${colName(m[1])}${m[0]}` : `${colName(c)}${r}`; };
const rangeText = (m: number[]) => `${colName(m[1])}${m[0]}:${colName(m[3])}${m[2]}`;

/** One line of the field panel: a target cell of a field, or one box of a split document number. */
interface Row { id: string; key: string; index: number; part?: string; cell: string; confirmed: boolean; by?: By }
/** One mapping that writes a cell, standard or custom. `owner` tells whether two of them are different mappings. */
interface Use { id: string; owner: string; kind: string; name: string; state: () => State }
const MAX_ROW = 2000, MAX_COL = 256;          // the server's limits for a custom cell

function rowsOf(fields: Fields, key: string): Row[] {
  const f = fields[key];
  const out: Row[] = f.targets.map((t, i) => ({ id: `${key}#${i}`, key, index: i, cell: t.cell || '', confirmed: t.confirmed, by: t.by }));
  for (const p of PART_ORDER) {
    const v = f.parts?.[p];
    if (v) out.push({ id: `${key}.${p}`, key, index: -1, part: p, cell: v.cell || '', confirmed: v.confirmed, by: v.by });
  }
  return out.length ? out : [{ id: `${key}#0`, key, index: 0, cell: '', confirmed: false }];
}

type State = 'auto' | 'confirm' | 'user' | 'manual' | 'unmapped' | 'required' | 'conflict' | 'invalid' | 'skipped';
const STATE: Record<State, { text: string; color: string; bg: string }> = {
  user: { text: 'User confirmed', color: '#15803d', bg: 'rgba(34,197,94,0.16)' },
  manual: { text: 'Manually mapped', color: '#15803d', bg: 'rgba(34,197,94,0.16)' },
  auto: { text: 'Automatically mapped', color: '#2563eb', bg: 'rgba(59,130,246,0.16)' },
  confirm: { text: 'Detected - needs confirmation', color: '#c2410c', bg: 'rgba(249,115,22,0.18)' },
  required: { text: 'Unmapped - required', color: '#c2410c', bg: 'rgba(249,115,22,0.18)' },
  conflict: { text: 'Mapping conflict', color: '#dc2626', bg: 'rgba(239,68,68,0.18)' },
  invalid: { text: 'Invalid cell reference', color: '#dc2626', bg: 'rgba(239,68,68,0.18)' },
  unmapped: { text: 'Unmapped', color: '#6b7280', bg: 'rgba(107,114,128,0.14)' },
  skipped: { text: 'Skipped', color: '#6b7280', bg: 'rgba(107,114,128,0.14)' },
};

export default function VisualCellMapper<F extends MapField>(props: Props<F>) {
  const { file, sheet, sheets, onSheetChange, fields, order, onChange, values, table, onReanalyse, onPreview, previewBlocked, previewing, onContinue, onIssues,
    custom, onCustomChange, onSave, saving, saveBlocked, saveNote } = props;
  const [views, setViews] = useState<Record<string, View>>({});       // by worksheet
  const [focus, setFocus] = useState<string | null>(null);            // worksheet shown for a custom mapping (null = cover sheet)
  const [activeCustom, setActiveCustom] = useState<string | null>(null);
  const loading = useRef<{ file: string; sheets: Set<string> }>({ file: '', sheets: new Set() });
  const [error, setError] = useState<string | null>(null);
  const [active, setActive] = useState<Row | null>(null);
  const [zoom, setZoom] = useState(1);
  const [full, setFull] = useState(false);
  const [tab, setTab] = useState<'grid' | 'print'>('grid');
  const [printed, setPrinted] = useState<{ sheet: string; pages: string[] } | null>(null);
  const [printing, setPrinting] = useState(false);
  const [hover, setHover] = useState<string | null>(null);
  const [clicked, setClicked] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [ask, setAsk] = useState<{ ref: string; text: string; label: string; apply: () => void } | null>(null);
  const [reanalysis, setReanalysis] = useState<Record<string, F> | null>(null);
  const [reanalysing, setReanalysing] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const initial = useRef<{ key: string; fields: Record<string, F> } | null>(null);

  const fileKey = `${file.name}|${file.size}|${file.lastModified}`;
  const viewKey = `${fileKey}|${sheet}`;
  const viewSheet = focus ?? sheet;
  const cover = views[sheet] || null;                                 // where the standard fields are written
  const view = views[viewSheet] || null;                              // what the grid shows
  const names = cover?.sheets || sheets;
  if (initial.current?.key !== viewKey) initial.current = { key: viewKey, fields };

  const fit = useCallback((v: View | null = view) => {
    const w = scroller.current?.clientWidth;
    if (v && w) setZoom(Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, (w - HEAD_W - 18) / v.model.width)));
  }, [view]);

  useEffect(() => { setError(null); setActive(null); setActiveCustom(null); setFocus(null); setTab('grid'); setClicked(null); setDrafts({}); }, [viewKey]);
  // the layout of every worksheet in use: the cover sheet, the one on screen and those with a custom mapping
  const needed = [...new Set([sheet, viewSheet, ...custom.map(m => m.sheet)])].filter(s => s === sheet || names.includes(s));
  useEffect(() => {
    if (loading.current.file !== fileKey) { loading.current = { file: fileKey, sheets: new Set() }; setViews({}); setPrinted(null); }
    for (const s of needed) {
      if (loading.current.sheets.has(s)) continue;
      loading.current.sheets.add(s);
      const fd = new FormData(); fd.append('file', file); fd.append('sheet', s);
      api.post<View>('/coversheet/template/view', fd, { headers: { 'Content-Type': 'multipart/form-data' } })
        .then(r => { if (loading.current.file === fileKey) setViews(v => ({ ...v, [s]: r.data })); })
        .catch(e => { if (loading.current.file === fileKey) { loading.current.sheets.delete(s); setError(e?.response?.data?.detail || 'The template preview could not be loaded.'); } });
    }
  }, [fileKey, needed.join('|')]); // eslint-disable-line react-hooks/exhaustive-deps
  useLayoutEffect(() => { if (view) fit(view); }, [view, full]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (ask) setAsk(null); else if (reanalysis) setReanalysis(null); else if (active) setActive(null);
      else if (activeCustom) setActiveCustom(null); else if (full) setFull(false);
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [ask, reanalysis, active, activeCustom, full]);

  // ── status of every line ──
  const allRows = useMemo(() => order.filter(k => fields[k]).flatMap(k => rowsOf(fields, k)), [fields, order]);
  const resolved = useCallback((cell: string) => {                   // a standard field, on the cover sheet
    if (!cover) return null;
    const rc = parseRef(cell);
    if (!rc || rc[0] > cover.rows || rc[1] > cover.cols) return null;
    return anchorAt(cover, rc[0], rc[1]);
  }, [cover]);
  const resolvedCustom = useCallback((m: CustomMapping) => {         // may lie beyond the drawn area of its worksheet
    const rc = m.cell.includes(':') ? null : parseRef(m.cell);
    const v = views[m.sheet];
    if (!rc || !v || rc[0] > MAX_ROW || rc[1] > MAX_COL) return null;
    return anchorAt(v, rc[0], rc[1]);
  }, [views]);
  const uses = useMemo(() => {                                       // worksheet!writable cell -> every mapping that writes it
    const map: Record<string, Use[]> = {};
    const add = (key: string, use: Use) => (map[key] ||= []).push(use);
    for (const r of allRows) {
      const a = r.cell && !fields[r.key].skipped ? resolved(r.cell) : null;
      if (a) add(`${sheet}!${a}`, { id: r.id, owner: r.key, kind: fields[r.key].kind || 'text', name: fields[r.key].label + (r.part ? ` - ${PART_LABEL[r.part]}` : ''), state: () => stateOf(r) });
    }
    custom.forEach((m, i) => {
      const a = resolvedCustom(m);
      if (a) add(`${m.sheet}!${a}`, { id: m.id, owner: m.id, kind: 'text', name: m.name.trim() || `Custom mapping ${i + 1}`, state: () => customState(m) });
    });
    return map;
  }, [allRows, fields, custom, sheet, resolved, resolvedCustom]); // eslint-disable-line react-hooks/exhaustive-deps
  const clashes = (key: string, owner: string, kind: string) => (uses[key] || []).some(o => o.owner !== owner && o.kind === kind);   // a signature over text is only a warning
  const conflicting = useCallback((r: Row) => {
    const a = resolved(r.cell);
    return !!a && clashes(`${sheet}!${a}`, r.key, fields[r.key].kind || 'text');
  }, [uses, resolved, fields, sheet]); // eslint-disable-line react-hooks/exhaustive-deps
  const stateOf = useCallback((r: Row): State => {
    const f = fields[r.key];
    if (f.skipped) return 'skipped';
    if (!r.cell) return f.required && !allRows.some(o => o.key === r.key && o.cell) ? 'required' : 'unmapped';
    if (!cover) return r.confirmed ? 'auto' : 'confirm';
    if (!resolved(r.cell)) return 'invalid';
    if (conflicting(r)) return 'conflict';
    if (!r.confirmed) return 'confirm';
    return r.by === 'typed' ? 'manual' : r.by ? 'user' : 'auto';
  }, [fields, allRows, cover, resolved, conflicting]);
  const customState = (m: CustomMapping): State => {
    if (!m.cell) return 'unmapped';
    if (!views[m.sheet]) return 'confirm';
    const a = resolvedCustom(m);
    if (!a) return 'invalid';
    if (clashes(`${m.sheet}!${a}`, m.id, 'text')) return 'conflict';
    return m.confirmed ? 'manual' : 'confirm';
  };
  const customInfo = (m: CustomMapping): RowInfo => {
    const a = resolvedCustom(m);
    const v = views[m.sheet];
    const rc = a ? parseRef(a) : null;
    const merge = v && rc ? mergeAt(v, rc[0], rc[1]) : undefined;
    const st = customState(m);
    return {
      state: st === 'manual' ? { ...STATE.manual, text: 'Mapped' } : STATE[st], anchor: a, merged: merge ? rangeText(merge) : '',
      current: a ? v?.texts[a] || '' : '', formula: !!a && !!v?.formulas.includes(a),
    };
  };

  const issues = useMemo(() => {
    const out: string[] = [];
    for (const [key, list] of Object.entries(uses)) {
      const clash = list.filter(u => clashes(key, u.owner, u.kind));
      const labels = [...new Set(clash.map(u => u.owner))].map(o => clash.find(u => u.owner === o)!.name);
      if (labels.length > 1) {
        const [s, cell] = [key.slice(0, key.lastIndexOf('!')), key.slice(key.lastIndexOf('!') + 1)];
        out.push(`Mapping conflict: ${labels.slice(0, -1).join(', ')} and ${labels[labels.length - 1]} are mapped to ${cell}${s === sheet ? '' : ` on ${s}`}. Select separate destination cells.`);
      }
    }
    if (cover) {
      for (const r of allRows) {
        if (!r.cell || fields[r.key].skipped) continue;
        if (!resolved(r.cell)) out.push(`${fields[r.key].label}: "${r.cell}" is not a cell of this sheet (A1 to ${colName(cover.cols)}${cover.rows}).`);
      }
    }
    custom.forEach((m, i) => {
      const label = m.name.trim() || `Custom mapping ${i + 1}`;
      if (!m.name.trim()) out.push(`${label}: enter a mapping header name.`);
      if (!m.cell) out.push(`${label}: choose the target cell.`);
      else if (views[m.sheet] && !resolvedCustom(m)) out.push(`${label}: "${m.cell}" is not a usable cell (A1 to ${colName(MAX_COL)}${MAX_ROW}).`);
      else if (!names.includes(m.sheet) && m.sheet !== sheet) out.push(`${label}: worksheet "${m.sheet}" is not in this template.`);
      else if (!m.confirmed) out.push(`${label}: confirm or change the cell.`);
      if (!m.value.trim()) out.push(`${label}: enter the value, or remove the mapping.`);
    });
    return out;
  }, [uses, cover, views, custom, allRows, fields, resolved, resolvedCustom, sheet, names]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { onIssues(issues); }, [issues.join('|')]); // eslint-disable-line react-hooks/exhaustive-deps

  const summary = useMemo(() => {
    const keys = order.filter(k => fields[k]);
    const has = (k: string) => allRows.some(r => r.key === k && r.cell && r.confirmed && resolved(r.cell));
    const mapped = keys.filter(k => !fields[k].skipped && has(k)).length;
    return {
      total: keys.length, mapped, unmapped: keys.length - mapped,
      conflicts: keys.filter(k => rowsOf(fields, k).some(r => stateOf(r) === 'conflict')).length + custom.filter(m => customState(m) === 'conflict').length,
      pending: keys.filter(k => fields[k].required && !has(k)).length,
    };
  }, [order, fields, allRows, resolved, stateOf, custom, uses]); // eslint-disable-line react-hooks/exhaustive-deps

  // ── edits ──
  const write = (row: Row, patch: { cell: string; confirmed: boolean; by: By }) => {
    const f = fields[row.key];
    let next: MapField;
    if (row.part) next = { ...f, parts: { ...f.parts!, [row.part]: { ...f.parts![row.part], ...patch } }, skipped: false };
    else {
      const old = f.targets[row.index];
      const moved = !old || old.cell !== patch.cell;
      const target: MapTarget = {
        ...(old || {}), ...patch,
        mode: moved ? (f.kind === 'image' ? 'image' : 'replace') : old.mode,
        current: cover?.texts[patch.cell] || '',
        where: moved ? (patch.by === 'select' ? 'selected on the template' : 'typed') : old.where,
        note: moved ? undefined : old.note,
      };
      const targets = [...f.targets];
      if (old) targets[row.index] = target; else targets.push(target);
      next = { ...f, targets, skipped: false };
    }
    onChange({ ...fields, [row.key]: next as F });
  };

  /** put a reference into a line, after the checks: merged cells go to their writable cell, text asks first */
  const assign = (row: Row, ref: string, by: By) => {
    if (!cover) return;
    const text = ref.trim().toUpperCase();
    const rc = parseRef(text);
    setMessage(null);
    if (!rc || rc[0] > cover.rows || rc[1] > cover.cols) { write(row, { cell: text, confirmed: false, by }); return; }   // shown as invalid
    const image = fields[row.key].kind === 'image';
    const cell = image && text.includes(':') ? text : anchorAt(cover, rc[0], rc[1]);
    const a = anchorAt(cover, rc[0], rc[1]);
    const content = cover.texts[a];
    const apply = () => { write(row, { cell, confirmed: true, by }); setActive(null); setClicked(cell); };
    // a formula cell is not asked about: the note under the line says what happens to it
    if (content && cell !== row.cell && !image && !cover.formulas.includes(a)) { setAsk({ ref: cell, text: content, label: nameOf(row), apply }); return; }
    apply();
  };

  const patchCustom = (id: string, patch: Partial<CustomMapping>) => {
    onCustomChange(custom.map(m => (m.id === id ? { ...m, ...patch } : m)));
    if (patch.sheet && activeCustom === id) setFocus(patch.sheet);
  };
  const assignCustom = (id: string, ref: string) => {
    const m = custom.find(x => x.id === id);
    if (!m) return;
    const v = views[m.sheet];
    const rc = ref.includes(':') ? null : parseRef(ref);
    setMessage(null);
    if (!rc || !v || rc[0] > MAX_ROW || rc[1] > MAX_COL) { patchCustom(id, { cell: ref, confirmed: true }); return; }
    const cell = anchorAt(v, rc[0], rc[1]);
    const content = v.texts[cell];
    const apply = () => { patchCustom(id, { cell, confirmed: true }); setActiveCustom(null); setClicked(cell); };
    if (content && cell !== m.cell && !v.formulas.includes(cell)) { setAsk({ ref: cell, text: content, label: m.name.trim() || 'this mapping', apply }); return; }
    apply();
  };
  const addCustom = () => { setActive(null); setActiveCustom(null); onCustomChange([...custom, newMapping(viewSheet)]); };
  const selectCustom = (id: string) => {
    const m = custom.find(x => x.id === id)!;
    setActive(null); setTab('grid');
    setFocus(m.sheet);
    setActiveCustom(activeCustom === id ? null : id);
  };
  const removeCustom = (id: string) => { onCustomChange(custom.filter(m => m.id !== id)); if (activeCustom === id) setActiveCustom(null); };

  const clear = (row: Row) => {
    const f = fields[row.key];
    if (row.part) onChange({ ...fields, [row.key]: { ...f, parts: { ...f.parts!, [row.part]: { ...f.parts![row.part], cell: '', confirmed: false, by: 'user' } } } });
    else onChange({ ...fields, [row.key]: { ...f, targets: f.targets.filter((_, i) => i !== row.index) } });
    setDrafts(d => ({ ...d, [row.id]: undefined as unknown as string }));
    setActive(null);
  };

  const autoMap = async () => {
    setReanalysing(true); setMessage(null);
    try {
      const fresh = await onReanalyse();
      if (!fresh) return;
      const edited = allRows.some(r => r.by);
      if (edited) setReanalysis(fresh); else { onChange(fresh); setMessage('Automatic mapping applied. Check the highlighted cells.'); }
    } finally { setReanalysing(false); }
  };
  const applyReanalysis = (all: boolean) => {
    if (!reanalysis) return;
    if (all) onChange(reanalysis);
    else {
      const next = { ...fields };
      for (const k of order) if (reanalysis[k] && !rowsOf(fields, k).some(r => r.cell) && !fields[k].skipped) next[k] = reanalysis[k];
      onChange(next);
    }
    setReanalysis(null);
  };

  const confirmAll = () => {
    const next = { ...fields };
    for (const k of order) {
      const f = fields[k];
      if (!f || f.skipped) continue;
      const ok = (c?: string) => !!c && !!resolved(c);
      next[k] = {
        ...f,
        targets: f.targets.map(t => (!t.confirmed && ok(t.cell) ? { ...t, confirmed: true, by: 'user' as By } : t)),
        parts: f.parts && Object.fromEntries(Object.entries(f.parts).map(([p, v]) => [p, !v.confirmed && ok(v.cell) ? { ...v, confirmed: true, by: 'user' as By } : v])),
      };
    }
    onChange(next);
    if (custom.some(m => !m.confirmed)) onCustomChange(custom.map(m => (!m.confirmed && resolvedCustom(m) ? { ...m, confirmed: true } : m)));
  };

  const showPrinted = async () => {
    setTab('print');
    if (printed?.sheet === viewSheet || printing) return;
    setPrinting(true);
    try {
      const fd = new FormData(); fd.append('file', file); fd.append('sheet', viewSheet);
      const r = await api.post<{ pages: string[] }>('/coversheet/template/view/printed', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
      setPrinted({ sheet: viewSheet, pages: r.data.pages });
    } catch (e: any) { setMessage(e?.response?.data?.detail || 'The printed view could not be drawn.'); setTab('grid'); }
    finally { setPrinting(false); }
  };

  // ── preview geometry ──
  const cellAtPoint = (e: React.MouseEvent): [number, number] | null => {
    if (!view) return null;
    const box = e.currentTarget.getBoundingClientRect();
    const x = (e.clientX - box.left) / zoom, y = (e.clientY - box.top) / zoom;
    const find = (edges: number[], p: number) => { for (let i = 0; i < edges.length - 1; i++) if (p >= edges[i] && p < edges[i + 1]) return i + 1; return 0; };
    const r = find(view.model.ys, y), c = find(view.model.xs, x);
    return r && c ? [r, c] : null;
  };
  const boxOf = (ref: string) => {
    if (!view) return null;
    const rc = parseRef(ref);
    if (!rc || rc[0] > view.rows || rc[1] > view.cols) return null;
    const m = mergeAt(view, rc[0], rc[1]);
    const [r1, c1, r2, c2] = m || [rc[0], rc[1], rc[0], rc[1]];
    const { xs, ys } = view.model;
    const x = xs[c1 - 1], y = ys[r1 - 1];
    return { left: x * zoom, top: y * zoom, width: (xs[Math.min(c2, view.cols)] - x) * zoom, height: (ys[Math.min(r2, view.rows)] - y) * zoom };
  };
  const nameOf = (r: Row) => fields[r.key].label + (r.part ? ` - ${PART_LABEL[r.part]}` : '');
  const goTo = (ref: string) => {
    const b = boxOf(ref), s = scroller.current;
    setTab('grid'); setClicked(ref);
    if (b && s) s.scrollTo({ left: Math.max(0, b.left - s.clientWidth / 3), top: Math.max(0, b.top - s.clientHeight / 3), behavior: 'smooth' });
  };

  const card = { background: 'var(--s2)', border: '1px solid var(--b1)' } as const;
  const input = 'rounded-lg px-2 py-1 text-xs outline-none';
  const inputStyle = { background: 'var(--s3)', color: 'var(--t0)', border: '1px solid var(--b1)' } as const;
  const tool = 'rounded-lg px-2 py-1 text-xs inline-flex items-center gap-1';
  const linkStyle = { color: 'var(--t2)' } as const;
  const hoverRows = hover ? uses[`${viewSheet}!${hover}`] || [] : [];
  const hoverNames = hoverRows.map(u => u.name).join(', ');

  return (
    <div className={full ? 'fixed inset-0 z-50 overflow-auto p-4 space-y-3' : 'space-y-3'} style={full ? { background: 'var(--s1)' } : undefined} data-testid="visual-mapper">
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="secondary" onClick={autoMap} loading={reanalysing}><Wand2 className="w-3.5 h-3.5" /> Auto Map</Button>
        <Button size="sm" variant="secondary" onClick={confirmAll}><Check className="w-3.5 h-3.5" /> Confirm detected cells</Button>
        <Button size="sm" variant="secondary" onClick={addCustom}>+ Add Custom Mapping</Button>
        <Button size="sm" variant="secondary" onClick={() => { if (initial.current) { onChange(initial.current.fields); setDrafts({}); setMessage('Mapping reset to how it was when the template was opened.'); } }}>
          <RotateCcw className="w-3.5 h-3.5" /> Reset Mapping</Button>
        <Button size="sm" variant="secondary" onClick={() => setMessage(issues.length ? `${issues.length} problem(s) to correct - see the list below.` : summary.pending ? `${summary.pending} required field(s) still need a cell.` : 'Mapping is valid: no conflicts, every required field has a cell.')}>
          Validate Mapping</Button>
        <span className="ml-auto text-xs flex flex-wrap gap-x-3" style={linkStyle} data-testid="mapping-summary">
          <span>Total fields: <b style={{ color: 'var(--t0)' }}>{summary.total}</b></span>
          <span>Mapped: <b style={{ color: '#15803d' }}>{summary.mapped}</b></span>
          <span>Unmapped: <b>{summary.unmapped}</b></span>
          <span>Custom: <b style={{ color: 'var(--t0)' }}>{custom.length}</b></span>
          <span>Conflicting: <b style={{ color: summary.conflicts ? '#dc2626' : undefined }}>{summary.conflicts}</b></span>
          <span>Required pending: <b style={{ color: summary.pending ? '#c2410c' : undefined }}>{summary.pending}</b></span>
        </span>
      </div>

      {error && <Alert variant="error">{error}</Alert>}
      {message && <Alert variant="info" onClose={() => setMessage(null)}>{message}</Alert>}
      {(active || activeCustom) && (
        <div className="rounded-xl px-3 py-2 text-sm flex items-center gap-2 sticky top-0 z-30" style={{ background: '#1d4ed8', color: '#fff' }} data-testid="selecting">
          <MousePointerClick className="w-4 h-4" />
          <span>Select the destination cell for <b>{active ? nameOf(active) : custom.find(m => m.id === activeCustom)?.name.trim() || 'the custom mapping'}</b>{names.length > 1 ? ` on ${viewSheet}` : ''}.</span>
          <button className="ml-auto underline text-xs" onClick={() => { setActive(null); setActiveCustom(null); }}>Cancel Selection (Esc)</button>
        </div>
      )}

      <div className="grid gap-3 lg:grid-cols-[340px_minmax(0,1fr)]">
        {/* ── fields ── */}
        <div className="rounded-xl overflow-y-auto" style={{ ...card, maxHeight: full ? 'calc(100vh - 150px)' : '72vh' }}>
          {order.filter(k => fields[k]).map(k => {
            const f = fields[k];
            const v = values[k];
            const isActive = active?.key === k;
            return (
              <div key={k} className="px-3 py-2.5 space-y-1.5" data-field={k}
                style={{ borderBottom: '1px solid var(--b1)', background: isActive ? 'rgba(59,130,246,0.1)' : undefined, boxShadow: isActive ? 'inset 3px 0 0 #2563eb' : undefined }}>
                <div className="flex items-start gap-2">
                  <p className="text-xs font-bold flex-1" style={{ color: 'var(--t0)' }}>{f.label}{f.required && <span style={{ color: 'var(--rose)' }}> *</span>}</p>
                  {!f.required && <label className="text-[10px] flex items-center gap-1" style={linkStyle}>
                    <input type="checkbox" checked={!!f.skipped} onChange={e => { onChange({ ...fields, [k]: { ...f, skipped: e.target.checked } }); setActive(null); }} /> Skip</label>}
                </div>
                {v && <p className="text-[11px] truncate" style={linkStyle} title={v.value}>{v.source}: <span style={{ color: 'var(--t1)' }}>{v.value || (v.source.startsWith('MDL') ? '(select a document)' : '(not entered yet)')}</span></p>}
                {!f.skipped && rowsOf(fields, k).map(r => {
                  const st = stateOf(r);
                  const a = resolved(r.cell);
                  const rc = a ? parseRef(a)! : null;
                  const m = rc && cover ? mergeAt(cover, rc[0], rc[1]) : undefined;
                  const draft = drafts[r.id];
                  const commit = () => { if (draft !== undefined && draft !== r.cell) { if (draft) assign(r, draft, 'typed'); else clear(r); } setDrafts(d => ({ ...d, [r.id]: undefined as unknown as string })); };
                  return (
                    <div key={r.id} className="space-y-1" data-row={r.id}>
                      <div className="flex items-center gap-1.5 flex-wrap">
                        {r.part && <span className="text-[11px] w-16" style={linkStyle}>{PART_LABEL[r.part]}</span>}
                        <input className={`${input} w-[74px] font-mono uppercase`} style={inputStyle} placeholder="Cell" aria-label={`${nameOf(r)} cell`}
                          value={draft ?? r.cell} onChange={e => setDrafts(d => ({ ...d, [r.id]: e.target.value.toUpperCase().replace(/[^A-Z0-9:]/g, '') }))}
                          onBlur={commit} onKeyDown={e => { if (e.key === 'Enter') commit(); }} />
                        <button className={tool} style={{ background: active?.id === r.id ? '#2563eb' : 'var(--s3)', color: active?.id === r.id ? '#fff' : 'var(--t0)', border: '1px solid var(--b1)' }}
                          onClick={() => { setActive(active?.id === r.id ? null : r); setActiveCustom(null); setFocus(null); setTab('grid'); if (r.cell) goTo(r.cell); }}>
                          <MousePointerClick className="w-3 h-3" /> Select Cell</button>
                        {r.cell && st === 'confirm' && <button className={tool} style={{ border: '1px solid var(--b1)', color: '#15803d' }} onClick={() => write(r, { cell: r.cell, confirmed: true, by: 'user' })}><Check className="w-3 h-3" /> Confirm</button>}
                        {r.cell && <button className={tool} style={linkStyle} onClick={() => clear(r)} title="Clear mapping"><X className="w-3 h-3" /> Clear</button>}
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[10px] font-bold px-1.5 py-0.5 rounded-full" style={{ color: STATE[st].color, background: STATE[st].bg }}>{STATE[st].text}</span>
                        {a && <button className="text-[10px] underline" style={linkStyle} onClick={() => { setFocus(null); goTo(a); }}>{a}{m ? ` · merged ${rangeText(m)}` : ''}</button>}
                        {a && cover?.texts[a] && !cover.formulas.includes(a) && <span className="text-[10px] truncate max-w-[170px]" style={linkStyle} title={cover.texts[a]}>now “{cover.texts[a].replace(/\s+/g, ' ').slice(0, 24)}”</span>}
                      </div>
                      {a && cover?.formulas.includes(a) && <p className="text-[11px]" style={{ color: '#2563eb' }}>{FORMULA_NOTE}</p>}
                    </div>
                  );
                })}
                {!f.skipped && f.targets.length > 0 && (
                  <button className="text-[11px] underline" style={linkStyle}
                    onClick={() => { setActiveCustom(null); setFocus(null); setActive({ id: `${k}#${f.targets.length}`, key: k, index: f.targets.length, cell: '', confirmed: false }); }}>+ add another cell</button>
                )}
              </div>
            );
          })}
          <CustomMappingList items={custom} sheets={names} info={customInfo} selecting={activeCustom}
            onAdd={addCustom} onPatch={patchCustom} onCell={assignCustom} onSelect={selectCustom} onRemove={removeCustom}
            onShow={m => { setFocus(m.sheet); const a = resolvedCustom(m); if (a) { setTab('grid'); setClicked(a); if (m.sheet === viewSheet) goTo(a); } }} />
        </div>

        {/* ── template ── */}
        <div className="rounded-xl p-2 space-y-2 min-w-0" style={card}>
          <div className="flex flex-wrap items-center gap-1.5">
            {sheets.length > 1 && (
              <label className="text-xs flex items-center gap-1" style={linkStyle}>Cover sheet
                <select className={input} style={inputStyle} value={sheet} onChange={e => onSheetChange(e.target.value)} aria-label="Worksheet">
                  {sheets.map(s => <option key={s}>{s}</option>)}</select></label>)}
            {viewSheet !== sheet && <button className={tool} style={inputStyle} onClick={() => { setFocus(null); setActiveCustom(null); }}>Showing {viewSheet} - back to {sheet}</button>}
            <button className={tool} style={{ ...inputStyle, fontWeight: tab === 'grid' ? 700 : 400 }} onClick={() => setTab('grid')}>Cell grid</button>
            <button className={tool} style={{ ...inputStyle, fontWeight: tab === 'print' ? 700 : 400 }} onClick={showPrinted}>As printed</button>
            <span className="mx-1" />
            <button className={tool} style={inputStyle} onClick={() => setZoom(z => Math.max(MIN_ZOOM, z / 1.2))} title="Zoom out" aria-label="Zoom out"><ZoomOut className="w-3.5 h-3.5" /></button>
            <span className="text-xs w-11 text-center" style={linkStyle} data-testid="zoom">{Math.round(zoom * 100)}%</span>
            <button className={tool} style={inputStyle} onClick={() => setZoom(z => Math.min(MAX_ZOOM, z * 1.2))} title="Zoom in" aria-label="Zoom in"><ZoomIn className="w-3.5 h-3.5" /></button>
            <button className={tool} style={inputStyle} onClick={() => setZoom(1)}>Reset zoom</button>
            <button className={tool} style={inputStyle} onClick={() => fit()}>Fit to Width</button>
            <button className={tool} style={inputStyle} onClick={() => setFull(f => !f)}>
              {full ? <Minimize2 className="w-3.5 h-3.5" /> : <Maximize2 className="w-3.5 h-3.5" />}{full ? 'Exit full screen' : 'Full screen'}</button>
            <span className="ml-auto text-xs font-mono" style={{ color: 'var(--t0)' }} data-testid="cell-ref">
              {hover ? `${hover}${hoverRows.length ? ` · ${hoverNames}` : ''}` : clicked ? `Selected ${clicked}` : ''}
            </span>
          </div>
          {!view && !error && <p className="text-xs p-6 flex items-center gap-2" style={linkStyle}><Loader2 className="w-4 h-4 animate-spin" /> Drawing the template…</p>}
          {view && tab === 'print' && (
            <div className="overflow-auto rounded-lg p-2 space-y-2" style={{ background: '#d1d5db', maxHeight: full ? 'calc(100vh - 190px)' : '66vh' }}>
              {printing && <p className="text-xs p-4" style={{ color: '#111' }}>Drawing the printed page…</p>}
              {printed?.sheet === viewSheet && printed.pages.map((p, i) => <img key={i} src={`data:image/png;base64,${p}`} alt={`Printed page ${i + 1}`} style={{ width: '100%', background: '#fff' }} />)}
            </div>
          )}
          {view && (
            <div ref={scroller} className="overflow-auto rounded-lg" data-testid="sheet-scroller"
              style={{ background: '#e5e7eb', maxHeight: full ? 'calc(100vh - 190px)' : '66vh', display: tab === 'grid' ? 'block' : 'none' }}>
              <div style={{ display: 'grid', gridTemplateColumns: `${HEAD_W}px ${view.model.width * zoom}px`, gridTemplateRows: `${HEAD_H}px ${view.model.height * zoom}px`, width: HEAD_W + view.model.width * zoom }}>
                <div style={{ position: 'sticky', top: 0, left: 0, zIndex: 20, background: '#cbd5e1' }} />
                <div style={{ position: 'sticky', top: 0, zIndex: 15, background: '#e2e8f0' }}>
                  {Array.from({ length: view.cols }, (_, i) => {
                    const w = (view.model.xs[i + 1] - view.model.xs[i]) * zoom;
                    return w > 0 ? <div key={i} style={{ position: 'absolute', left: view.model.xs[i] * zoom, width: w, height: HEAD_H, borderRight: '1px solid #94a3b8', borderBottom: '1px solid #94a3b8', fontSize: 11, color: '#0f172a', display: 'flex', alignItems: 'center', justifyContent: 'center', overflow: 'hidden' }}>{colName(i + 1)}</div> : null;
                  })}
                </div>
                <div style={{ position: 'sticky', left: 0, zIndex: 10, background: '#e2e8f0' }}>
                  {Array.from({ length: view.rows }, (_, i) => {
                    const h = (view.model.ys[i + 1] - view.model.ys[i]) * zoom;
                    return h > 0 ? <div key={i} style={{ position: 'absolute', top: view.model.ys[i] * zoom, height: h, width: HEAD_W, borderRight: '1px solid #94a3b8', borderBottom: '1px solid #94a3b8', fontSize: Math.min(11, h), color: '#0f172a', display: 'flex', alignItems: 'center', justifyContent: 'center', overflow: 'hidden' }}>{i + 1}</div> : null;
                  })}
                </div>
                <div style={{ position: 'relative', background: '#fff', cursor: active || activeCustom ? 'crosshair' : 'pointer' }} data-testid="sheet"
                  onMouseMove={e => { const rc = cellAtPoint(e); setHover(rc ? anchorAt(view, rc[0], rc[1]) : null); }}
                  onMouseLeave={() => setHover(null)}
                  onClick={e => { const rc = cellAtPoint(e); if (!rc) return; const a = anchorAt(view, rc[0], rc[1]); setClicked(a); if (activeCustom) assignCustom(activeCustom, a); else if (active) assign(active, a, 'select'); }}
                  title={hover ? `${hover}${hoverRows.length ? ` - ${hoverNames}` : ''}` : undefined}>
                  {/* faint grid so that empty cells can be seen */}
                  <div style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
                    {view.model.xs.map((x, i) => <div key={`x${i}`} style={{ position: 'absolute', left: x * zoom, top: 0, bottom: 0, borderLeft: '1px dotted #d7dde5' }} />)}
                    {view.model.ys.map((y, i) => <div key={`y${i}`} style={{ position: 'absolute', top: y * zoom, left: 0, right: 0, borderTop: '1px dotted #d7dde5' }} />)}
                  </div>
                  <div style={{ width: view.model.width, height: view.model.height, transform: `scale(${zoom})`, transformOrigin: 'top left', position: 'absolute', pointerEvents: 'none' }}>
                    <SheetCells model={view.model} />
                  </div>
                  {viewSheet === sheet && table?.header_row && table.header_row <= view.rows && (
                    <div title="Revision table heading row" style={{ position: 'absolute', left: 0, width: view.model.width * zoom, top: view.model.ys[table.header_row - 1] * zoom, height: (view.model.ys[table.header_row] - view.model.ys[table.header_row - 1]) * zoom, border: '1px dashed #7c3aed', pointerEvents: 'none' }} />
                  )}
                  {Object.entries(uses).filter(([key]) => key.startsWith(`${viewSheet}!`) && key.lastIndexOf('!') === viewSheet.length).map(([key, list]) => {
                    const cell = key.slice(viewSheet.length + 1);
                    const b = boxOf(cell);
                    if (!b) return null;
                    const states = list.map(u => u.state());
                    const st: State = states.includes('conflict') ? 'conflict' : states.includes('invalid') ? 'invalid' : states.includes('confirm') ? 'confirm' : states[0];
                    const mine = list.some(u => (active && u.owner === active.key) || u.id === activeCustom);
                    return (
                      <div key={cell} data-mapped={cell} style={{ position: 'absolute', ...b, background: STATE[st].bg, border: `${mine ? 3 : 2}px solid ${STATE[st].color}`, boxSizing: 'border-box', pointerEvents: 'none' }}>
                        <span style={{ position: 'absolute', top: -1, left: -1, background: STATE[st].color, color: '#fff', fontSize: 10, lineHeight: '13px', padding: '0 4px', whiteSpace: 'nowrap', maxWidth: Math.max(60, b.width), overflow: 'hidden', textOverflow: 'ellipsis' }}>
                          {cell} · {list.map(u => u.name).join(', ')}
                        </span>
                      </div>
                    );
                  })}
                  {clicked && !uses[`${viewSheet}!${clicked}`] && boxOf(clicked) && <div style={{ position: 'absolute', ...boxOf(clicked)!, border: '2px solid #0f172a', boxSizing: 'border-box', pointerEvents: 'none' }} />}
                  {hover && boxOf(hover) && <div style={{ position: 'absolute', ...boxOf(hover)!, background: active || activeCustom ? 'rgba(37,99,235,0.2)' : 'rgba(15,23,42,0.07)', outline: active || activeCustom ? '2px solid #2563eb' : '1px solid #475569', pointerEvents: 'none' }} />}
                </div>
              </div>
            </div>
          )}
          {view && (view.protected || view.has_shapes) && (
            <p className="text-[11px]" style={linkStyle}>
              {view.protected && 'This sheet is protected in Excel; the protection is kept in the output. '}
              {view.has_shapes && 'The template has drawn shapes that the cell grid does not show - use “As printed” to see them. They are kept in the output.'}
            </p>
          )}
          {table && <p className="text-[11px]" style={linkStyle}>Revision table detected: heading in row {table.header_row} (dashed line), new entries run {table.direction === 'up' ? 'upwards' : 'downwards'}{table.entry_rows?.length ? ` - first entry row ${table.entry_rows[0]}` : ''}.</p>}
        </div>
      </div>

      {!!issues.length && <div className="space-y-1" data-testid="mapping-issues">{issues.map(i => <p key={i} className="text-xs flex gap-1.5" style={{ color: '#dc2626' }}><AlertTriangle className="w-3.5 h-3.5 flex-shrink-0" />{i}</p>)}</div>}

      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="secondary" onClick={() => { setFull(false); onPreview(); }} loading={previewing} disabled={!!previewBlocked}><Eye className="w-3.5 h-3.5" /> Preview Output</Button>
        <Button size="sm" variant="secondary" onClick={onSave} loading={saving} disabled={!!saveBlocked} title={saveBlocked || undefined}>Save Mapping Configuration</Button>
        <Button size="sm" onClick={() => { setFull(false); if (!saveBlocked) onSave(); onContinue(); }} disabled={!!issues.length || !!summary.pending}>Save Mapping and Continue</Button>
        {previewBlocked && <span className="text-xs" style={linkStyle}>To preview: {previewBlocked}</span>}
      </div>
      {(saveNote || saveBlocked) && <p className="text-xs" style={linkStyle} role="status" data-testid="save-note">{saveNote || saveBlocked}</p>}

      {ask && (
        <div className="fixed inset-0 z-[60] flex items-center justify-center p-4" style={{ background: 'rgba(0,0,0,0.45)' }}>
          <div className="rounded-2xl p-5 max-w-md space-y-3" style={card} role="dialog" aria-label="Replace cell content">
            <p className="text-sm font-bold" style={{ color: 'var(--t0)' }}>{ask.ref} already has content</p>
            <p className="text-xs" style={{ color: 'var(--t1)' }}>It holds “{ask.text.replace(/\s+/g, ' ').slice(0, 90)}”. In the generated cover sheet this is replaced by the value of <b>{ask.label}</b>. If it is a label of the template, choose the empty cell beside it instead.</p>
            <div className="flex justify-end gap-2">
              <Button size="sm" variant="secondary" onClick={() => setAsk(null)}>Choose another cell</Button>
              <Button size="sm" onClick={() => { ask.apply(); setAsk(null); }}>Use {ask.ref}</Button>
            </div>
          </div>
        </div>
      )}
      {reanalysis && (
        <div className="fixed inset-0 z-[60] flex items-center justify-center p-4" style={{ background: 'rgba(0,0,0,0.45)' }}>
          <div className="rounded-2xl p-5 max-w-md space-y-3" style={card} role="dialog" aria-label="Apply automatic mapping">
            <p className="text-sm font-bold" style={{ color: 'var(--t0)' }}>You have mapped or confirmed cells yourself</p>
            <p className="text-xs" style={{ color: 'var(--t1)' }}>Apply the automatic mapping only to fields that have no cell yet, or replace everything?</p>
            <div className="flex flex-wrap justify-end gap-2">
              <Button size="sm" variant="secondary" onClick={() => setReanalysis(null)}>Cancel</Button>
              <Button size="sm" variant="secondary" onClick={() => applyReanalysis(true)}>Replace all mappings</Button>
              <Button size="sm" onClick={() => applyReanalysis(false)}>Only unmapped fields</Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

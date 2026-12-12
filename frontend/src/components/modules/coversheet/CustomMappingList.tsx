/**
 * The engineer's own mappings in the Visual Cell Mapping panel: a mapping header name (identifies the mapping, never written),
 * the worksheet and cell it writes to, and the value. A heading in the template is just another mapping whose value is the heading.
 */
import { MousePointerClick, Plus, Trash2 } from 'lucide-react';

export interface CustomMapping { id: string; name: string; sheet: string; cell: string; value: string; confirmed: boolean }

export const FORMULA_NOTE = 'This cell contains an existing formula. The formula will be replaced with the mapped value in the generated cover sheet.';

export const newMapping = (sheet: string): CustomMapping =>
  ({ id: `c${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`, name: '', sheet, cell: '', value: '', confirmed: true });

export interface RowInfo {
  state: { text: string; color: string; bg: string };
  anchor: string | null;          // the cell that is actually written
  merged: string;                 // the merged range it belongs to, or ''
  current: string;                // what the template holds there now
  formula: boolean;
}

interface Props {
  items: CustomMapping[];
  sheets: string[];
  info: (m: CustomMapping) => RowInfo;
  selecting: string | null;
  onAdd: () => void;
  onPatch: (id: string, patch: Partial<CustomMapping>) => void;
  onCell: (id: string, ref: string) => void;
  onSelect: (id: string) => void;
  onShow: (m: CustomMapping) => void;
  onRemove: (id: string) => void;
}

const input = 'rounded-lg px-2 py-1 text-xs outline-none';
const inputStyle = { background: 'var(--s3)', color: 'var(--t0)', border: '1px solid var(--b1)' } as const;
const tool = 'rounded-lg px-2 py-1 text-xs inline-flex items-center gap-1';

export default function CustomMappingList({ items, sheets, info, selecting, onAdd, onPatch, onCell, onSelect, onShow, onRemove }: Props) {
  return (
    <div data-testid="custom-mappings">
      <p className="px-3 pt-3 text-xs font-bold" style={{ color: 'var(--t0)' }}>Custom mappings ({items.length})</p>
      {items.map((m, i) => {
        const x = info(m);
        const label = m.name.trim() || `Custom mapping ${i + 1}`;
        return (
          <div key={m.id} className="px-3 py-2.5 space-y-1.5" data-custom={label}
            style={{ borderBottom: '1px solid var(--b1)', background: selecting === m.id ? 'rgba(59,130,246,0.1)' : undefined, boxShadow: selecting === m.id ? 'inset 3px 0 0 #2563eb' : undefined }}>
            <div className="flex items-center gap-1.5">
              <input className={`${input} flex-1 min-w-0`} style={inputStyle} placeholder="Mapping header name" aria-label={`Mapping header name ${i + 1}`}
                maxLength={100} autoFocus={!m.name && !m.cell && !m.value} value={m.name} onChange={e => onPatch(m.id, { name: e.target.value })} />
              <button type="button" className={tool} style={{ color: 'var(--t2)' }} onClick={() => onRemove(m.id)} aria-label={`Remove ${label}`}>
                <Trash2 className="w-3.5 h-3.5" /> Remove</button>
            </div>
            <div className="flex items-center gap-1.5 flex-wrap">
              {sheets.length > 1 && (
                <select className={`${input} max-w-[110px]`} style={inputStyle} value={m.sheet} aria-label={`${label} worksheet`}
                  onChange={e => onPatch(m.id, { sheet: e.target.value })}>
                  {sheets.map(s => <option key={s}>{s}</option>)}
                </select>)}
              <input className={`${input} w-[74px] font-mono uppercase`} style={inputStyle} placeholder="Cell" aria-label={`${label} cell`}
                key={`${m.id}:${m.cell}`} defaultValue={m.cell}
                onBlur={e => { const v = e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ''); if (v !== m.cell) onCell(m.id, v); }}
                onKeyDown={e => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }} />
              <button type="button" className={tool} onClick={() => onSelect(m.id)}
                style={{ background: selecting === m.id ? '#2563eb' : 'var(--s3)', color: selecting === m.id ? '#fff' : 'var(--t0)', border: '1px solid var(--b1)' }}>
                <MousePointerClick className="w-3 h-3" /> Select Cell</button>
              {m.cell && !m.confirmed && (
                <button type="button" className={tool} style={{ border: '1px solid var(--b1)', color: '#15803d' }} onClick={() => onPatch(m.id, { confirmed: true })}>Confirm</button>)}
            </div>
            <input className={`${input} w-full`} style={inputStyle} placeholder="Value to write into the cell" aria-label={`${label} value`}
              value={m.value} onChange={e => onPatch(m.id, { value: e.target.value })} />
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[10px] font-bold px-1.5 py-0.5 rounded-full" style={{ color: x.state.color, background: x.state.bg }}>{x.state.text}</span>
              {x.anchor && <button type="button" className="text-[10px] underline" style={{ color: 'var(--t2)' }} onClick={() => onShow(m)}>
                {sheets.length > 1 ? `${m.sheet}!` : ''}{x.anchor}{x.merged ? ` · merged ${x.merged}` : ''}</button>}
              {x.current && !x.formula && <span className="text-[10px] truncate max-w-[170px]" style={{ color: 'var(--t2)' }} title={x.current}>now “{x.current.replace(/\s+/g, ' ').slice(0, 24)}”</span>}
            </div>
            {x.formula && <p className="text-[11px]" style={{ color: '#2563eb' }}>{FORMULA_NOTE}</p>}
          </div>
        );
      })}
      <button type="button" className="m-3 rounded-lg px-3 py-1.5 text-xs font-semibold inline-flex items-center gap-1.5" style={inputStyle} onClick={onAdd}>
        <Plus className="w-3.5 h-3.5" /> Add Custom Mapping</button>
    </div>
  );
}

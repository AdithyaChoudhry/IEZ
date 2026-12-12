/**
 * Read-only preview of the signals behind one IO_BASIS class: the actual IODB signal descriptions and I/O types of one real loop.
 * Where the loops of the class differ the engineer can look at any of them. Nothing here changes the IODB, the representative loop
 * used for IO_BASIS or the generated workbook.
 */
import { useState } from 'react';
import { X } from 'lucide-react';

export interface SignalPreview {
  loops: [string, number][];                 // [loop (or tag), index into sets]
  sets: { composition: number; signals: [string, string][]; others: [string, string][] }[];
  compositions: number[];                    // loops per hardwired composition, most frequent first
}

const IO = ['AI', 'AO', 'DI', 'DO'];

function SignalTable({ rows, caption }: { rows: [string, string][]; caption: string }) {
  return (
    <table className="w-full text-sm bg-white border border-gray-200" aria-label={caption}>
      <thead className="bg-gray-50">
        <tr>
          <th className="px-3 py-1.5 text-left font-medium text-gray-700 w-16">SI.NO</th>
          <th className="px-3 py-1.5 text-left font-medium text-gray-700">SIGNAL DESCRIPTION</th>
          <th className="px-3 py-1.5 text-left font-medium text-gray-700 w-24">I/O TYPE</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-gray-100">
        {rows.map(([io, description], i) => (
          <tr key={i}>
            <td className="px-3 py-1.5 text-gray-500">{i + 1}</td>
            <td className="px-3 py-1.5">{description || <span className="text-amber-700 italic">No description in the IODB</span>}</td>
            <td className="px-3 py-1.5 font-medium">{io || <span className="text-amber-700 italic font-normal">Not stated</span>}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

interface Props {
  type: string;
  equipment: string;
  category: string;
  basisLoop: string;                         // the loop IO_BASIS is written from ('' for field instruments)
  preview: SignalPreview;
  onClose: () => void;
}

export default function IoBasisSignals({ type, equipment, category, basisLoop, preview, onClose }: Props) {
  const { loops, sets, compositions } = preview;
  const fallback = loops.find(([, s]) => sets[s].composition === 0)?.[0] ?? '';
  const initial = loops.some(([l]) => l === basisLoop) ? basisLoop : fallback;
  const [picked, setPicked] = useState<string | null>(null);
  const loop = picked !== null && loops.some(([l]) => l === picked) ? picked : initial;
  const hit = loops.find(([l]) => l === loop);
  const set = hit ? sets[hit[1]] : null;
  const counts = IO.map((io) => [io, set ? set.signals.filter((s) => s[0] === io).length : 0] as const).filter(([, n]) => n > 0);
  const unit = category === 'instrument' ? 'loop / tag' : 'loop';
  const letter = (i: number) => (i < 26 ? String.fromCharCode(65 + i) : String(i + 1));

  return (
    <div className="bg-blue-50/40 border border-blue-200 rounded-lg p-3" data-testid="signal-preview">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-sm font-semibold text-gray-800">TYPE: {type} <span className="mx-1 text-gray-400">|</span> EQUIPMENT: {equipment}</p>
          {set && (
            <p className="text-sm text-gray-700 mt-1" data-testid="signal-summary">
              {counts.map(([io, n]) => `${io}: ${n}`).join('  |  ')}{'  |  '}<strong>Total: {set.signals.length}</strong>
            </p>
          )}
        </div>
        <button type="button" onClick={onClose} className="p-1 rounded hover:bg-blue-100 text-gray-500" aria-label="Close signal preview">
          <X className="w-4 h-4" />
        </button>
      </div>

      {!set ? (
        <p className="text-sm text-amber-700 mt-2">No signal records are available for this classification.</p>
      ) : (
        <>
          {compositions.length > 1 && (
            <p className="text-sm text-amber-800 mt-2">
              The loops of this classification are not all the same: {compositions.length} different signal compositions among {loops.length} {unit}s
              {' '}({compositions.map((n, i) => `${letter(i)}: ${n}`).join(', ')}). Choose one to inspect it.
            </p>
          )}
          <div className="flex flex-wrap items-center gap-2 mt-2 text-sm text-gray-700">
            {loops.length > 1 ? (
              <label className="flex items-center gap-2">
                Showing {unit}
                <select className="border border-gray-300 rounded px-2 py-1 text-sm max-w-[18rem] bg-white" value={loop}
                  onChange={(e) => setPicked(e.target.value)} aria-label="Loop to preview">
                  {compositions.map((n, i) => (
                    <optgroup key={i} label={compositions.length > 1 ? `Composition ${letter(i)} (${n} ${unit}${n > 1 ? 's' : ''})` : `${n} ${unit}s`}>
                      {loops.filter(([, s]) => sets[s].composition === i).map(([l]) => (
                        <option key={l} value={l}>{l}{l === basisLoop ? ' (used in IO_BASIS)' : ''}</option>
                      ))}
                    </optgroup>
                  ))}
                </select>
              </label>
            ) : <span>Showing {unit} {loop}</span>}
            <span className="text-xs text-gray-500">Preview only - this does not change the loop used for IO_BASIS.</span>
          </div>

          <div className="mt-2 max-h-72 overflow-auto"><SignalTable rows={set.signals} caption="Signals" /></div>

          {category === 'instrument' && (
            <p className="text-xs text-gray-500 mt-2">These are the IODB descriptions. The IO_BASIS sheet writes input signals of a field instrument as “{equipment} Feedback”.</p>
          )}

          {set.others.length > 0 && (
            <details className="mt-2 text-sm">
              <summary className="cursor-pointer text-gray-700">
                {set.others.length} more signal{set.others.length > 1 ? 's' : ''} recorded for this {unit}, not part of IO_BASIS (not hardwired I/O)
              </summary>
              <div className="mt-2 max-h-56 overflow-auto"><SignalTable rows={set.others} caption="Signals not part of IO_BASIS" /></div>
            </details>
          )}
        </>
      )}
    </div>
  );
}

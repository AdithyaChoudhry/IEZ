/**
 * ColumnOrder - arrange the selected columns of the Instrument List / I/O List. The generated Excel and PDF have the
 * columns left to right exactly in this order. Drag a row, type its position, move it first / last, or swap two.
 */
import { useState } from 'react';
import { ArrowDown, ArrowDownToLine, ArrowLeftRight, ArrowUp, ArrowUpToLine, GripVertical, ListOrdered } from 'lucide-react';
import Card from './Card';

/** Keeps the arranged order when the ticks change: columns already chosen stay put, newly ticked ones go to the end. */
export const keepOrder = (previous: string[], next: string[]): string[] => [
  ...previous.filter((c) => next.includes(c)),
  ...next.filter((c) => !previous.includes(c)),
];

export default function ColumnOrder({ columns, onChange }: { columns: string[]; onChange: (columns: string[]) => void }) {
  const [dragged, setDragged] = useState<string | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [swapping, setSwapping] = useState<string | null>(null);

  if (columns.length < 2) return null;

  const move = (name: string, to: number) => {
    const rest = columns.filter((c) => c !== name);
    rest.splice(Math.max(0, Math.min(to, rest.length)), 0, name);
    onChange(rest);
  };

  const swap = (name: string) => {
    if (swapping === null || !columns.includes(swapping)) { setSwapping(name); return; }
    if (swapping !== name) onChange(columns.map((c) => (c === swapping ? name : c === name ? swapping : c)));
    setSwapping(null);
  };

  const button = 'p-1 rounded hover:bg-gray-100 text-gray-500 disabled:opacity-30 disabled:hover:bg-transparent';

  return (
    <Card title="Column Order" icon={ListOrdered}
      description="Top of this list = first (left-most) column in the Excel and PDF. Drag a row, change its number, use the arrows, or swap two columns.">
      {swapping && columns.includes(swapping) && (
        <p className="text-sm text-blue-600 mb-2">
          Now press the swap button of the column to exchange with <strong>{swapping}</strong>, or press it again to cancel.
        </p>
      )}
      <ol className="max-h-80 overflow-y-auto border border-gray-200 rounded-lg divide-y divide-gray-100" data-testid="column-order">
        {columns.map((name, i) => (
          <li key={name} draggable data-column={name}
            onDragStart={(e) => { setDragged(name); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', name); }}
            onDragOver={(e) => { if (dragged) { e.preventDefault(); setOver(name); } }}
            onDrop={(e) => { e.preventDefault(); if (dragged && dragged !== name) move(dragged, i); setDragged(null); setOver(null); }}
            onDragEnd={() => { setDragged(null); setOver(null); }}
            className={`flex items-center gap-2 px-2 py-1 text-sm cursor-move ${
              swapping === name ? 'bg-blue-50' : over === name && dragged !== name ? 'bg-primary-50' : dragged === name ? 'opacity-50' : 'hover:bg-gray-50'
            }`}>
            <GripVertical className="w-4 h-4 text-gray-300 flex-shrink-0" />
            <select value={i} onChange={(e) => move(name, Number(e.target.value))} aria-label={`Position of ${name}`}
              className="w-16 flex-shrink-0 text-xs border border-gray-300 rounded px-1 py-0.5 text-gray-700 bg-white">
              {columns.map((_, n) => <option key={n} value={n}>{n + 1}</option>)}
            </select>
            <span className="flex-1 truncate text-gray-700">{name}</span>
            <button type="button" className={button} disabled={i === 0} onClick={() => move(name, 0)} title="Move to first" aria-label={`Move ${name} to first`}><ArrowUpToLine className="w-4 h-4" /></button>
            <button type="button" className={button} disabled={i === 0} onClick={() => move(name, i - 1)} title="Move up" aria-label={`Move ${name} up`}><ArrowUp className="w-4 h-4" /></button>
            <button type="button" className={button} disabled={i === columns.length - 1} onClick={() => move(name, i + 1)} title="Move down" aria-label={`Move ${name} down`}><ArrowDown className="w-4 h-4" /></button>
            <button type="button" className={button} disabled={i === columns.length - 1} onClick={() => move(name, columns.length - 1)} title="Move to last" aria-label={`Move ${name} to last`}><ArrowDownToLine className="w-4 h-4" /></button>
            <button type="button" className={`${button} ${swapping === name ? '!text-blue-600 bg-blue-100' : ''}`} onClick={() => swap(name)} title="Swap with another column" aria-label={`Swap ${name}`}><ArrowLeftRight className="w-4 h-4" /></button>
          </li>
        ))}
      </ol>
    </Card>
  );
}

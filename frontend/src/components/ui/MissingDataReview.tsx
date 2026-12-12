/**
 * Missing Data Review (Instrument List and I/O List generators).
 * Lists every blank cell of the table that would be generated from the current IODB, columns and filters, and lets the engineer
 * choose columns whose blank cells are written as TBA. The choice is a list of operations held by the generator page and sent with
 * "Generate"; only blank cells are ever filled, so undoing an operation returns exactly those cells to blank. Nothing is stored.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import api from '@/services/api';
import Card from './Card';
import Button from './Button';
import Alert from './Alert';

interface Review {
  total_records: number;
  selected_columns: string[];
  total_blank_cells: number;
  records_with_blanks: number;
  columns: { name: string; count: number; records: number[] }[];
  records: { row: number; tag: string; loop: string; signal: string; io: string }[];
}

interface Props {
  endpoint: string;                                   // '/io-list/missing' | '/instrument-list/missing'
  iodbFile: File;
  columns: string[];
  filters: Record<string, string[]>;
  operations: string[][];                             // columns added by each "Apply TBA"
  onOperationsChange: (next: string[][]) => void;
  showSignal?: boolean;                               // I/O List: several signal records share one tag
  onGenerate: () => void;
  generating: boolean;
  generateLabel: string;
}

const PAGE = 50;
const n = (v: number) => v.toLocaleString('en-IN');
const cells = (v: number) => `${n(v)} blank cell${v === 1 ? '' : 's'}`;
const cols = (v: number) => `${n(v)} column${v === 1 ? '' : 's'}`;

export default function MissingDataReview({
  endpoint, iodbFile, columns, filters, operations, onOperationsChange, showSignal, onGenerate, generating, generateLabel,
}: Props) {
  const [data, setData] = useState<Review | null>(null);
  const [dataKey, setDataKey] = useState('');         // inputs behind the review on screen
  const [error, setError] = useState<string | null>(null);
  const [checked, setChecked] = useState<string[]>([]);
  const [message, setMessage] = useState('');
  const [tag, setTag] = useState('');
  const [column, setColumn] = useState('');
  const [page, setPage] = useState(0);
  const seq = useRef(0);

  // What decides the cells: the file, the filters and which columns are selected (their order only changes the listing).
  const file = useRef({ f: iodbFile, id: 0 });
  if (file.current.f !== iodbFile) file.current = { f: iodbFile, id: file.current.id + 1 };
  const datasetKey = JSON.stringify([file.current.id, [...columns].sort(), filters]);
  const requestKey = JSON.stringify([datasetKey, columns]);

  useEffect(() => {
    const mine = ++seq.current;                       // an answer still on the way belongs to earlier inputs
    if (columns.length === 0) { setData(null); setError(null); return undefined; }
    const timer = window.setTimeout(async () => {
      setError(null);
      const fd = new FormData();
      fd.append('iodb_file', iodbFile);
      fd.append('selected_columns', JSON.stringify(columns));
      fd.append('filters', JSON.stringify(filters));
      try {
        const r = await api.post<Review>(endpoint, fd, { headers: { 'Content-Type': 'multipart/form-data' } });
        if (mine === seq.current) { setData(r.data); setDataKey(requestKey); setPage(0); }
      } catch (e: any) {
        if (mine === seq.current) { setData(null); setError(e.response?.data?.detail || 'The missing data could not be reviewed'); }
      }
    }, 500);
    return () => window.clearTimeout(timer);
    /* eslint-disable-next-line react-hooks/exhaustive-deps */
  }, [requestKey]);

  const lastDataset = useRef(datasetKey);
  useEffect(() => {
    if (lastDataset.current === datasetKey) return;
    lastDataset.current = datasetKey;
    setChecked([]);
    setColumn('');
    if (operations.length) {
      onOperationsChange([]);
      setMessage('The output data changed, so the TBA filling was cleared. Please review the missing data again.');
    } else {
      setMessage('');
    }
    /* eslint-disable-next-line react-hooks/exhaustive-deps */
  }, [datasetKey]);

  const stale = !data || dataKey !== requestKey;
  const filled = useMemo(() => new Set(operations.flat()), [operations]);
  const filledCells = (data?.columns || []).reduce((s, c) => s + (filled.has(c.name) ? c.count : 0), 0);
  const remaining = (data?.total_blank_cells || 0) - filledCells;
  const open = useMemo(() => (data?.columns || []).filter((c) => !filled.has(c.name)), [data, filled]);
  const openRecords = useMemo(() => new Set(open.flatMap((c) => c.records)).size, [open]);

  // one entry per remaining blank cell, record by record in the order of the list
  const entries = useMemo(() => {
    const byRecord: string[][] = (data?.records || []).map(() => []);
    open.forEach((c) => c.records.forEach((i) => byRecord[i].push(c.name)));
    return byRecord.flatMap((names, record) => names.map((name) => ({ record, name })));
  }, [data, open]);
  const shown = useMemo(() => {
    const q = tag.trim().toLowerCase();
    return entries.filter((e) => (!column || e.name === column) && (!q || (data!.records[e.record].tag || '').toLowerCase().includes(q)));
  }, [entries, tag, column, data]);
  const pages = Math.max(1, Math.ceil(shown.length / PAGE));
  const at = Math.min(page, pages - 1);

  const chosen = checked.filter((c) => open.some((o) => o.name === c));
  const last = operations[operations.length - 1];
  const lastCells = last ? (data?.columns || []).reduce((s, c) => s + (last.includes(c.name) ? c.count : 0), 0) : 0;

  const apply = () => {
    const count = open.reduce((s, c) => s + (chosen.includes(c.name) ? c.count : 0), 0);
    onOperationsChange([...operations, chosen]);
    setMessage(`TBA applied successfully to ${cells(count)} across ${n(chosen.length)} selected column${chosen.length === 1 ? '' : 's'}.`);
    setChecked([]);
    if (chosen.includes(column)) setColumn('');
    setPage(0);
  };
  const undo = () => {
    onOperationsChange(operations.slice(0, -1));
    setMessage(`Undone: ${cells(lastCells)} in ${cols(last.length)} are blank again.`);
    setPage(0);
  };

  const summary: [string, number][] = [
    ['Total output records', data?.total_records || 0],
    ['Selected output columns', data?.selected_columns.length || 0],
    ['Original blank cells', data?.total_blank_cells || 0],
    ['Filled with TBA', filledCells],
    ['Remaining blank cells', remaining],
    ['Records with missing data', openRecords],
    ['Columns with missing data', open.length],
  ];
  const heads = ['SI.NO', 'Tag number', ...(showSignal ? ['Loop number', 'Signal description', 'I/O type'] : []), 'List row', 'Column name', 'Current value'];

  return (
    <Card
      title="Missing Data Review"
      description="Blank cells of the data that will be generated, with the current columns and filters. Filling them with TBA is optional and applies only to this output; the IODB is not changed."
    >
      <div data-testid="missing-review">
        {error && <Alert variant="error">{error}</Alert>}
        {stale && !error && columns.length > 0 && <p className="text-sm mb-3 text-blue-700">Reviewing the output data…</p>}
        {columns.length === 0 && <p className="text-sm text-gray-500">Select at least one column to review.</p>}

        {data && (
          <div className={stale ? 'opacity-50 pointer-events-none' : ''}>
            {message && <p className="text-sm mb-3 text-blue-700" role="status" data-testid="missing-message">{message}</p>}

            <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-7 gap-2 mb-4" data-testid="missing-summary">
              {summary.map(([label, value]) => (
                <div key={label} className="border border-gray-200 rounded-lg px-3 py-2">
                  <p className="text-xs text-gray-500 leading-tight">{label}</p>
                  <p className="text-lg font-semibold text-gray-800">{n(value)}</p>
                </div>
              ))}
            </div>

            {data.total_blank_cells === 0 ? (
              <p className="text-sm text-green-700">No blank cells identified in the selected output data.</p>
            ) : (
              <>
                <div className="flex flex-wrap gap-2 mb-2">
                  <Button type="button" size="sm" variant="secondary" disabled={open.length === 0} onClick={() => setChecked(open.map((c) => c.name))}>
                    Select All Columns
                  </Button>
                  <Button type="button" size="sm" variant="secondary" disabled={chosen.length === 0} onClick={() => setChecked([])}>
                    Deselect All Columns
                  </Button>
                  <Button type="button" size="sm" disabled={chosen.length === 0} onClick={apply}>Apply TBA to Selected Columns</Button>
                  <Button type="button" size="sm" variant="secondary" disabled={!last} onClick={undo}>
                    {last ? `Undo TBA (last: ${cols(last.length)}, ${n(lastCells)} cells)` : 'Undo TBA'}
                  </Button>
                </div>

                <div className="border border-gray-200 rounded-lg overflow-auto max-h-72 mb-4">
                  <table className="w-full text-sm">
                    <thead className="bg-gray-50 sticky top-0">
                      <tr>
                        {['Select', 'Column name', 'Blank cell count'].map((h) => (
                          <th key={h} className="px-3 py-2 text-left font-medium text-gray-700">{h}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-200">
                      {data.columns.map((c) => {
                        const done = filled.has(c.name);
                        return (
                          <tr key={c.name}>
                            <td className="px-3 py-1.5 w-16">
                              <input type="checkbox" aria-label={`Fill ${c.name} with TBA`} disabled={done}
                                checked={!done && checked.includes(c.name)}
                                onChange={(e) => setChecked((p) => (e.target.checked ? [...p, c.name] : p.filter((x) => x !== c.name)))} />
                            </td>
                            <td className="px-3 py-1.5 text-gray-800">{c.name}</td>
                            <td className="px-3 py-1.5 text-gray-700">
                              {done ? <span className="text-green-700">0 — {n(c.count)} filled with TBA</span> : n(c.count)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                <div className="flex flex-wrap items-center gap-2 mb-2">
                  <input type="search" value={tag} placeholder="Search tag number" aria-label="Search tag number"
                    onChange={(e) => { setTag(e.target.value); setPage(0); }} className="border border-gray-300 rounded px-2 py-1 text-sm" />
                  <select value={column} aria-label="Filter by column name" onChange={(e) => { setColumn(e.target.value); setPage(0); }}
                    className="border border-gray-300 rounded px-2 py-1 text-sm max-w-xs">
                    <option value="">All columns with blank cells</option>
                    {open.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
                  </select>
                  <div className="ml-auto flex items-center gap-2 text-sm text-gray-600">
                    <span data-testid="missing-count">{n(shown.length)} entr{shown.length === 1 ? 'y' : 'ies'}</span>
                    <button type="button" aria-label="Previous page" disabled={at === 0} onClick={() => setPage(at - 1)}
                      className="p-1 rounded hover:bg-gray-100 disabled:opacity-40"><ChevronLeft className="w-4 h-4" /></button>
                    <span>Page {n(at + 1)} of {n(pages)}</span>
                    <button type="button" aria-label="Next page" disabled={at >= pages - 1} onClick={() => setPage(at + 1)}
                      className="p-1 rounded hover:bg-gray-100 disabled:opacity-40"><ChevronRight className="w-4 h-4" /></button>
                  </div>
                </div>
                <div className="border border-gray-200 rounded-lg overflow-auto max-h-96">
                  <table className="w-full text-sm" data-testid="missing-table">
                    <thead className="bg-gray-50 sticky top-0">
                      <tr>{heads.map((h) => <th key={h} className="px-3 py-2 text-left font-medium text-gray-700 whitespace-nowrap">{h}</th>)}</tr>
                    </thead>
                    <tbody className="divide-y divide-gray-200">
                      {shown.slice(at * PAGE, (at + 1) * PAGE).map((e, i) => {
                        const r = data.records[e.record];
                        return (
                          <tr key={`${r.row}|${e.name}`} className="hover:bg-gray-50">
                            <td className="px-3 py-1.5 text-gray-400 text-xs">{n(at * PAGE + i + 1)}</td>
                            <td className="px-3 py-1.5 whitespace-nowrap">{r.tag || <span className="text-amber-700">(no tag number)</span>}</td>
                            {showSignal && (
                              <>
                                <td className="px-3 py-1.5 whitespace-nowrap">{r.loop}</td>
                                <td className="px-3 py-1.5">{r.signal}</td>
                                <td className="px-3 py-1.5">{r.io}</td>
                              </>
                            )}
                            <td className="px-3 py-1.5">{r.row}</td>
                            <td className="px-3 py-1.5">{e.name}</td>
                            <td className="px-3 py-1.5 text-gray-400">Blank</td>
                          </tr>
                        );
                      })}
                      {shown.length === 0 && (
                        <tr><td colSpan={heads.length} className="px-3 py-6 text-center text-gray-400">
                          {entries.length === 0 ? 'No blank cells remain.' : 'No entry matches the search.'}
                        </td></tr>
                      )}
                    </tbody>
                  </table>
                </div>
                {remaining > 0 && (
                  <p className="text-sm mt-3 text-amber-800" data-testid="missing-remaining">
                    The selected output contains {n(remaining)} remaining blank cell{remaining === 1 ? '' : 's'}. You may proceed with
                    document generation or apply TBA to additional columns.
                  </p>
                )}
              </>
            )}
          </div>
        )}
        <Button type="button" className="mt-4" onClick={onGenerate} loading={generating} disabled={columns.length === 0}>{generateLabel}</Button>
      </div>
    </Card>
  );
}

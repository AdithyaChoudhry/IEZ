/** Process DB columns as check boxes, under their template group headings. */
import { muted, strong } from './shared';

export default function ColumnChecklist({ title, headings, groups, checked, onToggle, locked = false }: {
  title?: string; headings: string[]; groups?: Record<string, string>; checked: (h: string) => boolean;
  onToggle?: (h: string) => void; locked?: boolean;
}) {
  const sections: [string, string[]][] = [];
  headings.forEach((h) => {
    const name = groups?.[h] || '';
    const last = sections[sections.length - 1];
    if (last && last[0] === name) last[1].push(h); else sections.push([name, [h]]);
  });
  return (
    <div>
      {title && <p className="text-sm font-semibold mb-2" style={strong}>{title}</p>}
      <div className="max-h-72 overflow-auto pr-1">
        {headings.length === 0 && <p className="text-sm" style={muted}>No column to show.</p>}
        {sections.map(([name, list]) => (
          <div key={name + list[0]} className="mb-2">
            {name && <p className="text-[11px] font-semibold uppercase tracking-wider mb-1" style={{ color: 'var(--em-lt)' }}>{name}</p>}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-4">
              {list.map((h) => (
                <label key={h} className={`flex items-center gap-2 py-1 text-sm ${locked ? '' : 'cursor-pointer'}`} style={strong}>
                  <input type="checkbox" checked={checked(h)} disabled={locked} onChange={() => onToggle?.(h)} />{h}
                </label>))}
            </div>
          </div>))}
      </div>
    </div>
  );
}

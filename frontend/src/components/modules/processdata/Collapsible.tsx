/** A drop-down section with an accent-coloured arrow. */
import type { ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';
import { strong } from './shared';

export default function Collapsible({ title, badge, children }: { title: string; badge?: string; children: ReactNode }) {
  return (
    <details className="group rounded-xl mb-3 overflow-hidden" style={{ border: '1px solid var(--b2)', background: 'var(--s1)' }}>
      <summary className="flex items-center gap-3 px-4 py-3 cursor-pointer select-none list-none [&::-webkit-details-marker]:hidden">
        <span className="w-7 h-7 rounded-lg flex items-center justify-center flex-shrink-0" style={{ background: 'var(--em-dim)' }}>
          <ChevronDown className="w-4 h-4 transition-transform duration-200 -rotate-90 group-open:rotate-0" style={{ color: 'var(--em)' }} />
        </span>
        <span className="text-base font-semibold flex-1" style={strong}>{title}</span>
        {badge && <span className="text-xs font-semibold rounded-full px-2.5 py-1 whitespace-nowrap" style={{ background: 'var(--em-dim)', color: 'var(--em-lt)' }}>{badge}</span>}
      </summary>
      <div className="px-4 pb-4 pt-3" style={{ borderTop: '1px solid var(--b1)', background: 'var(--s2)' }}>{children}</div>
    </details>
  );
}

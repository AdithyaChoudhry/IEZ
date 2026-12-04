/** A small confirmation dialog over the page. Escape or Cancel closes it without doing anything. */
import { useEffect, type ReactNode } from 'react';

export default function Dialog({ title, children, actions, onCancel }: {
  title: string; children: ReactNode; actions: ReactNode; onCancel: () => void;
}) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') onCancel(); };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [onCancel]);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" style={{ background: 'rgba(0,0,0,0.55)' }}>
      <div role="dialog" aria-modal="true" aria-label={title} className="rounded-2xl p-5 w-full max-w-lg max-h-full overflow-auto space-y-3"
           style={{ background: 'var(--s1)', border: '1px solid var(--b2)', color: 'var(--t0)' }}>
        <h2 className="text-lg font-bold">{title}</h2>
        <div className="text-sm space-y-2" style={{ color: 'var(--t1)' }}>{children}</div>
        <div className="flex flex-wrap justify-end gap-2 pt-1">{actions}</div>
      </div>
    </div>
  );
}

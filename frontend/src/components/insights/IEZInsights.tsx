/**
 * iEZ Insights: engineering knowledge while you wait, in a card at the side so the page stays visible and usable.
 * Mounted once for the whole application: it appears when a server operation of the page on screen has run for three
 * seconds and leaves as soon as that operation ends. A new fact comes every eight seconds. It only watches
 * (services/processing); generation, polling and downloads never wait for it.
 */
import { CSSProperties, useEffect, useState, useSyncExternalStore } from 'react';
import { useLocation } from 'react-router-dom';
import { ArrowRight, X } from 'lucide-react';
import { InstrumentationFact } from '@/data/instrumentationFacts';
import { factById, nextFact } from '@/services/factSelector';
import { Operation, foreground, processing } from '@/services/processing';
import InsightsCloud from './InsightsCloud';
import './iez-insights.css';

export const SHOW_AFTER_MS = 3000;
/** The next fact comes by itself after this long; pressing Next Fact starts the time again. */
export const ROTATE_MS = 8000;
const EXIT_MS = 200;

/** Words that settle into place one after another; the text itself never moves afterwards. */
function Reveal({ text, from, step = 22 }: { text: string; from: number; step?: number }) {
  return <>{text.split(' ').map((word, i) => (
    <span key={i}><span className="iz-word" style={{ '--d': `${from + i * step}ms` } as CSSProperties}>{word}</span>{' '}</span>))}</>;
}

export default function IEZInsights() {
  const { pathname } = useLocation();
  const operations = useSyncExternalStore(processing.subscribe, processing.list);
  const [, setTick] = useState(0);
  const [shown, setShown] = useState<{ op: Operation; fact: InstrumentationFact; leaving: boolean } | null>(null);

  useEffect(() => { processing.leave(pathname); }, [pathname]);
  // the clock runs only while something is being processed
  useEffect(() => {
    if (!operations.length) return;
    const t = window.setInterval(() => { processing.prune(); setTick((n) => n + 1); }, 200);
    return () => window.clearInterval(t);
  }, [operations.length]);

  const now = Date.now();
  const current = foreground(operations, pathname, now, SHOW_AFTER_MS);
  const fact = current?.factId ? factById(current.factId) : undefined;
  // one fact per operation, chosen when its card first appears
  useEffect(() => { if (current && !current.factId) processing.setFact(current.id, nextFact(current.module).id); }, [current?.id, current?.factId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (current && fact) setShown({ op: current, fact, leaving: false });
    else setShown((s) => (s && !s.leaving ? { ...s, leaving: true } : s));
  }, [current, fact]);
  useEffect(() => {
    if (!shown?.leaving) return;
    const t = window.setTimeout(() => setShown(null), EXIT_MS);
    return () => window.clearTimeout(t);
  }, [shown?.leaving]);

  const open = !!shown && !shown.leaving;
  useEffect(() => {
    if (!open) return;
    document.body.dataset.insights = 'open';                          // the card carries the progress bar meanwhile
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') processing.dismiss(pathname); };
    window.addEventListener('keydown', key);
    return () => { delete document.body.dataset.insights; window.removeEventListener('keydown', key); };
  }, [open, pathname]);

  const onScreen = open ? `${shown.op.id} ${shown.fact.id}` : '';
  useEffect(() => {
    if (!onScreen || !shown) return;
    const { id, module } = shown.op;
    const t = window.setTimeout(() => processing.setFact(id, nextFact(module).id), ROTATE_MS);
    return () => window.clearTimeout(t);
  }, [onScreen]); // eslint-disable-line react-hooks/exhaustive-deps

  // a card of the previous page is never drawn on the next one
  if (!shown || shown.op.route !== pathname) return null;
  const { op, fact: f, leaving } = shown;
  const seconds = Math.max(0, Math.floor((now - op.started) / 1000));
  const uploading = op.percent !== null;
  const status = uploading ? 'Uploading your file' : op.label;

  return (
    <div className={`iz-insights ${leaving ? 'iz-leaving' : ''}`} data-testid="iez-insights">
      <section className="iz-card" role="dialog" aria-modal="false" aria-labelledby="iz-heading">
        <header className="iz-top">
          <span className="iz-brand"><span className="iz-dot" aria-hidden="true" />iEZ INSIGHTS</span>
          <button type="button" className="iz-close" aria-label="Close iEZ Insights (processing continues)" title="Close (processing continues)"
                  onClick={() => processing.dismiss(pathname)}><X className="w-4 h-4" /></button>
        </header>
        <InsightsCloud />
        <h2 id="iz-heading" className="iz-heading"><Reveal text="Here’s an interesting fact" from={180} step={55} /></h2>
        <p className="iz-sub">Engineering knowledge while you wait.</p>

        <div className="iz-fact" key={f.id} aria-live="polite" data-testid="iez-fact" data-fact={f.id}>
          <p className="iz-category">{f.category}</p>
          <h3 className="iz-title"><Reveal text={f.title} from={320} step={45} /></h3>
          <p className="iz-text"><Reveal text={f.fact} from={460} /></p>
          <p className="iz-reference"><b>Reference:</b> {f.reference}{f.basis === 'application' && <span className="iz-basis">Application guidance</span>}</p>
        </div>

        <div className="iz-progress">
          <div className="iz-status">
            <span role="status">{status}…</span>
            <span aria-hidden="true">{uploading ? `${op.percent}%` : `${seconds} s`}</span>
          </div>
          <div className="iz-bar" role="progressbar" aria-label={status} aria-valuemin={0} aria-valuemax={100} aria-valuenow={op.percent ?? undefined}>
            {uploading ? <span className="iz-bar-real" style={{ width: `${op.percent}%` }} /> : <span className="iz-bar-flow" />}
          </div>
          {op.stage && !uploading && <p className="iz-stage-text">{op.stage}</p>}
        </div>

        <footer className="iz-foot">
          <span>Fact {String(f.number).padStart(3, '0')}</span>
          <button type="button" className="iz-next" onClick={() => processing.setFact(op.id, nextFact(op.module).id)}>
            Next Fact<ArrowRight className="w-4 h-4" />
          </button>
        </footer>
        <p className="iz-note">Engineering insight — verify applicable standards, project specifications and manufacturer requirements.</p>
      </section>
    </div>
  );
}

/** Decorative instrumentation network around the fact card (illustrative line art, not certified P&ID symbols). */
import { CSSProperties, ReactNode, memo } from 'react';

const Bubble = ({ tag, panel }: { tag: string; panel?: boolean }) => (
  <svg viewBox="0 0 64 64" width="58" height="58"><circle cx="32" cy="32" r="24" />{panel && <path d="M8 32h48" />}
    <text x="32" y={panel ? 27 : 37}>{tag}</text></svg>);

const SYMBOLS: { name: string; x: number; y: number; art: ReactNode }[] = [
  { name: 'pressure', x: 14, y: 9, art: <Bubble tag="PT" /> },
  { name: 'flow', x: 84, y: 11, art: <Bubble tag="FT" /> },
  { name: 'level', x: 87, y: 76, art: <Bubble tag="LT" panel /> },
  { name: 'temperature', x: 29, y: 92, art: <Bubble tag="TT" /> },
  { name: 'plc', x: 6, y: 38, art: (
    <svg viewBox="0 0 96 64" width="86" height="58"><rect x="4" y="8" width="88" height="48" rx="5" /><path d="M20 8v48M36 8v48M52 8v48" />
      <circle cx="12" cy="18" r="2.5" /><circle cx="28" cy="18" r="2.5" /><circle cx="44" cy="18" r="2.5" /><text x="72" y="37">PLC</text></svg>) },
  { name: 'gauge', x: 94, y: 43, art: (
    <svg viewBox="0 0 64 72" width="58" height="66"><circle cx="32" cy="28" r="23" /><path d="M15 38a19 19 0 1 1 34 0M32 28l11-11M32 51v13M24 64h16" />
      <circle cx="32" cy="28" r="2.5" /></svg>) },
  { name: 'valve', x: 11, y: 73, art: (
    <svg viewBox="0 0 80 66" width="76" height="62"><path d="M8 36v22L40 47zM72 36v22L40 47zM40 47V24M24 24a16 16 0 0 1 32 0zM0 47h8M72 47h8" /></svg>) },
  { name: 'junction', x: 72, y: 93, art: (
    <svg viewBox="0 0 80 52" width="70" height="46"><rect x="14" y="6" width="52" height="40" rx="3" /><path d="M0 18h14M0 34h14M66 26h14M26 16v20M36 16v20M46 16v20M56 16v20" /></svg>) },
  { name: 'thermowell', x: 69, y: 6, art: (
    <svg viewBox="0 0 40 72" width="34" height="62"><path d="M12 4h16v14H12zM6 18h28v7H6zM15 25v36a5 5 0 0 0 10 0V25M20 30v28" /></svg>) },
  { name: 'wave', x: 36, y: 6, art: (
    <svg viewBox="0 0 150 40" width="140" height="38"><path className="iz-wave" d="M2 20q12-22 25 0t25 0 25 0 25 0 25 0 21 0" /></svg>) },
];

// signal lines from the symbols towards the card, in the 1120 x 720 units of the full-size stage
const LINKS = ['M157 65 H302 V173', 'M941 79 H818 V173', 'M67 274 H269', 'M1053 310 H851', 'M123 526 H202 V432 H291', 'M974 547 H896 V446 H829',
  'M325 662 V590', 'M806 670 V590'];

function InsightsCloud() {
  return (
    <div className="iz-cloud" aria-hidden="true">
      <div className="iz-grid" />
      <svg className="iz-links" viewBox="0 0 1120 720" preserveAspectRatio="none">
        {LINKS.map((d, i) => (
          <g key={d} style={{ '--i': i } as CSSProperties}><path className="iz-link" d={d} /><path className="iz-pulse" d={d} pathLength={100} /></g>))}
      </svg>
      {SYMBOLS.map((s, i) => (
        <div key={s.name} className="iz-symbol" style={{ left: `${s.x}%`, top: `${s.y}%`, '--i': i } as CSSProperties}>
          <div className="iz-float">{s.art}</div>
        </div>))}
      {Array.from({ length: 16 }, (_, i) => (
        <span key={i} className="iz-particle" style={{ left: `${(i * 61 + 7) % 100}%`, top: `${(i * 37 + 13) % 100}%`, '--i': i } as CSSProperties} />))}
    </div>
  );
}
export default memo(InsightsCloud);

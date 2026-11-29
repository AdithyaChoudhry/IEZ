/** The animated instrumentation strip of the fact card (illustrative line art, not certified P&ID symbols). */
import { CSSProperties, ReactNode, memo } from 'react';

const bubble = (tag: string, panel?: boolean) => (
  <><circle r="17" />{panel && <path d="M-17 0H17" />}<text y={panel ? -4 : 4.5}>{tag}</text></>);

const SYMBOLS: { name: string; x: number; art: ReactNode }[] = [
  { name: 'pressure', x: 28, art: bubble('PT') },
  { name: 'valve', x: 104, art: (
    <><rect x="-20" y="-17" width="40" height="34" rx="8" className="iz-back" /><path d="M-17-3v16L0 5zM17-3v16L0 5zM0 5V-7M-9-7a9 9 0 0 1 18 0z" /></>) },
  { name: 'gauge', x: 180, art: <><circle r="17" /><path d="M-9 7a12 12 0 1 1 18 0M0 0l7-7" /><circle r="1.8" /></> },
  { name: 'flow', x: 256, art: bubble('FT') },
  { name: 'level', x: 332, art: bubble('LT', true) },
];

function InsightsCloud() {
  return (
    <div className="iz-cloud" aria-hidden="true">
      <svg viewBox="0 0 360 56">
        <path className="iz-link" d="M8 28H352" />
        <path className="iz-pulse" d="M8 28H352" pathLength={100} />
        {[66, 142, 218, 294].map((x, i) => (
          <circle key={x} className="iz-spark" cx={x} cy={i % 2 ? 40 : 16} r="2" style={{ '--i': i } as CSSProperties} />))}
        {SYMBOLS.map((s, i) => (
          <g key={s.name} transform={`translate(${s.x} 28)`}>
            <g className="iz-symbol" style={{ '--i': i } as CSSProperties}><g className="iz-float">{s.art}</g></g>
          </g>))}
      </svg>
    </div>
  );
}
export default memo(InsightsCloud);

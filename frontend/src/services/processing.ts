/**
 * Which server operations are running right now (generation, analysis, validation, consolidation), seen from the API client.
 * One operation lives from its first request until the output is ready: a plain request ends with its response, a background
 * job ends when a status poll reports it finished. Nothing here sends, delays or changes a request.
 */
import type { InsightModule } from '@/data/instrumentationFacts';

export interface Operation {
  id: string;
  route: string;
  module: InsightModule;
  started: number;
  /** Real upload progress (0-99) while a file is being sent; null once the server is working. */
  percent: number | null;
  /** The server's own description of the current step, when it gives one. */
  stage: string;
  jobKey: string;
  inFlight: boolean;
  touched: number;
  /** The page stopped polling (left, cancelled or timed out): hidden until a poll shows it is still running. */
  idle: boolean;
  /** The user closed the card, or left the page that started the operation: the card does not return. */
  dismissed: boolean;
  factId: string;
  /** What is going on, for the card's status line. */
  label: string;
}

// Computation and output preparation only: never forms, approvals, sign-in or editors.
const WORK: RegExp[] = [
  /^\/validator\/(columns|validate|compare)$/,
  /^\/shared-iodb$/,
  /^\/(instrument-list|io-list)\/(analyze|generate|basis)$/,
  /^\/sop-datasheet\/(library\/analyze-iodb|extract-spec|validate|generate)$/,
  /^\/sdie\/(extract|generate|map-to-template)$/,
  /^\/lt-radar\/(tags|iodb-lookup|ai-extract|validate|generate)$/,
  /^\/tbe\/(analyze|match|generate|offer\/analyze|offer\/generate)$/,
  /^\/coversheet\/(preview|generate)$/,
  /^\/coversheet\/(template|builder\/template)\/(analyze|preview|generate)$/,
  /^\/coversheet\/builder\/(preview|generate|mdl\/extract)$/,
  /^\/projects\/[^/]+\/(coversheet\/mdl\/records|documents\/generate-connected|documents\/[^/]+\/regenerate)$/,
  /^\/deliverables\/[^/]+\/pdf$/,
  /^\/process-db\/(analyze|requisition)$/,
  /^\/process-db\/projects\/[^/]+\/(sync(\/preview)?|consolidate\/preview|consolidate\/[^/]+\/apply|(create|restore)(\/preview)?|reset)$/,
  /^\/cable-schedule\/(columns|preview|generate|scope|header-metadata|extra\/(preview|availability))$/,
  /^\/cable-schedule\/(jb|complete)\/(analyze|validate|generate)$/,
  /^\/cable-schedule\/gland\/(detect|analyze|generated\/(detect|analyze)|advise|reference\/check|iodb\/start)$/,
  /^\/cable-schedule\/lug\/(detect|analyze|start|generated\/(detect|start))$/,
  /^\/cable-schedule\/drum\/(demand|generate|master|generated\/(demand|generate))$/,
  /^\/loop-wiring\/(preview|generate|engine\/(validate|generate)|assignment\/(preview|generate))$/,
  /^\/loop-wiring-test\/sessions(\/[^/]+\/(io|match|generate))?$/,
];
// Downloads that build their file on request.
const WORK_GET: RegExp[] = [/^\/process-db\/projects\/[^/]+\/master\/download$/, /^\/validator\/compare\/[^/]+\/pdf$/];
const POLL: RegExp[] = [/\/(?:job|status)\/([^/?]+)$/, /^(\/deliverables\/[^/]+\/pdf)\/status$/];
const RUNNING = new Set(['processing', 'running', 'queued', 'working', 'pending']);
const MODULES: [RegExp, InsightModule][] = [
  [/^\/validator\//, 'validator'], [/^\/(sop-datasheet|sdie|lt-radar)\//, 'datasheet'], [/^\/process-db\//, 'process-data'],
  [/^\/cable-schedule\/gland\//, 'cable-gland'], [/^\/cable-schedule\/lug\//, 'cable-lug'], [/^\/cable-schedule\/jb\//, 'junction-box'],
  [/^\/cable-schedule\/drum\//, 'general'], [/^\/cable-schedule\//, 'cable-schedule'], [/^\/io-list\//, 'io-list'],
  [/^\/loop-wiring/, 'loop-wiring'],
];
/** A job nobody polls for this long was left behind; every page polls at least every 3 seconds. */
export const IDLE_MS = 10000;
const SAME_RUN_MS = 2000;

const clean = (url: string) => '/' + url.split('?')[0].replace(/^https?:\/\/[^/]+/, '').replace(/^\/?(api\/)?/, '');
export const isWork = (method: string, url: string) =>
  (method === 'post' ? WORK : method === 'get' ? WORK_GET : []).some((r) => r.test(clean(url)));
export const pollKey = (method: string, url: string): string => {
  if (method !== 'get') return '';
  for (const r of POLL) { const m = r.exec(clean(url)); if (m) return m[1]; }
  return '';
};
export const labelOf = (url: string): string => {
  const u = clean(url);
  if (/consolidate/.test(u)) return 'Consolidating the completed files';
  if (/(generate|requisition|start|\/pdf$|download|regenerate)/.test(u)) return 'Generating your engineering document';
  if (/validate/.test(u)) return 'Validating your engineering data';
  return 'Processing your engineering data';
};
export const moduleOf = (url: string): InsightModule => MODULES.find(([r]) => r.test(clean(url)))?.[1] || 'general';

let ops: Operation[] = [];
let counter = 0;
let closed: { route: string; at: number } | null = null;           // a dismissed operation that just ended
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());
const change = (id: string, patch: Partial<Operation>) => {
  if (!ops.some((o) => o.id === id)) return;
  ops = ops.map((o) => (o.id === id ? { ...o, ...patch } : o));
  emit();
};

export const processing = {
  subscribe(listener: () => void): () => void { listeners.add(listener); return () => { listeners.delete(listener); }; },
  list: (): Operation[] => ops,

  begin(url: string, route: string, now = Date.now()): string {
    const id = `op-${++counter}`;
    // closing the card also covers the follow-up steps of the same run (several files, one after another)
    const dismissed = ops.some((o) => o.route === route && o.dismissed && !o.idle)
      || !!closed && closed.route === route && now - closed.at < SAME_RUN_MS;
    ops = [...ops, { id, route, module: moduleOf(url), started: now, percent: null, stage: '', jobKey: '', inFlight: true,
      touched: now, idle: false, dismissed, factId: '', label: labelOf(url) }];
    emit();
    return id;
  },
  upload(id: string, loaded: number, total?: number) {
    if (!total) return;
    const percent = Math.min(100, Math.round((loaded / total) * 100));
    change(id, { percent: percent >= 100 ? null : percent });
  },
  end(id: string, now = Date.now()) {
    const op = ops.find((o) => o.id === id);
    if (!op) return;
    if (op.dismissed) closed = { route: op.route, at: now };
    ops = ops.filter((o) => o.id !== id);
    emit();
  },
  /** The answer to the request that started an operation. */
  answered(id: string, url: string, data: unknown, now = Date.now()) {
    const body = (data && typeof data === 'object' ? data : {}) as { job_id?: unknown; status?: unknown };
    const status = typeof body.status === 'string' ? body.status : '';
    const job = typeof body.job_id === 'string' && (!status || RUNNING.has(status)) ? body.job_id
      : /\/pdf$/.test(clean(url)) && RUNNING.has(status) ? clean(url) : '';
    if (job) change(id, { jobKey: job, inFlight: false, percent: null, touched: now });
    else processing.end(id, now);
  },
  polling(key: string, now = Date.now()) {
    const op = ops.find((o) => o.jobKey === key);
    if (op) change(op.id, { inFlight: true, idle: false, touched: now });
  },
  polled(key: string, data: unknown, now = Date.now()) {
    const op = ops.find((o) => o.jobKey === key);
    if (!op) return;
    const body = (data && typeof data === 'object' ? data : {}) as { status?: unknown; stage?: unknown };
    if (typeof body.status === 'string' && RUNNING.has(body.status)) {
      change(op.id, { inFlight: false, touched: now, stage: typeof body.stage === 'string' ? body.stage : op.stage });
    } else processing.end(op.id, now);
  },
  /** A status request failed: an error answer ends the operation; a lost connection is left for the page to retry. */
  pollFailed(key: string, httpStatus: number | undefined, cancelled: boolean, now = Date.now()) {
    const op = ops.find((o) => o.jobKey === key);
    if (!op) return;
    if (cancelled || (httpStatus && ![502, 503, 504, 524].includes(httpStatus))) processing.end(op.id, now);
    else change(op.id, { inFlight: false });
  },
  /** The user cancelled on this page: its operations are over for the interface. */
  cancel(route: string) {
    if (!ops.some((o) => o.route === route)) return;
    ops = ops.filter((o) => o.route !== route);
    emit();
  },
  /** The user closed the card: it stays closed for the operations running now. */
  dismiss(route: string) {
    ops = ops.map((o) => (o.route === route ? { ...o, dismissed: true } : o));
    emit();
  },
  /** The page changed: cards of other pages never reappear. */
  leave(route: string) {
    if (!ops.some((o) => o.route !== route && !o.dismissed)) return;
    ops = ops.map((o) => (o.route !== route ? { ...o, dismissed: true } : o));
    emit();
  },
  setFact(id: string, factId: string) { change(id, { factId }); },
  prune(now = Date.now()) {
    let touched = false;
    ops = ops.map((o) => {
      if (o.jobKey && !o.inFlight && !o.idle && now - o.touched > IDLE_MS) { touched = true; return { ...o, idle: true }; }
      return o;
    });
    const kept = ops.filter((o) => !o.idle || now - o.touched < 30 * 60000);
    if (kept.length !== ops.length) { ops = kept; touched = true; }
    if (touched) emit();
  },
  reset() { ops = []; closed = null; emit(); },
};

/** The operation whose card should be on screen: the newest one of this page that has run longer than `after`. */
export function foreground(list: Operation[], route: string, now: number, after: number): Operation | undefined {
  return [...list].reverse().find((o) => o.route === route && !o.dismissed && !o.idle && now - o.started >= after);
}

/**
 * Picks facts for a module from the local library. A shuffle bag: every preferred fact is shown once before any repeats,
 * the order differs each round and the same fact never comes twice in a row.
 */
import { INSTRUMENTATION_FACTS, InsightModule, InstrumentationFact } from '@/data/instrumentationFacts';

const KEY = 'iez-insights-bags';
let memory: { bags: Record<string, string[]>; last: string } = { bags: {}, last: '' };

function load() {
  try { const saved = JSON.parse(sessionStorage.getItem(KEY) || 'null'); if (saved?.bags) memory = saved; } catch { /* in memory only */ }
  return memory;
}
const save = () => { try { sessionStorage.setItem(KEY, JSON.stringify(memory)); } catch { /* ignore */ } };

export function eligibleFacts(module: InsightModule): InstrumentationFact[] {
  const preferred = INSTRUMENTATION_FACTS.filter((f) => f.relatedModules.includes(module));
  return preferred.length ? preferred : INSTRUMENTATION_FACTS;                 // other modules: the whole library
}

export const factById = (id: string) => INSTRUMENTATION_FACTS.find((f) => f.id === id);

export function nextFact(module: InsightModule, random: () => number = Math.random): InstrumentationFact {
  const state = load();
  const pool = eligibleFacts(module).map((f) => f.id);
  let bag = (state.bags[module] || []).filter((id) => pool.includes(id));
  if (!bag.length) {
    bag = [...pool];
    for (let i = bag.length - 1; i > 0; i--) { const j = Math.floor(random() * (i + 1)); [bag[i], bag[j]] = [bag[j], bag[i]]; }
  }
  // the next one is the last of the bag; never the fact that was just on screen
  if (bag.length > 1 && bag[bag.length - 1] === state.last) bag.unshift(bag.pop()!);
  const id = bag.pop()!;
  memory = { bags: { ...state.bags, [module]: bag }, last: id };
  save();
  return factById(id)!;
}

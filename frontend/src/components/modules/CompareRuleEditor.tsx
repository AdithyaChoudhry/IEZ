/**
 * "Compare columns" dynamic rule: compare one IODB column with another column or with a typed value.
 *   Only check rows where ...   (optional)
 *   These must be true ...      (the row is reported when they are not)
 * Backend: utils/dynamic_rules.py (rule type COMPARE).
 */
import { Plus, X } from 'lucide-react';

export interface CompareCondition { column: string; operator: string; value: string; logical_operator: string; compare_to?: 'value' | 'column' }
export interface CompareParts { conditions: CompareCondition[]; when?: CompareCondition[]; match?: 'all' | 'any'; when_match?: 'all' | 'any' }

export const COMPARE_LABELS: Record<string, string> = {
  '==': 'equals', '!=': 'is not equal to', '>': 'is greater than', '>=': 'is greater than or equal to', '<': 'is less than',
  '<=': 'is less than or equal to', contains: 'contains', '!contains': 'does not contain', in: 'is in the list', '!in': 'is not in the list',
  empty: 'is empty', '!empty': 'is not empty',
};
const PRESENCE = ['empty', '!empty'];
const LISTS = ['in', '!in'];
export const blankComparison = (compare_to: 'value' | 'column'): CompareCondition =>
  ({ column: '', operator: '==', value: '', logical_operator: 'AND', compare_to });

/** "CALIBRATION UNIT equals column INST RANGE UNIT" */
export const describeComparison = (c: CompareCondition) =>
  `${c.column || '…'} ${COMPARE_LABELS[c.operator] || c.operator}${PRESENCE.includes(c.operator) ? ''
    : c.compare_to === 'column' ? ` column ${c.value || '…'}` : ` "${c.value}"`}`;
export function describeRule(r: CompareParts): string {
  const join = (list: CompareCondition[], match?: string) => list.map(describeComparison).join(match === 'any' ? ' OR ' : ' AND ');
  return `${r.when?.length ? `Where ${join(r.when, r.when_match)}: ` : 'On every row: '}${join(r.conditions, r.match)}`;
}

const box = 'px-2 py-2 border border-gray-300 rounded-lg text-sm';

function Rows({ list, minimum, listId, label, onChange }: {
  list: CompareCondition[]; minimum: number; listId: string; label: string; onChange: (next: CompareCondition[]) => void;
}) {
  const set = (i: number, patch: Partial<CompareCondition>) => onChange(list.map((c, j) => (j === i ? { ...c, ...patch } : c)));
  return (
    <>
      {list.map((c, i) => (
        <div key={i} className="flex flex-wrap gap-2 mb-2" data-testid={`${label}-${i}`}>
          <input className={`${box} flex-1 min-w-[12rem]`} list={listId} value={c.column} placeholder="Column" aria-label={`${label} ${i + 1} column`}
                 onChange={(e) => set(i, { column: e.target.value })} />
          <select className={box} value={c.operator} aria-label={`${label} ${i + 1} comparison`}
                  onChange={(e) => set(i, { operator: e.target.value, ...(LISTS.includes(e.target.value) ? { compare_to: 'value' as const, value: c.compare_to === 'column' ? '' : c.value } : {}) })}>
            {Object.entries(COMPARE_LABELS).map(([op, text]) => <option key={op} value={op}>{text}</option>)}
          </select>
          {!PRESENCE.includes(c.operator) && (
            <>
              <select className={box} value={c.compare_to || 'value'} disabled={LISTS.includes(c.operator)} aria-label={`${label} ${i + 1} compare with`}
                      onChange={(e) => set(i, { compare_to: e.target.value as 'value' | 'column', value: '' })}>
                <option value="column">another column</option>
                <option value="value">a value</option>
              </select>
              <input className={`${box} flex-1 min-w-[12rem]`} list={c.compare_to === 'column' ? listId : undefined} value={c.value}
                     aria-label={`${label} ${i + 1} ${c.compare_to === 'column' ? 'other column' : 'value'}`}
                     placeholder={c.compare_to === 'column' ? 'Other column' : LISTS.includes(c.operator) ? 'Values, separated by commas' : 'Value'}
                     onChange={(e) => set(i, { value: e.target.value })} />
            </>
          )}
          {list.length > minimum && (
            <button type="button" onClick={() => onChange(list.filter((_, j) => j !== i))} aria-label={`Remove ${label} ${i + 1}`}
                    className="p-2 text-red-600 hover:bg-red-50 rounded"><X className="w-5 h-5" /></button>
          )}
        </div>
      ))}
    </>
  );
}

export default function CompareRuleEditor({ rule, columns, onChange }: {
  rule: CompareParts; columns: string[]; onChange: (patch: Partial<CompareParts>) => void;
}) {
  const when = rule.when || [];
  const matchSelect = (value: 'all' | 'any' | undefined, label: string, set: (v: 'all' | 'any') => void) => (
    <select className={box} value={value || 'all'} aria-label={label} onChange={(e) => set(e.target.value as 'all' | 'any')}>
      <option value="all">all of them (AND)</option>
      <option value="any">at least one (OR)</option>
    </select>
  );
  const add = 'text-sm text-primary-600 hover:text-primary-800 flex items-center gap-1 mt-1';
  return (
    <div className="space-y-4">
      <datalist id="compare-columns">{columns.map((c) => <option key={c} value={c} />)}</datalist>
      {columns.length === 0 && <p className="text-xs text-amber-600">Choose your IODB file in "Upload IODB File" to get its column names as suggestions. You can also type them.</p>}
      <fieldset>
        <legend className="block text-sm font-medium text-gray-700 mb-2">1. Only check rows where <span className="text-gray-500 font-normal">(optional - leave empty to check every row)</span></legend>
        <Rows list={when} minimum={0} listId="compare-columns" label="Row filter" onChange={(next) => onChange({ when: next })} />
        <div className="flex flex-wrap items-center gap-3">
          <button type="button" className={add} onClick={() => onChange({ when: [...when, blankComparison('value')] })}><Plus className="w-4 h-4" /> Add row filter</button>
          {when.length > 1 && matchSelect(rule.when_match, 'Row filters needed', (v) => onChange({ when_match: v }))}
        </div>
      </fieldset>
      <fieldset>
        <legend className="block text-sm font-medium text-gray-700 mb-2">2. These must be true * <span className="text-gray-500 font-normal">(a row where they are not is reported)</span></legend>
        <Rows list={rule.conditions} minimum={1} listId="compare-columns" label="Comparison" onChange={(next) => onChange({ conditions: next })} />
        <div className="flex flex-wrap items-center gap-3">
          <button type="button" className={add} onClick={() => onChange({ conditions: [...rule.conditions, blankComparison('column')] })}><Plus className="w-4 h-4" /> Add comparison</button>
          {rule.conditions.length > 1 && matchSelect(rule.match, 'Comparisons needed', (v) => onChange({ match: v }))}
        </div>
      </fieldset>
      <p className="text-xs text-gray-500" data-testid="compare-summary">{describeRule(rule)}</p>
      <p className="text-xs text-gray-500">Greater / less than compare plain numbers. A blank, "-" or TBA number is skipped; other text (for example a range such as 0-100) is reported as not a number.</p>
    </div>
  );
}

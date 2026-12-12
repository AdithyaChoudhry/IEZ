/**
 * Saved cover sheet mapping of a project: standard fields, custom mappings and entered values, kept on the server per
 * template file (the file itself is not stored). Loaded when the template is uploaded again; saved on request.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import api from '@/services/api';
import { getCurrentProject, subscribeProject } from '@/services/projectContext';
import type { CustomMapping } from './CustomMappingList';

export interface SavedConfig {
  sheet: string;
  fields: Record<string, any>;
  custom: CustomMapping[];
  values: Record<string, string>;
}
export type Loaded = SavedConfig & { match: 'file' | 'name'; updated_by: string | null; updated_at: string };

const multipart = { headers: { 'Content-Type': 'multipart/form-data' } };
const when = (iso: string) => new Date(iso).toLocaleString();

/** A saved field mapping onto a fresh analysis. A mapping saved for a different version of the file must be confirmed again. */
export function applySavedFields<F extends { targets: any[]; parts?: Record<string, any> }>(fresh: Record<string, F>, saved: Record<string, any>, check: boolean): Record<string, F> {
  return Object.fromEntries(Object.entries(fresh).map(([k, f]) => {
    const s = saved?.[k];
    if (!s || !Array.isArray(s.targets)) return [k, f];
    const targets = s.targets.map((t: any) => (check ? { ...t, confirmed: false } : t));
    const parts = s.parts && Object.fromEntries(Object.entries(s.parts).map(([p, v]: [string, any]) => [p, check ? { ...v, confirmed: false } : v]));
    return [k, { ...f, targets, parts, skipped: !!s.skipped }];
  }));
}
export const applySavedCustom = (saved: CustomMapping[] | undefined, check: boolean): CustomMapping[] =>
  (saved || []).map(m => ({ ...m, confirmed: check ? false : m.confirmed !== false }));

export function restoreNote(c: Loaded): string {
  const who = `${c.updated_by ? ` by ${c.updated_by}` : ''} on ${when(c.updated_at)}`;
  return c.match === 'file'
    ? `Saved mapping and values restored (saved${who}). Check the revision and date before generating.`
    : `This template differs from the one the mapping was saved for. The mapping saved${who} under the same file name was applied: check and confirm every cell.`;
}

/**
 * `ready` is true once the template has been analysed. `onRestore` receives the saved mapping once per file and project;
 * pass `skip` when the browser session already holds a newer mapping of this file. When the engineer switches from one
 * project to another, `onSwitch` must drop the old project's mapping and analyse the template again (`ready` false, then true).
 */
export function useMappingConfig(workflow: 'template' | 'builder', file: File | null, ready: boolean,
  onRestore: (c: Loaded) => void, onSwitch: () => void, skip?: () => boolean) {
  const [project, setProject] = useState(getCurrentProject());
  const [note, setNote] = useState('');
  const [saving, setSaving] = useState(false);
  const done = useRef<{ file: File; project: string } | null>(null);
  const restore = useRef(onRestore);
  restore.current = onRestore;
  const last = useRef(project);

  useEffect(() => subscribeProject(setProject), []);
  useEffect(() => {
    if (last.current !== project) {
      const had = last.current;
      last.current = project;
      if (had) { done.current = null; setNote(''); onSwitch(); return; }      // nothing of one project's mapping stays for another
    }
    if (!file || !ready || !project) return;
    if (done.current?.file === file && done.current.project === project) return;
    done.current = { file, project };
    setNote('');
    if (skip?.()) return;
    const fd = new FormData(); fd.append('file', file); fd.append('project_id', project); fd.append('workflow', workflow);
    api.post<{ config: Loaded | null }>('/coversheet/template/config/load', fd, multipart)
      .then(r => {
        if (done.current?.file !== file || done.current.project !== project || !r.data.config) return;
        restore.current(r.data.config);
        setNote(restoreNote(r.data.config));
      })
      .catch(e => setNote(e?.response?.data?.detail || 'The saved mapping could not be read.'));
    /* eslint-disable-next-line react-hooks/exhaustive-deps */
  }, [file, ready, project]);

  const save = useCallback(async (config: SavedConfig) => {
    if (!file || !project) return;
    setSaving(true);
    const fd = new FormData(); fd.append('file', file); fd.append('data', JSON.stringify({ project_id: project, workflow, config }));
    try {
      await api.post('/coversheet/template/config', fd, multipart);
      setNote(`Mapping configuration saved for project ${project}: ${config.custom.length} custom mapping${config.custom.length === 1 ? '' : 's'}.`);
    } catch (e: any) { setNote(e?.response?.data?.detail || 'The mapping could not be saved.'); }
    finally { setSaving(false); }
  }, [file, project, workflow]);

  return { project, note, saving, save };
}

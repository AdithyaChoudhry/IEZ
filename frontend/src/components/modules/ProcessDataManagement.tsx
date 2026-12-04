/** Process Data Management: requisitions to the Process team, their completed files back, one Master Process DB per project. */
import { useCallback, useEffect, useRef, useState } from 'react';
import { ClipboardList, Search, Upload } from 'lucide-react';
import api from '@/services/api';
import { getCurrentProject, subscribeProject } from '@/services/projectContext';
import PageHeader from '../ui/PageHeader';
import ProjectSelector from '../ui/ProjectSelector';
import SharedIodbCard from '../ui/SharedIodb';
import Card from '../ui/Card';
import Button from '../ui/Button';
import Alert from '../ui/Alert';
import RequisitionTab from './processdata/RequisitionTab';
import ConsolidatorTab from './processdata/ConsolidatorTab';
import MasterTab from './processdata/MasterTab';
import DatabasePanel from './processdata/DatabasePanel';
import { Stats, errorText, muted, type Analysis, type MasterStatus, type TemplateInfo } from './processdata/shared';

const TABS = [['requisition', 'Requisition Generator'], ['consolidator', 'Process DB Consolidator'], ['master', 'Master Process DB']] as const;
type Tab = (typeof TABS)[number][0];

export default function ProcessDataManagement() {
  const [tab, setTab] = useState<Tab>('requisition');
  const [project, setProject] = useState(getCurrentProject());
  const [file, setFile] = useState<File | null>(null);
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [template, setTemplate] = useState<TemplateInfo | null>(null);
  const [status, setStatus] = useState<MasterStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [statusError, setStatusError] = useState('');
  const iodbSeq = useRef(0);
  const projectRef = useRef(project);
  projectRef.current = project;

  useEffect(() => subscribeProject(setProject), []);
  useEffect(() => {
    api.get<TemplateInfo>('/process-db/template').then((r) => setTemplate(r.data))
      .catch((e) => setError(errorText(e, 'The Standard Process DB template could not be loaded.')));
  }, []);

  // only the answer for the project on screen may be shown
  const refresh = useCallback(() => {
    const asked = projectRef.current;
    if (!asked) return;
    api.get<MasterStatus>(`/process-db/projects/${asked}/status`)
      .then((r) => { if (projectRef.current === asked) { setStatus(r.data); setStatusError(''); } })
      .catch((e) => { if (projectRef.current === asked) { setStatus(null); setStatusError(errorText(e, 'The project status could not be read.')); } });
  }, []);
  useEffect(() => { setStatus(null); setStatusError(''); refresh(); }, [project, refresh]);
  // another tab or user may have changed the database: look again on return and when a database screen is opened
  useEffect(() => {
    window.addEventListener('focus', refresh);
    return () => window.removeEventListener('focus', refresh);
  }, [refresh]);
  useEffect(() => { if (tab !== 'requisition') refresh(); }, [tab, refresh]);

  const chooseFile = (f: File | null) => { iodbSeq.current += 1; setFile(f); setAnalysis(null); setError(''); setBusy(false); };

  const analyse = async () => {
    if (!file) return;
    const mine = ++iodbSeq.current;
    setBusy(true); setError('');
    try {
      const form = new FormData();
      form.append('iodb_file', file);
      const r = await api.post<Analysis>('/process-db/analyze', form, { headers: { 'Content-Type': 'multipart/form-data' } });
      if (iodbSeq.current === mine) setAnalysis(r.data);
    } catch (e: any) { if (iodbSeq.current === mine) setError(errorText(e, 'The IODB could not be analysed.')); }
    finally { if (iodbSeq.current === mine) setBusy(false); }
  };

  const s = analysis?.summary;
  // one project's panel is never reused for another
  const current = status && status.project_id === project ? status : null;

  return (
    <div className="space-y-5">
      <PageHeader
        icon={ClipboardList}
        iconClassName="text-teal-500"
        title="Process Data Management"
        description="Generate instrument-specific requisitions, collect completed process data and maintain the central Master Process DB."
      />
      <ProjectSelector />

      <div className="flex flex-wrap gap-1 border-b" style={{ borderColor: 'var(--b1)' }} role="tablist">
        {TABS.map(([key, label]) => (
          <button key={key} role="tab" aria-selected={tab === key} onClick={() => setTab(key)}
                  className="px-4 py-2 text-sm font-semibold border-b-2 -mb-px"
                  style={{ borderColor: tab === key ? 'var(--em)' : 'transparent', color: tab === key ? 'var(--t0)' : 'var(--t2)' }}>
            {label}
          </button>))}
      </div>

      {error && <Alert variant="error" title="Process Data Management" onClose={() => setError('')}>{error}</Alert>}
      {statusError && tab === 'requisition' && <Alert variant="error" onClose={() => setStatusError('')}>{statusError}</Alert>}

      <div hidden={tab === 'consolidator'}>
        <SharedIodbCard title={tab === 'master' ? 'Project IODB' : 'Step 1 — Upload IODB'} icon={Upload} file={file} onChange={chooseFile}>
          {tab === 'requisition' && (
            <Button className="mt-3" onClick={analyse} disabled={!file} loading={busy}><Search className="w-4 h-4" />Analyse IODB</Button>)}
        </SharedIodbCard>
      </div>

      <div hidden={tab !== 'requisition'} className="space-y-4">
        {s && analysis && (
          <Card title="IODB records" description={`${file?.name || ''}: every record is counted once.`}>
            <Stats items={[['Raw IODB records', s.raw_records], ['Deleted records excluded', s.deleted_records], ['SOFT records excluded', s.soft_records],
              ['Eligible physical instruments', s.eligible_instruments], ['Without a tag', s.without_tag], ['Other equipment records', s.other_equipment_records],
              ['Not applicable records', s.not_applicable_records], ['Control valve records to review', s.valve_review_records],
              ['Duplicate records merged', s.duplicate_records]]} />
            {analysis.notes.map((n) => <p key={n} className="text-xs mt-2 text-amber-600">{n}</p>)}
            {analysis.review_total > 0 && (
              <details className="text-xs mt-2">
                <summary className="cursor-pointer text-amber-600">{analysis.review_total} item(s) to review</summary>
                <ul className="mt-1 ml-4 list-disc max-h-48 overflow-auto" style={muted}>
                  {analysis.review.map((r, i) => <li key={`${r.tag}-${i}`}><b>{r.tag}</b>: {r.issue}</li>)}
                </ul>
                {analysis.review_total > analysis.review.length && <p style={muted}>First {analysis.review.length} shown.</p>}
              </details>)}
          </Card>)}
        <RequisitionTab file={file} analysis={analysis} template={template} project={project} status={current} />
        {template && template.warnings.length > 0 && (
          <details className="text-xs">
            <summary className="cursor-pointer text-amber-600">{template.warnings.length} note(s) about the Standard Process DB template</summary>
            <ul className="mt-1 ml-4 list-disc max-h-48 overflow-auto" style={muted}>{template.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
          </details>)}
      </div>

      <div hidden={tab === 'requisition'}>
        <DatabasePanel key={project} project={project} status={current} statusError={statusError} sharedIodb={file} onRetry={refresh} onChanged={refresh} />
        {!project && <Alert variant="warning" title="No project selected">Select a project to open its Process DB.</Alert>}
      </div>

      {/* a replaced or reset database gets fresh screens: nothing of the earlier one stays on them */}
      <div hidden={tab !== 'consolidator'}>
        <ConsolidatorTab key={`${project}:${current?.database?.id || ''}`} project={project} status={current} onChanged={refresh} onViewMaster={() => setTab('master')} />
      </div>
      <div hidden={tab !== 'master'}>
        <MasterTab key={`${project}:${current?.database?.id || ''}`} file={file} project={project} status={current} onChanged={refresh} />
      </div>
    </div>
  );
}

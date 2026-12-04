/** Shared types and small pieces of Process Data Management (backend: /api/process-db). */
import type { ReactNode } from 'react';
import api from '@/services/api';

export interface Profile { key: string; label: string; provisional: boolean; status: string; fields: string[]; field_count: number }
export interface TemplateInfo {
  name: string; version: string; standard: string[]; process: string[]; groups: Record<string, string>; column_count: number;
  profiles: Profile[]; warnings: string[];
}
export interface Analysis {
  sha256: string; summary: Record<string, number>; columns: Record<string, string>; notes: string[];
  review: { tag: string; issue: string }[]; review_total: number;
  profiles: (Profile & { count: number; tags: string[]; iodb_types: string[] })[];
  unsupported: { type: string; reason: string; count: number; tags: string[] }[];
}
export interface MasterStatus {
  initialised: boolean; project_id: string; version?: number; iodb_filename?: string; iodb_sha256?: string; synced_at?: string; synced_by?: string;
  template?: { name: string; version: string; current: boolean }; instruments?: number; with_data?: number;
  coverage?: { complete: number; partial: number; pending: number; unmapped: number }; flagged?: number; retired?: number;
  values_outside_schema?: string[];
  token?: number; completeness?: { mapped: number; filled: number; percent: number | null };
  database?: { id: string; source_type: string; source_filename: string; schema_version: string; created_at: string | null;
    created_by: string | null; updated_at: string | null; updated_by: string | null };
}

export const inputClass = 'border rounded-lg px-3 py-1.5 text-sm max-w-full';
export const inputStyle = { borderColor: 'var(--b2)', background: 'var(--s1)', color: 'var(--t0)' };
export const muted = { color: 'var(--t2)' };
export const strong = { color: 'var(--t0)' };

export const errorText = (e: any, fallback: string): string => {
  const d = e?.response?.data?.detail;
  return typeof d === 'string' ? d : fallback;
};

export function Stats({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-2 md:grid-cols-4 gap-2">
      {items.map(([label, value]) => (
        <div key={label} className="rounded-lg px-3 py-2" style={{ background: 'var(--s1)', border: '1px solid var(--b1)' }}>
          <dt className="text-xs" style={muted}>{label}</dt>
          <dd className="text-lg font-bold" style={strong}>{value}</dd>
        </div>))}
    </dl>
  );
}

/** A file download from the API; resolves with the server's summary header. */
export async function downloadFile(method: 'get' | 'post', url: string, data?: FormData): Promise<{ name: string; info: any }> {
  try {
    const r = await api.request({ method, url, data, responseType: 'blob', headers: data ? { 'Content-Type': 'multipart/form-data' } : undefined });
    const name = /filename="?([^";]+)"?/.exec(String(r.headers['content-disposition'] || ''))?.[1] || 'Process_DB.xlsx';
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([r.data]));
    link.download = name;
    document.body.appendChild(link); link.click(); link.remove();
    let info: any = null;
    try { info = JSON.parse(String(r.headers['x-process-db'] || 'null')); } catch { /* optional */ }
    return { name, info };
  } catch (e: any) {
    // the error body of a blob request is a blob too
    try { const body = JSON.parse(await (e.response.data as Blob).text()); e.response.data = body; } catch { /* keep as is */ }
    throw e;
  }
}

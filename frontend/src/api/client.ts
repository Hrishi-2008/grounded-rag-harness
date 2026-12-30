import type {
  DocumentState,
  IdentityContext,
  IngestionOptions,
  IngestionResult,
  KBDocument,
  QueryOptions,
  QuerySimulationResult,
  SearchAuditEntry,
} from '../types/rag';

export interface HealthResponse {
  status: string;
  mode: string;
  components: Record<string, string>;
  embedding_version: string;
  doc_count: number;
  active_count: number;
  quarantined_count: number;
}

export interface EvidenceVerifyResponse {
  gate_passed: boolean;
  failures: Array<{ code: string; reason: string }>;
  chunk_id?: string;
  document_id?: string;
  document_version?: string;
  chunk_length?: number;
  quote_text?: string;
  start?: number;
  end?: number;
  page_start?: number | null;
  page_char_start?: number;
  page_char_end?: number;
  wire: Record<string, unknown>;
}

export interface LiveContractsResponse {
  b_schema_files: string[];
  d_schema_files: string[];
  total_schema_files: number;
  b_error_codes: string[];
}

export interface LiveTelemetryPoint {
  label: string;
  a_ms: number;
  b_ms: number;
  c_ms: number;
  d_ms: number;
  e_ms: number;
  outcome: string;
}

const API_BASE = ((import.meta.env.VITE_API_URL as string | undefined) ?? '').replace(/\/$/, '');

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const fullUrl = `${API_BASE}${url}`;
  const res = await fetch(fullUrl, init);
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const err = (await res.json()) as { detail?: string };
      if (err?.detail) detail = err.detail;
    } catch {
      // keep status text
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => requestJson<HealthResponse>('/api/health'),

  corpus: () => requestJson<{ docs: KBDocument[]; total: number }>('/api/corpus'),

  updateDocAcl: (docId: string, version: string, access_control: string[]) =>
    requestJson<{ doc: KBDocument }>(`/api/corpus/${encodeURIComponent(docId)}/${encodeURIComponent(version)}/acl`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ access_control }),
    }),

  updateDocState: (docId: string, version: string, state: DocumentState) =>
    requestJson<{ doc: KBDocument }>(`/api/corpus/${encodeURIComponent(docId)}/${encodeURIComponent(version)}/state`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ state }),
    }),

  runQuery: (identity: IdentityContext, opts: QueryOptions) =>
    requestJson<QuerySimulationResult>('/api/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ identity, ...opts }),
    }),

  ingestJson: (opts: IngestionOptions) =>
    requestJson<IngestionResult>('/api/ingest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        filename: opts.filename,
        format: opts.format,
        title: opts.title,
        tenant_id: opts.tenant_id,
        allowed_groups: opts.allowed_groups,
        signed_access_context: opts.signed_access_context,
        ocr_enabled: opts.ocr_enabled,
        yara_scan_enabled: opts.yara_scan_enabled,
        secret_scanner_enabled: opts.secret_scanner_enabled,
        pii_policy: opts.pii_policy,
        trust_level: opts.trust_level,
        owner_department: opts.owner_department,
        effective_date: opts.effective_date,
        source_path: opts.source_path,
        b_acl_override_enabled: opts.b_acl_override_enabled,
        b_acl_override: opts.b_acl_override,
        chunk_size: opts.chunk_size,
        chunk_overlap: opts.chunk_overlap,
        embedding_model: opts.embedding_model,
        raw_preview: opts.raw_preview,
        contains_malware: Boolean(opts.contains_malware),
        needs_ocr: Boolean(opts.needs_ocr),
      }),
    }),

  uploadFile: (file: File, opts: IngestionOptions) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('tenant_id', opts.tenant_id);
    fd.append('trust_level', opts.trust_level);
    fd.append('owner_department', opts.owner_department);
    fd.append('effective_date', opts.effective_date);
    fd.append('source_path', opts.source_path);
    fd.append('allowed_groups', opts.allowed_groups.join(','));
    fd.append('b_acl_override_enabled', String(opts.b_acl_override_enabled));
    fd.append('b_acl_override', opts.b_acl_override.join(','));
    fd.append('signed_access_context', String(opts.signed_access_context));
    fd.append('yara_scan_enabled', String(opts.yara_scan_enabled));
    fd.append('secret_scanner_enabled', String(opts.secret_scanner_enabled));
    fd.append('ocr_enabled', String(opts.ocr_enabled));
    fd.append('pii_policy', opts.pii_policy);
    fd.append('chunk_size', String(opts.chunk_size));
    fd.append('chunk_overlap', String(opts.chunk_overlap));
    fd.append('embedding_model', opts.embedding_model);
    return requestJson<IngestionResult>('/api/ingest/upload', {
      method: 'POST',
      body: fd,
    });
  },

  verifyEvidence: (payload: {
    identity: IdentityContext;
    chunk_id?: string;
    attempt?: number;
    bad_digest: boolean;
    offset_drift: boolean;
    stale_rep: boolean;
    attempt_mismatch: boolean;
    revoked_grant: boolean;
  }) =>
    requestJson<EvidenceVerifyResponse>('/api/evidence/verify', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  contracts: () => requestJson<LiveContractsResponse>('/api/contracts'),

  audit: () => requestJson<{ entries: SearchAuditEntry[] }>('/api/audit'),

  telemetry: () => requestJson<{ points: LiveTelemetryPoint[] }>('/api/telemetry'),

  reset: () => requestJson<{ status: string; docs: KBDocument[]; audit: SearchAuditEntry[] }>('/api/reset', {
    method: 'POST',
  }),
};

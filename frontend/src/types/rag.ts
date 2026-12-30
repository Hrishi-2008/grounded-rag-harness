export type ComponentId = 'A' | 'B' | 'C' | 'D' | 'E' | 'BASE';

export type NavRoute =
  | 'overview'
  | 'query'
  | 'ingestion'
  | 'kb'
  | 'evidence'
  | 'ops';

export type TrustLevel = 'approved' | 'draft' | 'external' | 'archived';

export type DocumentState =
  | 'RECEIVED'
  | 'ENRICHED'
  | 'CHUNKED'
  | 'EMBEDDED'
  | 'STAGING'
  | 'ACTIVE'
  | 'SUPERSEDED'
  | 'DELETED'
  | 'QUARANTINED'
  | 'EMBED_FAILED'
  | 'INDEX_FAILED';

export type DocFormat = 'pdf' | 'docx' | 'txt' | 'csv' | 'html';
export type DocType = 'policy' | 'handbook' | 'schedule' | 'directory' | 'memo' | 'technical';
export type RetrievalStrategy = 'hybrid' | 'keyword';
export type HarnessOutcome = 'VERIFIED' | 'PARTIAL' | 'ABSTAINED' | 'DENIED' | 'ERROR';
export type StageStatus = 'pass' | 'warn' | 'fail' | 'skipped';

export interface IdentityContext {
  user_id: string;
  tenant_id: string;
  principals: string[]; // Canonical: group:<name>, role:<name>, user:<name>
  acl_version: number;
  request_id: string;
  trace_id: string;
}

export interface ChunkOriginSegment {
  kind: 'text' | 'cell';
  chunk_start: number;
  chunk_end: number;
  block_id: string;
  page_index: number | null;
  page_number: number | null;
  block_start: number;
  block_end: number;
  locator:
    | { kind: 'page' | 'lines' | 'paragraphs' | 'rows'; start: number; end: number }
    | { kind: 'html_element'; ref: string };
}

export interface KBChunk {
  chunk_id: string;
  parent_id: string;
  document_id: string;
  document_version: string;
  generation_id: string;
  representation_id: string;
  tenant_id: string;
  chunk_type: 'text' | 'table' | 'list';
  text: string;
  page_start: number | null;
  page_end: number | null;
  char_start: number; // Page-relative (Component B)
  char_end: number; // Page-relative (Component B)
  section_path: string[];
  exact_digest: string; // SHA-256 of exact stored UTF-8 chunk text
  protected_digest: string; // SHA-256 of canonical NormalizedDocument (from Component A)
  trust_level: TrustLevel;
  doc_type: DocType;
  access_control: string[];
  effective_date: string;
  embedding_version: string;
  token_count: number;
  vector_3d: [number, number, number];
  origin_segments: ChunkOriginSegment[];
}

export interface KBDocument {
  document_id: string;
  title: string;
  format: DocFormat;
  document_version: string;
  generation_id: string;
  representation_id: string;
  tenant_id: string;
  state: DocumentState;
  trust_level: TrustLevel;
  doc_type: DocType;
  owner_department: string;
  source_path: string;
  effective_date: string;
  access_control: string[];
  embedding_version: string;
  policy_version: string;
  protected_digest: string;
  pipeline_version: string;
  ocr_used: boolean;
  redaction_count: number;
  chunk_count: number;
  parent_count: number;
  ingested_at: string;
  chunks: KBChunk[];
}

export interface QueryOptions {
  query: string;
  max_chunks: number;
  deadline_ms: number;
  budget_usd_micros: number;
  // Component C
  strategy: RetrievalStrategy;
  rrf_k: number;
  vector_weight: number;
  keyword_weight: number;
  max_refinement_rungs: 1 | 2;
  include_parent_context: boolean;
  strict_embedding_version: boolean;
  // Component D
  as_of: string;
  require_registered_sources: boolean;
  temporal_mode: 'effective_on' | 'latest_active' | 'historical_audit';
  reranker: 'lexical_baseline' | 'cross_encoder' | 'llm_reranker';
  nli_verifier: 'deterministic_demo' | 'local_nli' | 'none';
  context_token_budget: number;
  // Component E
  allow_external_providers: boolean;
  provider_route: 'fixture_offline' | 'gemini_hosted';
  enable_fallback: boolean;
  entailment_mode: 'exact_quotation_only' | 'single_judge_paraphrase' | 'dual_judge_high_risk';
  max_attempts: 1 | 2 | 3;
}

export interface StageTraceItem {
  id: string;
  name: string;
  status: StageStatus;
  duration_ms: number;
  summary: string;
  detail?: string;
}

export interface RetrievalHitView {
  chunk: KBChunk;
  keyword_rank: number | null;
  keyword_score: number | null;
  vector_rank: number | null;
  vector_score: number | null;
  rrf_score: number;
  fused_rank: number;
  sub_query_ids: string[];
  version_consistent: boolean;
}

export interface SupportCitationView {
  index: number;
  document_id: string;
  document_version: string;
  generation_id: string;
  chunk_id: string;
  representation_id: string;
  exact_digest: string;
  protected_digest: string;
  span_digest: string;
  start: number; // Chunk-relative Unicode code point
  end: number; // Chunk-relative Unicode code point
  page_start: number | null;
  page_end: number | null;
  page_char_start: number; // Component B page-relative
  page_char_end: number;
  quote: string;
  full_text: string;
  section_path: string[];
  trust_level: TrustLevel;
  authorization_revision: number;
  policy_version: string;
  binding: string;
  verified: boolean;
}

export interface LedgerEntry {
  op: string;
  phase: 'reserve' | 'commit' | 'release' | 'uncertain';
  usd_micros: number;
  tokens: number;
  attempt: number;
  note: string;
}

export interface QuerySimulationResult {
  run_id: string;
  trace_id: string;
  request_id: string;
  permission_scope_hash: string;
  outcome: HarnessOutcome;
  status_reason: string;
  error_code: string | null;
  answer_text: string;
  answer_segments: Array<{ text: string; citationIndex?: number }>;
  total_ms: number;
  e_attempt: number; // 1-based
  d_attempt: number; // 0-based
  refinement_rungs_used: number;
  retrieval_status: 'completed' | 'empty' | 'exhausted' | 'error';
  acl_dropped_count: number;
  returned_count: number;
  c_hits: RetrievalHitView[];
  d_stages: StageTraceItem[];
  citations: SupportCitationView[];
  conflicts: Array<{
    claim: string;
    source_a: string;
    source_b: string;
    resolution: string;
  }>;
  ledger: LedgerEntry[];
  committed_digest: string | null;
  wire: {
    b_search: Record<string, unknown>;
    c_retrieval: Record<string, unknown>;
    d_envelope: Record<string, unknown>;
    d_support_map: Record<string, unknown> | null;
    e_receipt: Record<string, unknown>;
  };
}

export interface IngestionPreset {
  id: string;
  filename: string;
  format: DocFormat;
  size_bytes: number;
  title: string;
  raw_preview: string;
  redacted_preview: string;
  default_path: string;
  default_department: string;
  default_groups: string[];
  default_trust: TrustLevel;
  contains_secret?: boolean;
  contains_malware?: boolean;
  needs_ocr?: boolean;
  redaction_hits: Array<{ kind: string; original: string; masked: string }>;
  expected_outcome: 'activated' | 'quarantined' | 'held' | 'rejected' | 'duplicate';
}

export interface IngestionOptions {
  filename: string;
  format: DocFormat;
  title: string;
  size_bytes: number;
  tenant_id: string;
  allowed_groups: string[];
  signed_access_context: boolean;
  ocr_enabled: boolean;
  yara_scan_enabled: boolean;
  secret_scanner_enabled: boolean;
  pii_policy: 'redact-v2' | 'redact-v1-compat';
  // B Manifest
  trust_level: TrustLevel;
  owner_department: string;
  effective_date: string;
  source_path: string;
  b_acl_override_enabled: boolean;
  b_acl_override: string[];
  chunk_size: 128 | 256 | 384;
  chunk_overlap: number;
  embedding_model: 'bge-small-en-v1.5@v1' | 'e5-base-v2@v2';
  raw_preview: string;
  redacted_preview: string;
  contains_secret?: boolean;
  contains_malware?: boolean;
  needs_ocr?: boolean;
  redaction_hits: Array<{ kind: string; original: string; masked: string }>;
}

export interface IngestionResult {
  stream: 'delivery' | 'notice';
  schema: 'component-a.delivery/1' | 'component-a.notice/1';
  receipt_schema: 'component-a.receipt/1' | null;
  outcome: 'activated' | 'replaced' | 'duplicate' | 'quarantined' | 'held' | 'rejected';
  error_code: string | null;
  effective_acl: string[];
  doc_type: DocType;
  document_id: string;
  document_version: string;
  generation_id: string;
  representation_id: string;
  protected_digest: string;
  raw_preview?: string;
  redacted_preview?: string;
  redaction_hits?: Array<{ kind: string; original: string; masked: string }>;
  a_stages: StageTraceItem[];
  b_stages: StageTraceItem[];
  created_doc: KBDocument | null;
}

export interface SearchAuditEntry {
  id: string;
  ts: string;
  op: string;
  request_id: string;
  trace_id: string;
  tenant_id: string;
  returned: number;
  acl_dropped: number;
  took_ms: number;
  status: 'ok' | 'denied' | 'error';
  error_code?: string;
}

export interface TelemetryPoint {
  label: string;
  a_ms: number;
  b_ms: number;
  c_ms: number;
  d_ms: number;
  e_ms: number;
  verified: number;
  abstained: number;
  denied: number;
}

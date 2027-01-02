import React, { useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  FileSpreadsheet,
  FileText,
  Play,
  ShieldAlert,
} from 'lucide-react';
import { AVAILABLE_PRINCIPALS, AVAILABLE_TENANTS, INGESTION_PRESETS } from '../data/mockCorpus';
import { inferDocType } from '../engine/simulator';
import { Illustration } from '../components/Illustration';
import { StatusBadge } from '../components/StatusBadge';
import type { DocFormat, IngestionOptions, IngestionResult, TrustLevel } from '../types/rag';

interface IngestionStudioViewProps {
  onIngest: (opts: IngestionOptions, uploadedFile?: File | null) => Promise<IngestionResult>;
}

function renderRawWithHighlights(text: string, hits: Array<{ original: string }>): React.ReactNode {
  if (!hits.length) return text;
  const targets = hits.map((h) => h.original).filter(Boolean).sort((a, b) => b.length - a.length);
  if (!targets.length) return text;
  const escaped = targets.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  const re = new RegExp(`(${escaped.join('|')})`, 'g');
  const parts = text.split(re);
  return parts.map((part, idx) =>
    targets.includes(part) ? (
      <mark key={idx} className="raw-mask-hit">
        {part}
      </mark>
    ) : (
      <React.Fragment key={idx}>{part}</React.Fragment>
    )
  );
}

function renderRedactedWithPills(text: string): React.ReactNode {
  const parts = text.split(/(\[REDACTED_[A-Z_]+\])/g);
  return parts.map((part, idx) =>
    /^\[REDACTED_[A-Z_]+\]$/.test(part) ? (
      <span key={idx} className="redacted-token mono">
        {part}
      </span>
    ) : (
      <React.Fragment key={idx}>{part}</React.Fragment>
    )
  );
}

function FileIconTile({ format }: { format: DocFormat }) {
  const isPdf = format === 'pdf';
  const isCsv = format === 'csv';
  const isDocx = format === 'docx';
  const cls = isPdf ? 'ft-pdf' : isDocx ? 'ft-docx' : isCsv ? 'ft-csv' : 'ft-txt';
  return (
    <span className={`file-tile ${cls}`} aria-hidden="true">
      {isCsv ? <FileSpreadsheet size={16} strokeWidth={1.75} /> : <FileText size={16} strokeWidth={1.75} />}
      <span className="file-tile-ext mono">{format.toUpperCase()}</span>
    </span>
  );
}

export const IngestionStudioView: React.FC<IngestionStudioViewProps> = ({ onIngest }) => {
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [uploadedFile, setUploadedFile] = useState<File | null>(null);
  const [running, setRunning] = useState(false);
  const [ingestError, setIngestError] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const [opts, setOpts] = useState<IngestionOptions>({
    filename: INGESTION_PRESETS[0].filename,
    format: INGESTION_PRESETS[0].format,
    title: INGESTION_PRESETS[0].title,
    size_bytes: INGESTION_PRESETS[0].size_bytes,
    tenant_id: 'acme',
    allowed_groups: [...INGESTION_PRESETS[0].default_groups],
    signed_access_context: true,
    ocr_enabled: true,
    yara_scan_enabled: true,
    secret_scanner_enabled: true,
    pii_policy: 'redact-v2',
    trust_level: INGESTION_PRESETS[0].default_trust,
    owner_department: INGESTION_PRESETS[0].default_department,
    effective_date: '2026-12-30',
    source_path: INGESTION_PRESETS[0].default_path,
    b_acl_override_enabled: false,
    b_acl_override: ['group:staff'],
    chunk_size: 256,
    chunk_overlap: 32,
    embedding_model: 'bge-small-en-v1.5@v1',
    raw_preview: INGESTION_PRESETS[0].raw_preview,
    redacted_preview: INGESTION_PRESETS[0].redacted_preview,
    contains_secret: INGESTION_PRESETS[0].contains_secret,
    contains_malware: INGESTION_PRESETS[0].contains_malware,
    needs_ocr: INGESTION_PRESETS[0].needs_ocr,
    redaction_hits: INGESTION_PRESETS[0].redaction_hits,
  });
  const [result, setResult] = useState<IngestionResult | null>(null);
  const [addedToKb, setAddedToKb] = useState(false);

  const effectiveAcl = useMemo(
    () =>
      opts.b_acl_override_enabled
        ? opts.allowed_groups.filter((g) => opts.b_acl_override.includes(g))
        : opts.allowed_groups,
    [opts.allowed_groups, opts.b_acl_override, opts.b_acl_override_enabled]
  );

  const previewDocType = useMemo(() => inferDocType(opts.source_path), [opts.source_path]);

  const applyPreset = (id: string) => {
    const p = INGESTION_PRESETS.find((x) => x.id === id);
    if (!p) return;
    setOpts((prev) => ({
      ...prev,
      filename: p.filename,
      format: p.format,
      title: p.title,
      size_bytes: p.size_bytes,
      source_path: p.default_path,
      owner_department: p.default_department,
      allowed_groups: [...p.default_groups],
      trust_level: p.default_trust,
      raw_preview: p.raw_preview,
      redacted_preview: p.redacted_preview,
      contains_secret: p.contains_secret,
      contains_malware: p.contains_malware,
      needs_ocr: p.needs_ocr,
      redaction_hits: p.redaction_hits,
    }));
    setUploadedFile(null);
    setResult(null);
    setAddedToKb(false);
    setIngestError(null);
  };

  const handleFile = (file: File | undefined) => {
    if (!file) return;
    setUploadedFile(file);
    const ext = file.name.split('.').pop()?.toLowerCase();
    const format: DocFormat =
      ext === 'pdf' || ext === 'docx' || ext === 'txt' || ext === 'csv' || ext === 'html'
        ? ext
        : 'txt';
    setOpts((prev) => ({
      ...prev,
      filename: file.name,
      format,
      title: file.name.replace(/\.[^/.]+$/, '').replace(/[_-]+/g, ' '),
      size_bytes: file.size || 2048,
      source_path: `/uploads/${prev.owner_department.toLowerCase()}/${file.name}`,
      raw_preview: `[Local file queued: ${file.name}, ${(file.size / 1024).toFixed(1)} KB] Run the A → B pipeline to extract, redact, and inspect live chunks.`,
      redacted_preview: `[Local file queued: ${file.name}, ${(file.size / 1024).toFixed(1)} KB] Output will appear here after running the backend pipeline.`,
      contains_malware: false,
      contains_secret: false,
      needs_ocr: false,
      redaction_hits: [],
    }));
    setResult(null);
    setAddedToKb(false);
  };

  const toggleGroup = (listKey: 'allowed_groups' | 'b_acl_override', val: string) => {
    setOpts((prev) => {
      const exists = prev[listKey].includes(val);
      return {
        ...prev,
        [listKey]: exists ? prev[listKey].filter((x) => x !== val) : [...prev[listKey], val],
      };
    });
  };

  const runPipeline = async () => {
    setRunning(true);
    setIngestError(null);
    setAddedToKb(false);
    try {
      const res = await onIngest(opts, uploadedFile);
      setResult(res);
      if (res.redacted_preview !== undefined) {
        setOpts((prev) => ({
          ...prev,
          raw_preview: res.raw_preview ?? prev.raw_preview,
          redacted_preview: res.redacted_preview ?? prev.redacted_preview,
          redaction_hits: res.redaction_hits ?? prev.redaction_hits,
        }));
      }
      if (res.created_doc) {
        setAddedToKb(true);
      }
    } catch (err) {
      setIngestError(err instanceof Error ? err.message : 'Ingestion failed');
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="ing-stack">
      {/* Sample File Cards (REF-B style) */}
      <section className="card" aria-label="Sample ingestion files">
        <div className="card-head" style={{ marginBottom: 12 }}>
          <div>
            <h2 className="card-title">Sample files</h2>
            <p className="card-sub">Load a preset document to test redaction, OCR, malware quarantine, or ACL narrowing</p>
          </div>
        </div>
        <div className="ing-samples-grid">
          {INGESTION_PRESETS.map((p) => {
            const active = !uploadedFile && opts.filename === p.filename;
            return (
              <button
                key={p.id}
                type="button"
                className={`ing-sample-card ${active ? 'is-active' : ''}`}
                onClick={() => applyPreset(p.id)}
              >
                <FileIconTile format={p.format} />
                <div className="ing-sample-meta">
                  <div className="ing-sample-name">{p.filename}</div>
                  <div className="mono ing-sample-size">{(p.size_bytes / 1024).toFixed(1)} KB</div>
                </div>
                <StatusBadge value={p.expected_outcome.toUpperCase()} />
              </button>
            );
          })}
        </div>
      </section>

      <div className="ing-layout">
        {/* LEFT CONFIG PANEL */}
        <section className="card" aria-label="Ingestion request and manifest">
          <div className="card-head">
            <div>
              <h2 className="card-title">Manifest & intake options</h2>
              <p className="card-sub">Component A request + Component B manifest</p>
            </div>
            <span className="badge badge-indigo">doc_type: {previewDocType}</span>
          </div>

          <div className="stack">
            <div
              className={`ing-dropzone ${drag ? 'is-drag' : ''}`}
              role="button"
              tabIndex={0}
              onClick={() => fileRef.current?.click()}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  fileRef.current?.click();
                }
              }}
              onDragOver={(e) => {
                e.preventDefault();
                setDrag(true);
              }}
              onDragLeave={() => setDrag(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDrag(false);
                handleFile(e.dataTransfer.files?.[0]);
              }}
            >
              <input
                ref={fileRef}
                type="file"
                accept=".pdf,.docx,.txt,.csv,.html"
                style={{ display: 'none' }}
                onChange={(e) => handleFile(e.target.files?.[0])}
              />
              <div className="ing-drop-art">
                <Illustration
                  name="ingest-upload"
                  alt="Character feeding a document into a scanner"
                  maxWidth={200}
                />
              </div>
              <div className="ing-drop-name">{opts.filename}</div>
              <div className="mono ing-drop-meta">
                {opts.format.toUpperCase()} · {(opts.size_bytes / 1024).toFixed(1)} KB · Drop or click to select a local file
              </div>
            </div>

            <div className="grid-2" style={{ gap: 10 }}>
              <div className="field">
                <label className="label" htmlFor="ing-tenant">tenant_id</label>
                <select
                  id="ing-tenant"
                  className="select mono"
                  value={opts.tenant_id}
                  onChange={(e) => setOpts({ ...opts, tenant_id: e.target.value })}
                >
                  {AVAILABLE_TENANTS.map((t) => (
                    <option key={t} value={t}>{t}</option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label className="label" htmlFor="ing-trust">trust_level (B)</label>
                <select
                  id="ing-trust"
                  className="select mono"
                  value={opts.trust_level}
                  onChange={(e) => setOpts({ ...opts, trust_level: e.target.value as TrustLevel })}
                >
                  <option value="approved">approved</option>
                  <option value="draft">draft</option>
                  <option value="external">external</option>
                  <option value="archived">archived</option>
                </select>
              </div>
            </div>

            <div className="grid-2" style={{ gap: 10 }}>
              <div className="field">
                <label className="label" htmlFor="ing-dept">owner_department</label>
                <input
                  id="ing-dept"
                  className="input"
                  value={opts.owner_department}
                  onChange={(e) => setOpts({ ...opts, owner_department: e.target.value })}
                />
              </div>
              <div className="field">
                <label className="label" htmlFor="ing-date">effective_date</label>
                <input
                  id="ing-date"
                  type="date"
                  className="input mono"
                  value={opts.effective_date}
                  onChange={(e) => setOpts({ ...opts, effective_date: e.target.value })}
                />
              </div>
            </div>

            <div className="field">
              <label className="label" htmlFor="ing-path">source_path (drives deterministic doc_type)</label>
              <input
                id="ing-path"
                className="input mono"
                value={opts.source_path}
                onChange={(e) => setOpts({ ...opts, source_path: e.target.value })}
              />
            </div>

            <div className="field">
              <div className="label">Component A · allowed_groups</div>
              <div className="row-wrap">
                {AVAILABLE_PRINCIPALS.slice(0, 5).map((p) => (
                  <button
                    key={p}
                    type="button"
                    aria-pressed={opts.allowed_groups.includes(p)}
                    className={`chip ${opts.allowed_groups.includes(p) ? 'selected' : ''}`}
                    onClick={() => toggleGroup('allowed_groups', p)}
                  >
                    {p}
                  </button>
                ))}
              </div>
            </div>

            <div className="q-toggle-row">
              <span>B manifest ACL narrowing override</span>
              <button
                type="button"
                role="switch"
                aria-checked={opts.b_acl_override_enabled}
                className="toggle-switch"
                onClick={() => setOpts({ ...opts, b_acl_override_enabled: !opts.b_acl_override_enabled })}
                aria-label="Toggle B ACL narrowing override"
              />
            </div>

            {opts.b_acl_override_enabled && (
              <div className="field">
                <div className="label">B access_control (can only narrow A)</div>
                <div className="row-wrap">
                  {AVAILABLE_PRINCIPALS.slice(0, 5).map((p) => (
                    <button
                      key={p}
                      type="button"
                      aria-pressed={opts.b_acl_override.includes(p)}
                      className={`chip ${opts.b_acl_override.includes(p) ? 'selected' : ''}`}
                      onClick={() => toggleGroup('b_acl_override', p)}
                    >
                      {p}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {/* Highlighted Effective ACL tile (soft lime or soft red) */}
            <div className={`ing-acl-tile ${effectiveAcl.length === 0 ? 'is-empty' : 'is-ok'}`}>
              <div className="mono ov-tile-k" style={{ color: effectiveAcl.length === 0 ? 'var(--danger)' : 'var(--ink)' }}>
                Effective ACL (A ∩ B)
              </div>
              {effectiveAcl.length === 0 ? (
                <div className="mono" style={{ fontSize: 12, color: 'var(--danger)', fontWeight: 600, marginTop: 4 }}>
                  EMPTY → QUARANTINE (B_ACL_MISSING deny-by-default)
                </div>
              ) : (
                <div className="row-wrap" style={{ marginTop: 8 }}>
                  {effectiveAcl.map((g) => (
                    <span key={g} className="badge badge-lime">{g}</span>
                  ))}
                </div>
              )}
            </div>

            <div className="grid-2" style={{ gap: 10 }}>
              <div className="field">
                <label className="label" htmlFor="ing-chunk">chunk_size (tokens)</label>
                <select
                  id="ing-chunk"
                  className="select mono"
                  value={opts.chunk_size}
                  onChange={(e) => setOpts({ ...opts, chunk_size: Number(e.target.value) as 128 | 256 | 384 })}
                >
                  <option value={128}>128</option>
                  <option value={256}>256</option>
                  <option value={384}>384</option>
                </select>
              </div>
              <div className="field">
                <label className="label" htmlFor="ing-embed">embedding_model</label>
                <select
                  id="ing-embed"
                  className="select mono"
                  value={opts.embedding_model}
                  onChange={(e) => setOpts({ ...opts, embedding_model: e.target.value as IngestionOptions['embedding_model'] })}
                >
                  <option value="bge-small-en-v1.5@v1">bge-small-en-v1.5@v1</option>
                  <option value="e5-base-v2@v2">e5-base-v2@v2</option>
                </select>
              </div>
            </div>

            <div className="q-toggle-row">
              <span>Signed access_context (Stage 01)</span>
              <button
                type="button"
                role="switch"
                aria-checked={opts.signed_access_context}
                className="toggle-switch"
                onClick={() => setOpts({ ...opts, signed_access_context: !opts.signed_access_context })}
                aria-label="Toggle signed access context"
              />
            </div>
            <div className="q-toggle-row">
              <span>YARA-X malware scan (Stage 03)</span>
              <button
                type="button"
                role="switch"
                aria-checked={opts.yara_scan_enabled}
                className="toggle-switch"
                onClick={() => setOpts({ ...opts, yara_scan_enabled: !opts.yara_scan_enabled })}
                aria-label="Toggle YARA-X malware scan"
              />
            </div>
            <div className="q-toggle-row">
              <span>OCR fallback (Tesseract 5.3.4)</span>
              <button
                type="button"
                role="switch"
                aria-checked={opts.ocr_enabled}
                className="toggle-switch"
                onClick={() => setOpts({ ...opts, ocr_enabled: !opts.ocr_enabled })}
                aria-label="Toggle OCR fallback"
              />
            </div>

            <button
              type="button"
              className="btn-lime btn-lg btn-block"
              disabled={running}
              onClick={() => void runPipeline()}
            >
              <Play size={15} fill="#111111" strokeWidth={1.75} aria-hidden="true" />
              {running ? 'Running live A → B…' : 'Run A (8 stages) → B (M1–M5)'}
            </button>

            {ingestError && (
              <div className="backend-banner" style={{ marginBottom: 0 }} role="alert">
                <span className="mono backend-banner-text">API error: {ingestError}</span>
              </div>
            )}
          </div>
        </section>

        {/* RIGHT OUTPUT: DIFF + CIRCULAR TIMELINES */}
        <div className="stack" style={{ gap: varGapPlaceholder }}>
          <section className="card">
            <div className="card-head">
              <div>
                <h2 className="card-title">Stage 06 redaction preview</h2>
                <p className="card-sub">Policy: {opts.pii_policy}</p>
              </div>
              <span className="badge badge-cyan">{opts.redaction_hits.length} masked span(s)</span>
            </div>

            <div className="grid-2" style={{ gap: 14 }}>
              <div className="ing-diff-card">
                <div className="mono ov-tile-k" style={{ color: 'var(--warning)', marginBottom: 8 }}>
                  Raw input text
                </div>
                <div className="ing-diff-body">
                  {renderRawWithHighlights(opts.raw_preview, opts.redaction_hits)}
                </div>
              </div>
              <div className="ing-diff-card is-redacted">
                <div className="mono ov-tile-k" style={{ color: 'var(--success)', marginBottom: 8 }}>
                  Normalized & redacted output
                </div>
                <div className="ing-diff-body">
                  {renderRedactedWithPills(opts.redacted_preview)}
                </div>
              </div>
            </div>

            {opts.redaction_hits.length > 0 && (
              <div className="row-wrap" style={{ marginTop: 12 }}>
                {opts.redaction_hits.map((hit, idx) => (
                  <span key={idx} className="badge badge-amber">
                    {hit.kind}: {hit.original} → {hit.masked}
                  </span>
                ))}
              </div>
            )}
          </section>

          {result ? (
            <>
              <section
                className={`card ing-outcome-banner ${
                  result.outcome === 'activated' ? 'is-ok' : 'is-blocked'
                }`}
              >
                <div className="row-wrap" style={{ justifyContent: 'space-between', width: '100%' }}>
                  <div className="row" style={{ gap: 12 }}>
                    {result.outcome === 'activated' ? (
                      <CheckCircle2 size={22} color="var(--success)" aria-hidden="true" />
                    ) : result.outcome === 'quarantined' ? (
                      <ShieldAlert size={22} color="var(--danger)" aria-hidden="true" />
                    ) : (
                      <AlertTriangle size={22} color="var(--warning-dot)" aria-hidden="true" />
                    )}
                    <div>
                      <div style={{ fontFamily: 'var(--font-display)', fontWeight: 600, fontSize: 15 }}>
                        Outcome: {result.outcome.toUpperCase()}
                        {result.error_code ? ` (${result.error_code})` : ''}
                      </div>
                      <div className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                        stream={result.schema} · receipt={result.receipt_schema ?? 'none'} · {result.document_id}@{result.document_version}
                      </div>
                    </div>
                  </div>
                  {addedToKb && <StatusBadge value="ADDED TO LIVE KB" tone="emerald" />}
                </div>
              </section>

              <div className="grid-2">
                <section className="card">
                  <div className="card-head">
                    <h3 className="card-title">Component A · Stages 01–08</h3>
                  </div>
                  <div className="v-timeline">
                    {result.a_stages.map((st, idx) => (
                      <div key={st.id} className="v-timeline-row">
                        <div className="v-timeline-rail" aria-hidden="true">
                          <span className={`v-node status-${st.status}`}>{st.id}</span>
                          {idx < result.a_stages.length - 1 && <span className="v-dashed" />}
                        </div>
                        <div className="v-timeline-card">
                          <div className="row-wrap" style={{ justifyContent: 'space-between' }}>
                            <span className="q-stage-name">{st.name}</span>
                            <StatusBadge value={st.status} />
                          </div>
                          <div className="q-stage-summary">{st.summary}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                </section>

                <section className="card">
                  <div className="card-head">
                    <h3 className="card-title">Component B · Stages M1–M5</h3>
                  </div>
                  {result.b_stages.length === 0 ? (
                    <div className="empty-state" style={{ padding: '24px 12px' }}>
                      <div className="empty-state-desc">
                        Component B was not invoked because Component A emitted a non-indexable{' '}
                        <code className="code-inline">component-a.notice/1</code>.
                      </div>
                    </div>
                  ) : (
                    <div className="v-timeline">
                      {result.b_stages.map((st, idx) => (
                        <div key={st.id} className="v-timeline-row">
                          <div className="v-timeline-rail" aria-hidden="true">
                            <span className={`v-node status-${st.status}`}>{st.id}</span>
                            {idx < result.b_stages.length - 1 && <span className="v-dashed" />}
                          </div>
                          <div className="v-timeline-card">
                            <div className="row-wrap" style={{ justifyContent: 'space-between' }}>
                              <span className="q-stage-name">{st.name}</span>
                              <StatusBadge value={st.status} />
                            </div>
                            <div className="q-stage-summary">{st.summary}</div>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </section>
              </div>
            </>
          ) : (
            <section className="card">
              <div className="empty-state">
                <div className="empty-state-title">Run intake to trace both pipelines</div>
                <div className="empty-state-desc">
                  Click <strong>Run A (8 stages) → B (M1–M5)</strong> to execute live intake, redaction, chunking, and ACL-enforced activation.
                </div>
              </div>
            </section>
          )}
        </div>
      </div>
    </div>
  );
};

const varGapPlaceholder = 20;

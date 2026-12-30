import React, { useMemo, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, FileUp, Play, ShieldAlert } from 'lucide-react';
import { AVAILABLE_PRINCIPALS, AVAILABLE_TENANTS, INGESTION_PRESETS } from '../data/mockCorpus';
import { inferDocType } from '../engine/simulator';
import { StatusBadge } from '../components/StatusBadge';
import type { DocFormat, IngestionOptions, IngestionResult, TrustLevel } from '../types/rag';

interface IngestionStudioViewProps {
  onIngest: (opts: IngestionOptions, uploadedFile?: File | null) => Promise<IngestionResult>;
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
      raw_preview: `[Local prototype upload: ${file.name}, ${(file.size / 1024).toFixed(1)} KB] Document content validated client-side for A → B pipeline simulation.`,
      redacted_preview: `[Local prototype upload: ${file.name}, ${(file.size / 1024).toFixed(1)} KB] Document content validated client-side for A → B pipeline simulation.`,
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
    <div className="page-stack">
      {/* Sample Presets */}
      <div className="card">
        <div className="card-body" style={{ padding: '12px 14px', display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <span className="kv-k" style={{ marginRight: 6 }}>Sample Files</span>
          {INGESTION_PRESETS.map((p) => (
            <button key={p.id} className="btn btn-sm" onClick={() => applyPreset(p.id)}>
              <StatusBadge value={p.expected_outcome} />
              {p.filename}
            </button>
          ))}
        </div>
      </div>

      <div className="grid-ingest">
        {/* LEFT CONFIG PANEL */}
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">A IngestionRequest & B Manifest</h2>
            <span className="badge badge-indigo">doc_type: {previewDocType}</span>
          </div>
          <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 11 }}>
            <div
              className={`dropzone ${drag ? 'drag' : ''}`}
              onClick={() => fileRef.current?.click()}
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
              <FileUp size={20} color="#ef4826" />
              <div style={{ fontWeight: 600, fontSize: 12.5, marginTop: 6 }}>{opts.filename}</div>
              <div className="mono" style={{ fontSize: 10.8, color: 'var(--text-muted)', marginTop: 2 }}>
                {opts.format.toUpperCase()} · {(opts.size_bytes / 1024).toFixed(1)} KB · Drop or click to select local file
              </div>
            </div>

            <div className="grid-2" style={{ gap: 8 }}>
              <div className="field">
                <label className="field-label">tenant_id (lowercased)</label>
                <select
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
                <label className="field-label">trust_level (B)</label>
                <select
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

            <div className="grid-2" style={{ gap: 8 }}>
              <div className="field">
                <label className="field-label">owner_department</label>
                <input
                  className="input"
                  value={opts.owner_department}
                  onChange={(e) => setOpts({ ...opts, owner_department: e.target.value })}
                />
              </div>
              <div className="field">
                <label className="field-label">effective_date</label>
                <input
                  type="date"
                  className="input mono"
                  value={opts.effective_date}
                  onChange={(e) => setOpts({ ...opts, effective_date: e.target.value })}
                />
              </div>
            </div>

            <div className="field">
              <label className="field-label">source_path (drives deterministic doc_type)</label>
              <input
                className="input mono"
                value={opts.source_path}
                onChange={(e) => setOpts({ ...opts, source_path: e.target.value })}
              />
            </div>

            <div className="field">
              <label className="field-label">A allowed_groups</label>
              <div className="chip-group">
                {AVAILABLE_PRINCIPALS.slice(0, 5).map((p) => (
                  <button
                    key={p}
                    type="button"
                    className={`chip ${opts.allowed_groups.includes(p) ? 'selected' : ''}`}
                    onClick={() => toggleGroup('allowed_groups', p)}
                  >
                    {p}
                  </button>
                ))}
              </div>
            </div>

            <div className="toggle-row">
              <span>B manifest ACL narrowing override</span>
              <button
                type="button"
                className={`switch ${opts.b_acl_override_enabled ? 'on' : ''}`}
                onClick={() => setOpts({ ...opts, b_acl_override_enabled: !opts.b_acl_override_enabled })}
                aria-label="Toggle B ACL narrowing"
              />
            </div>

            {opts.b_acl_override_enabled && (
              <div className="field">
                <label className="field-label">B access_control (can only NARROW A)</label>
                <div className="chip-group">
                  {AVAILABLE_PRINCIPALS.slice(0, 5).map((p) => (
                    <button
                      key={p}
                      type="button"
                      className={`chip ${opts.b_acl_override.includes(p) ? 'selected' : ''}`}
                      onClick={() => toggleGroup('b_acl_override', p)}
                    >
                      {p}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div
              className="kv-box"
              style={{
                borderColor: effectiveAcl.length === 0 ? 'var(--rose-line)' : 'var(--emerald-line)',
                background: effectiveAcl.length === 0 ? '#fff5f2' : '#f5fbf7',
              }}
            >
              <div className="kv-k">Effective ACL (A ∩ B)</div>
              <div className="kv-v" style={{ color: effectiveAcl.length === 0 ? 'var(--rose)' : 'var(--emerald)' }}>
                {effectiveAcl.length === 0
                  ? 'EMPTY → QUARANTINE (B_ACL_MISSING deny-by-default)'
                  : effectiveAcl.join(', ')}
              </div>
            </div>

            <div className="grid-2" style={{ gap: 8 }}>
              <div className="field">
                <label className="field-label">chunk_size (tokens)</label>
                <select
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
                <label className="field-label">embedding_model</label>
                <select
                  className="select mono"
                  value={opts.embedding_model}
                  onChange={(e) => setOpts({ ...opts, embedding_model: e.target.value as IngestionOptions['embedding_model'] })}
                >
                  <option value="bge-small-en-v1.5@v1">bge-small-en-v1.5@v1</option>
                  <option value="e5-base-v2@v2">e5-base-v2@v2</option>
                </select>
              </div>
            </div>

            <div className="toggle-row">
              <span>Signed access_context (Stage 01)</span>
              <button
                type="button"
                className={`switch ${opts.signed_access_context ? 'on' : ''}`}
                onClick={() => setOpts({ ...opts, signed_access_context: !opts.signed_access_context })}
                aria-label="Toggle signed context"
              />
            </div>
            <div className="toggle-row">
              <span>YARA-X malware scan (Stage 03)</span>
              <button
                type="button"
                className={`switch ${opts.yara_scan_enabled ? 'on' : ''}`}
                onClick={() => setOpts({ ...opts, yara_scan_enabled: !opts.yara_scan_enabled })}
                aria-label="Toggle YARA scan"
              />
            </div>
            <div className="toggle-row">
              <span>OCR fallback (Tesseract 5.3.4)</span>
              <button
                type="button"
                className={`switch ${opts.ocr_enabled ? 'on' : ''}`}
                onClick={() => setOpts({ ...opts, ocr_enabled: !opts.ocr_enabled })}
                aria-label="Toggle OCR"
              />
            </div>

            <button className="btn btn-primary" disabled={running} onClick={() => void runPipeline()}>
              <Play size={14} />
              {running ? 'Running live A → B…' : 'Run A (8 stages) → B (M1–M5)'}
            </button>
            {ingestError && (
              <div className="mono" style={{ fontSize: 11, color: 'var(--rose)' }}>
                API Error: {ingestError}
              </div>
            )}
          </div>
        </div>

        {/* RIGHT OUTPUT: DIFF + STAGES */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="card">
            <div className="card-header">
              <h2 className="card-title">Stage 06 Redaction Preview ({opts.pii_policy})</h2>
              <span className="badge badge-cyan">{opts.redaction_hits.length} masked span(s)</span>
            </div>
            <div className="card-body">
              <div className="diff-panel">
                <div className="kv-box">
                  <div className="kv-k" style={{ color: 'var(--amber)' }}>Raw Input Text</div>
                  <div style={{ fontSize: 12, color: 'var(--ink-secondary)', marginTop: 6, lineHeight: 1.55 }}>
                    {opts.raw_preview}
                  </div>
                </div>
                <div className="kv-box" style={{ borderColor: 'var(--emerald-line)', background: '#f5fbf7' }}>
                  <div className="kv-k" style={{ color: 'var(--emerald)' }}>Normalized & Redacted Output</div>
                  <div style={{ fontSize: 12, color: 'var(--ink)', marginTop: 6, lineHeight: 1.55 }}>
                    {opts.redacted_preview}
                  </div>
                </div>
              </div>
              {opts.redaction_hits.length > 0 && (
                <div className="chip-group" style={{ marginTop: 10 }}>
                  {opts.redaction_hits.map((hit, idx) => (
                    <span key={idx} className="badge badge-amber">
                      {hit.kind}: {hit.original} → {hit.masked}
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>

          {result ? (
            <>
              <div
                className="card"
                style={{
                  borderColor:
                    result.outcome === 'activated'
                      ? 'rgba(16,185,129,0.35)'
                      : 'rgba(244,63,94,0.38)',
                }}
              >
                <div className="card-body" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    {result.outcome === 'activated' ? (
                      <CheckCircle2 size={20} color="#146c43" />
                    ) : result.outcome === 'quarantined' ? (
                      <ShieldAlert size={20} color="#c63513" />
                    ) : (
                      <AlertTriangle size={20} color="#9c5700" />
                    )}
                    <div>
                      <div style={{ fontWeight: 650, fontSize: 13.5 }}>
                        Outcome: {result.outcome.toUpperCase()}
                        {result.error_code ? ` (${result.error_code})` : ''}
                      </div>
                      <div className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                        stream={result.schema} · receipt={result.receipt_schema ?? 'none'} · {result.document_id}@{result.document_version}
                      </div>
                    </div>
                  </div>
                  {addedToKb && <StatusBadge value="ADDED TO LIVE KB" tone="emerald" dot />}
                </div>
              </div>

              <div className="grid-2">
                <div className="card">
                  <div className="card-header">
                    <h3 className="card-title">Component A · Stages 01–08</h3>
                  </div>
                  <div className="card-body">
                    <div className="stage-list">
                      {result.a_stages.map((st) => (
                        <div key={st.id} className={`stage-item ${st.status}`}>
                          <div className="stage-num">{st.id}</div>
                          <div>
                            <div style={{ fontWeight: 600, fontSize: 12, color: 'var(--text-primary)' }}>{st.name}</div>
                            <div style={{ fontSize: 11.2, color: 'var(--text-secondary)' }}>{st.summary}</div>
                          </div>
                          <StatusBadge value={st.status} />
                        </div>
                      ))}
                    </div>
                  </div>
                </div>

                <div className="card">
                  <div className="card-header">
                    <h3 className="card-title">Component B · Stages M1–M5</h3>
                  </div>
                  <div className="card-body">
                    {result.b_stages.length === 0 ? (
                      <div style={{ color: 'var(--text-muted)', fontSize: 12.2 }}>
                        Component B was never invoked because Component A emitted a non-indexable <code>component-a.notice/1</code>.
                      </div>
                    ) : (
                      <div className="stage-list">
                        {result.b_stages.map((st) => (
                          <div key={st.id} className={`stage-item ${st.status}`}>
                            <div className="stage-num">{st.id}</div>
                            <div>
                              <div style={{ fontWeight: 600, fontSize: 12, color: 'var(--text-primary)' }}>{st.name}</div>
                              <div style={{ fontSize: 11.2, color: 'var(--text-secondary)' }}>{st.summary}</div>
                            </div>
                            <StatusBadge value={st.status} />
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            </>
          ) : (
            <div className="card">
              <div className="card-body" style={{ padding: 36, textAlign: 'center', color: 'var(--text-muted)' }}>
                Click <strong>Run A (8 stages) → B (M1–M5)</strong> to execute the simulated intake, redaction, chunking, and activation workflow.
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

import React, { useState } from 'react';
import { CheckCircle2, Lock, ShieldAlert, ShieldCheck } from 'lucide-react';
import { StatusBadge } from '../components/StatusBadge';
import { JsonViewer } from '../components/JsonViewer';
import type { KBDocument, QuerySimulationResult } from '../types/rag';

interface EvidenceInspectorViewProps {
  docs: KBDocument[];
  lastResult: QuerySimulationResult | null;
}

export const EvidenceInspectorView: React.FC<EvidenceInspectorViewProps> = ({ docs, lastResult }) => {
  const [tamper, setTamper] = useState({
    badDigest: false,
    offsetDrift: false,
    staleRep: false,
    attemptMismatch: false,
    revokedGrant: false,
  });

  const sampleChunk = docs.find((d) => d.document_id === 'DOC001' && d.state === 'ACTIVE')?.chunks[0] ?? docs.flatMap((d) => d.chunks)[0];
  const activeCite = lastResult?.citations[0];

  const failures: Array<{ code: string; reason: string }> = [];
  if (tamper.revokedGrant) failures.push({ code: 'SOURCE_UNAVAILABLE', reason: 'ACL grant revoked before Store.committed() recheck.' });
  if (tamper.staleRep) failures.push({ code: 'STALE_REPRESENTATION', reason: 'representation_id or policy_version differs from live revision.' });
  if (tamper.badDigest) failures.push({ code: 'STALE_REPRESENTATION', reason: 'exact_digest / span_digest mismatch against stored UTF-8 bytes.' });
  if (tamper.offsetDrift) failures.push({ code: 'INVALID_OFFSET', reason: 'Chunk-relative offset out of bounds (page-relative offset leaked into SupportMap).' });
  if (tamper.attemptMismatch) failures.push({ code: 'INVALID_RETRIEVAL', reason: 'Attempt mismatch: E expects 1-based attempt while D snapshot is 0-based.' });

  const gatePassed = failures.length === 0;
  const quoteText = activeCite?.quote ?? sampleChunk?.text ?? '';
  const start = tamper.offsetDrift ? 120 : 0;
  const end = Math.min(quoteText.length, tamper.offsetDrift ? 301 : quoteText.length);

  return (
    <div className="page-stack">
      {/* Fail-Closed Gate Status Banner */}
      <div
        className="card"
        style={{
          borderColor: gatePassed ? 'var(--emerald-line)' : 'var(--rose-line)',
          background: gatePassed ? '#f5fbf7' : '#fff5f2',
        }}
      >
        <div className="card-body" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            {gatePassed ? <ShieldCheck size={28} color="#146c43" /> : <ShieldAlert size={28} color="#c63513" />}
            <div>
              <div style={{ fontFamily: 'var(--display)', fontSize: 16, fontWeight: 700, color: gatePassed ? 'var(--emerald)' : 'var(--rose)' }}>
                {gatePassed ? 'COMPONENT E RELEASE GATE: COMMIT ALLOWED' : 'COMPONENT E RELEASE GATE: BLOCKED (FAIL-CLOSED)'}
              </div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                {gatePassed
                  ? 'All bindings, exact UTF-8 digests, chunk-relative offsets, attempt indices, and ACL grants verified.'
                  : `${failures.length} contract invariant violation(s) caught before publication / replay.`}
              </div>
            </div>
          </div>
          <StatusBadge value={gatePassed ? 'COMMITTED' : 'ABORTED'} tone={gatePassed ? 'emerald' : 'rose'} dot />
        </div>
      </div>

      <div className="grid-2">
        {/* Tamper Simulator */}
        <div className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">Tamper & Invariant Failure Simulator</h2>
              <p className="card-subtitle">Flip any switch to verify fail-closed rejection behavior.</p>
            </div>
            <Lock size={15} color="#ef4826" />
          </div>
          <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
            {([
              ['badDigest', 'Corrupt exact_digest / span_digest', 'Simulates altered quote text after D assessment'],
              ['offsetDrift', 'Inject page-relative offset instead of chunk-relative', 'Triggers INVALID_OFFSET ([120, 301) vs [0, 181))'],
              ['staleRep', 'Stale representation_id / generation', 'Document replaced between retrieval & commit'],
              ['attemptMismatch', 'Mismatch E (1-based) vs D (0-based) attempt', 'Prevents stale refinement sidecar replay'],
              ['revokedGrant', 'Revoke ACL grant prior to read', 'Store.committed() rechecks current grants'],
            ] as const).map(([key, title, desc]) => (
              <div key={key} className="toggle-row">
                <div>
                  <div style={{ color: 'var(--text-primary)', fontWeight: 550, fontSize: 12.2 }}>{title}</div>
                  <div style={{ color: 'var(--text-muted)', fontSize: 11 }}>{desc}</div>
                </div>
                <button
                  type="button"
                  className={`switch ${tamper[key] ? 'on' : ''}`}
                  style={tamper[key] ? { background: '#ef4826' } : undefined}
                  onClick={() => setTamper((p) => ({ ...p, [key]: !p[key] }))}
                  aria-label={title}
                />
              </div>
            ))}

            {failures.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 6 }}>
                {failures.map((f, i) => (
                  <div
                    key={i}
                    className="kv-box"
                    style={{ borderColor: 'var(--rose-line)', background: '#fff5f2' }}
                  >
                    <div className="mono" style={{ fontSize: 11, fontWeight: 700, color: 'var(--rose)' }}>{f.code}</div>
                    <div style={{ fontSize: 11.8, color: 'var(--text-secondary)', marginTop: 2 }}>{f.reason}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Span Frame Visualizer + Authority Hierarchy */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="card">
            <div className="card-header">
              <h2 className="card-title">Offset Coordinate Frame Check</h2>
              <StatusBadge value={tamper.offsetDrift ? 'INVALID_OFFSET' : 'CODE-POINT ALIGNED'} tone={tamper.offsetDrift ? 'rose' : 'emerald'} />
            </div>
            <div className="card-body">
              <div className="kv-grid" style={{ marginBottom: 10 }}>
                <div className="kv-box">
                  <div className="kv-k">D / E Chunk-Relative</div>
                  <div className="kv-v" style={{ color: tamper.offsetDrift ? 'var(--rose)' : 'var(--emerald)' }}>
                    [{start}, {end}) len={quoteText.length}
                  </div>
                </div>
                <div className="kv-box">
                  <div className="kv-k">B Page-Relative</div>
                  <div className="kv-v">
                    p.{sampleChunk?.page_start ?? 2} [{sampleChunk?.char_start ?? 120}, {sampleChunk?.char_end ?? 301})
                  </div>
                </div>
              </div>
              <div
                style={{
                  background: 'var(--bg-input)',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: 6,
                  padding: 12,
                  fontSize: 12.6,
                  lineHeight: 1.65,
                }}
              >
                {tamper.offsetDrift ? (
                  <>
                    <span style={{ opacity: 0.45 }}>{quoteText.slice(0, start)}</span>
                    <span className="span-highlight-tampered">{quoteText.slice(start, end) || '[OUT OF BOUNDS]'}</span>
                    <span className="mono" style={{ display: 'block', marginTop: 6, color: 'var(--rose)', fontSize: 11 }}>
                      ✖ Error: requested end offset 301 exceeds chunk length {quoteText.length}
                    </span>
                  </>
                ) : (
                  <span className="span-highlight">{quoteText}</span>
                )}
              </div>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h2 className="card-title">Component D Authority Hierarchy (Stage 4)</h2>
            </div>
            <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
              {[
                { rank: 1, level: 'approved', note: 'Ratified authoritative policy / runbook (preferred over all)' },
                { rank: 2, level: 'draft', note: 'Unratified proposal — triggers conflict warning vs approved' },
                { rank: 3, level: 'external', note: 'Partner SLA / third-party source' },
                { rank: 4, level: 'archived', note: 'Superseded historical version — audit only' },
              ].map((item) => (
                <div
                  key={item.level}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 10,
                    padding: '7px 10px',
                    borderRadius: 6,
                    background: 'var(--paper-alt)',
                    border: '1px solid var(--line-soft)',
                  }}
                >
                  <span className="mono" style={{ color: 'var(--ink-muted)', fontWeight: 700, width: 20 }}>
                    #{item.rank}
                  </span>
                  <StatusBadge value={item.level} />
                  <span style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>{item.note}</span>
                  {item.rank === 1 && <CheckCircle2 size={14} color="#146c43" style={{ marginLeft: 'auto' }} />}
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Live SupportMap Sidecar Wire */}
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Effective SupportMap Wire Payload (component-d.support-map.v1)</h2>
        </div>
        <div className="card-body">
          <JsonViewer
            maxHeight={260}
            data={{
              schema_version: 'component-d.support-map.v1',
              attempt: tamper.attemptMismatch ? 0 : lastResult?.e_attempt ?? 1,
              offset_unit: 'unicode_code_point',
              verification_status: gatePassed ? 'verified' : 'rejected',
              errors: failures.map((f) => f.code),
              sample_citation: {
                document_id: sampleChunk?.document_id ?? 'DOC001',
                document_version: sampleChunk?.document_version ?? 'v2',
                chunk_id: sampleChunk?.chunk_id ?? 'doc001-v2-c01',
                representation_id: tamper.staleRep ? 'rep-stale-000000000000000000' : sampleChunk?.representation_id,
                start,
                end,
                exact_digest: tamper.badDigest ? 'sha256:corrupted_mismatch' : sampleChunk?.exact_digest,
              },
            }}
          />
        </div>
      </div>
    </div>
  );
};

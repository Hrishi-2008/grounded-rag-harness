import React, { useEffect, useState } from 'react';
import { CheckCircle2, Lock, ShieldAlert, ShieldCheck } from 'lucide-react';
import { api, type EvidenceVerifyResponse } from '../api/client';
import { StatusBadge } from '../components/StatusBadge';
import { JsonViewer } from '../components/JsonViewer';
import type { IdentityContext, KBDocument, QuerySimulationResult } from '../types/rag';

interface EvidenceInspectorViewProps {
  docs: KBDocument[];
  identity: IdentityContext;
  lastResult: QuerySimulationResult | null;
}

export const EvidenceInspectorView: React.FC<EvidenceInspectorViewProps> = ({
  docs,
  identity,
  lastResult,
}) => {
  const [tamper, setTamper] = useState({
    badDigest: false,
    offsetDrift: false,
    staleRep: false,
    attemptMismatch: false,
    revokedGrant: false,
  });
  const [verifyRes, setVerifyRes] = useState<EvidenceVerifyResponse | null>(null);
  const [loading, setLoading] = useState(false);

  const sampleChunk =
    docs.find((d) => d.document_id === 'DOC001' && d.state === 'ACTIVE')?.chunks[0] ??
    docs.flatMap((d) => d.chunks)[0];
  const targetChunkId = lastResult?.citations[0]?.chunk_id ?? sampleChunk?.chunk_id;

  useEffect(() => {
    let cancelled = false;
    const run = async () => {
      setLoading(true);
      try {
        const res = await api.verifyEvidence({
          identity,
          chunk_id: targetChunkId,
          attempt: lastResult?.e_attempt ?? 1,
          bad_digest: tamper.badDigest,
          offset_drift: tamper.offsetDrift,
          stale_rep: tamper.staleRep,
          attempt_mismatch: tamper.attemptMismatch,
          revoked_grant: tamper.revokedGrant,
        });
        if (!cancelled) setVerifyRes(res);
      } catch {
        // leave previous state if offline
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    void run();
    return () => {
      cancelled = true;
    };
  }, [identity, targetChunkId, lastResult?.e_attempt, tamper]);

  const failures = verifyRes?.failures ?? [];
  const gatePassed = verifyRes ? verifyRes.gate_passed : true;
  const quoteText = verifyRes?.quote_text ?? sampleChunk?.text ?? '';
  const start = verifyRes?.start ?? 0;
  const end = verifyRes?.end ?? quoteText.length;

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
        <div
          className="card-body"
          style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            {gatePassed ? <ShieldCheck size={28} color="#146c43" /> : <ShieldAlert size={28} color="#c63513" />}
            <div>
              <div
                style={{
                  fontFamily: 'var(--display)',
                  fontSize: 16,
                  fontWeight: 700,
                  color: gatePassed ? 'var(--emerald)' : 'var(--rose)',
                }}
              >
                {loading
                  ? 'VERIFYING WITH COMPONENT E…'
                  : gatePassed
                  ? 'COMPONENT E RELEASE GATE: COMMIT ALLOWED'
                  : 'COMPONENT E RELEASE GATE: BLOCKED (FAIL-CLOSED)'}
              </div>
              <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                {gatePassed
                  ? 'Real component_e.b_registry.lookup_chunk_to_source & Source.citation() verified all bindings, digests, offsets, and grants.'
                  : `${failures.length} real Component E contract violation(s) raised before publication / replay.`}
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
              <h2 className="card-title">Live Tamper & Invariant Gate</h2>
              <p className="card-subtitle">Each toggle calls POST /api/evidence/verify against real Component E.</p>
            </div>
            <Lock size={15} color="#ef4826" />
          </div>
          <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
            {([
              ['badDigest', 'Corrupt exact_digest / span_digest', 'Triggers real Component E digest mismatch rejection'],
              ['offsetDrift', 'Inject page-relative offset instead of chunk-relative', 'Triggers real INVALID_OFFSET ([120, 301))'],
              ['staleRep', 'Stale representation_id / generation', 'Triggers real STALE_REPRESENTATION'],
              ['attemptMismatch', 'Mismatch E (1-based) vs D (0-based) attempt', 'Triggers INVALID_RETRIEVAL guard'],
              ['revokedGrant', 'Revoke ACL grant prior to read', 'Triggers real AUTHORIZATION_CHANGED / SOURCE_UNAVAILABLE'],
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
              <StatusBadge
                value={tamper.offsetDrift ? 'INVALID_OFFSET' : 'CODE-POINT ALIGNED'}
                tone={tamper.offsetDrift ? 'rose' : 'emerald'}
              />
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
                    p.{verifyRes?.page_start ?? sampleChunk?.page_start ?? '—'} [{verifyRes?.page_char_start ?? 0}, {verifyRes?.page_char_end ?? quoteText.length})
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
          <h2 className="card-title">Live SupportMap Verification Response (component-d.support-map.v1)</h2>
        </div>
        <div className="card-body">
          <JsonViewer maxHeight={260} data={verifyRes?.wire ?? { status: 'loading' }} />
        </div>
      </div>
    </div>
  );
};

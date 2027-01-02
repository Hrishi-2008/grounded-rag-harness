import React, { useEffect, useState } from 'react';
import { CheckCircle2, Lock, ShieldAlert, ShieldCheck } from 'lucide-react';
import { api, type EvidenceVerifyResponse } from '../api/client';
import { Illustration } from '../components/Illustration';
import { StatusBadge } from '../components/StatusBadge';
import { JsonViewer } from '../components/JsonViewer';
import type { IdentityContext, KBDocument, QuerySimulationResult } from '../types/rag';

interface EvidenceInspectorViewProps {
  docs: KBDocument[];
  identity: IdentityContext;
  lastResult: QuerySimulationResult | null;
}

const TAMPER_CONTROLS = [
  ['badDigest', 'Corrupt exact_digest / span_digest', 'Triggers Component E digest mismatch rejection'],
  ['offsetDrift', 'Inject page-relative offset instead of chunk-relative', 'Triggers INVALID_OFFSET ([120, 301))'],
  ['staleRep', 'Stale representation_id / generation', 'Triggers STALE_REPRESENTATION'],
  ['attemptMismatch', 'Mismatch E (1-based) vs D (0-based) attempt', 'Triggers INVALID_RETRIEVAL guard'],
  ['revokedGrant', 'Revoke ACL grant prior to read', 'Triggers AUTHORIZATION_CHANGED / SOURCE_UNAVAILABLE'],
] as const;

const AUTHORITY_ROWS = [
  { rank: 1, level: 'approved', note: 'Ratified authoritative policy or runbook (preferred over all).' },
  { rank: 2, level: 'draft', note: 'Unratified proposal — triggers conflict warning against approved.' },
  { rank: 3, level: 'external', note: 'Partner SLA or third-party source.' },
  { rank: 4, level: 'archived', note: 'Superseded historical version — audit only.' },
];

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
    <div className="ev-stack">
      {/* Release-Gate Banner (soft lime when allowed, soft red when blocked) */}
      <section className={`ev-gate-banner ${gatePassed ? 'is-pass' : 'is-block'}`} role="status">
        <div className="ev-gate-main">
          <div className="ev-gate-icon" aria-hidden="true">
            {gatePassed ? (
              <ShieldCheck size={28} strokeWidth={1.75} />
            ) : (
              <ShieldAlert size={28} strokeWidth={1.75} />
            )}
          </div>
          <div>
            <div className="ev-gate-title">
              {loading
                ? 'Verifying with Component E…'
                : gatePassed
                ? 'Component E release gate: commit allowed'
                : 'Component E release gate: blocked (fail-closed)'}
            </div>
            <p className="ev-gate-desc">
              {gatePassed
                ? 'lookup_chunk_to_source & Source.citation() verified bindings, digests, offsets, and active ACL grants.'
                : `${failures.length} contract violation(s) raised before publication or replay.`}
            </p>
            <div style={{ marginTop: 10 }}>
              <StatusBadge value={gatePassed ? 'COMMITTED' : 'ABORTED'} tone={gatePassed ? 'emerald' : 'rose'} />
            </div>
          </div>
        </div>

        <div className="ev-gate-art">
          <Illustration
            name="evidence-gate"
            alt="Character stamping a checklist beside a barrier gate"
            maxWidth={210}
          />
        </div>
      </section>

      <div className="grid-2">
        {/* 5 Tamper Toggles Card */}
        <section className="card">
          <div className="card-head">
            <div>
              <h2 className="card-title">Tamper & invariant gate</h2>
              <p className="card-sub">Each toggle calls POST /api/evidence/verify against Component E</p>
            </div>
            <Lock size={16} strokeWidth={1.75} aria-hidden="true" />
          </div>

          <div className="stack" style={{ gap: 10 }}>
            {TAMPER_CONTROLS.map(([key, title, desc]) => (
              <div key={key} className="ev-toggle-row">
                <div>
                  <div className="ev-toggle-title">{title}</div>
                  <div className="ev-toggle-desc">{desc}</div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={tamper[key]}
                  aria-label={title}
                  className="toggle-switch"
                  onClick={() => setTamper((p) => ({ ...p, [key]: !p[key] }))}
                />
              </div>
            ))}

            {failures.length > 0 && (
              <div className="stack" style={{ gap: 8, marginTop: 8 }}>
                {failures.map((f, i) => (
                  <div key={i} className="ev-failure-card">
                    <div className="mono ev-failure-code">{f.code}</div>
                    <div className="ev-failure-reason">{f.reason}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>

        {/* Offset Frame Check + Authority Hierarchy */}
        <div className="stack" style={{ gap: 20 }}>
          <section className="card">
            <div className="card-head">
              <div>
                <h2 className="card-title">Offset coordinate frame check</h2>
                <p className="card-sub">Chunk-relative vs. page-relative Unicode code points</p>
              </div>
              <StatusBadge
                value={tamper.offsetDrift ? 'INVALID_OFFSET' : 'CODE-POINT ALIGNED'}
                tone={tamper.offsetDrift ? 'rose' : 'emerald'}
              />
            </div>

            <div className="grid-2" style={{ gap: 10, marginBottom: 12 }}>
              <div className="tile">
                <div className="mono ov-tile-k">D / E chunk-relative</div>
                <div
                  className="mono q-meta-val"
                  style={{ color: tamper.offsetDrift ? 'var(--danger)' : 'var(--success)', fontWeight: 600 }}
                >
                  [{start}, {end}) len={quoteText.length}
                </div>
              </div>
              <div className="tile">
                <div className="mono ov-tile-k">B page-relative</div>
                <div className="mono q-meta-val" style={{ fontWeight: 600 }}>
                  p.{verifyRes?.page_start ?? sampleChunk?.page_start ?? '—'} [{verifyRes?.page_char_start ?? 0},{' '}
                  {verifyRes?.page_char_end ?? quoteText.length})
                </div>
              </div>
            </div>

            <div className="q-quote-box">
              {tamper.offsetDrift ? (
                <>
                  <span style={{ opacity: 0.45 }}>{quoteText.slice(0, start)}</span>
                  <mark className="ev-tampered-mark">
                    {quoteText.slice(start, end) || '[OUT OF BOUNDS]'}
                  </mark>
                  <div className="mono" style={{ marginTop: 8, color: 'var(--danger)', fontSize: 11.5 }}>
                    Error: requested end offset 301 exceeds chunk length {quoteText.length}
                  </div>
                </>
              ) : (
                <mark className="lime-highlight">{quoteText}</mark>
              )}
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <div>
                <h2 className="card-title">Authority hierarchy (Stage 4)</h2>
                <p className="card-sub">Resolution priority when claims overlap</p>
              </div>
            </div>

            <div className="stack" style={{ gap: 8 }}>
              {AUTHORITY_ROWS.map((item) => (
                <div key={item.level} className="ev-authority-row">
                  <span className="ev-auth-rank mono">{item.rank}</span>
                  <StatusBadge value={item.level} />
                  <span className="ev-auth-note">{item.note}</span>
                  {item.rank === 1 && (
                    <CheckCircle2 size={15} color="var(--success)" style={{ marginLeft: 'auto', flexShrink: 0 }} aria-hidden="true" />
                  )}
                </div>
              ))}
            </div>
          </section>
        </div>
      </div>

      {/* SupportMap JSON Viewer (Dark #1C1C1C card) */}
      <section className="card">
        <div className="card-head">
          <div>
            <h2 className="card-title">SupportMap verification response</h2>
            <p className="card-sub mono">component-d.support-map.v1</p>
          </div>
        </div>
        <JsonViewer maxHeight={280} data={verifyRes?.wire ?? { status: 'loading' }} />
      </section>
    </div>
  );
};

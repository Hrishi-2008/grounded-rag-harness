import React, { useState } from 'react';
import { ArrowRight, ArrowUpRight, Play } from 'lucide-react';
import { COMPONENT_META } from '../data/mockCorpus';
import { ErrorBoundary } from '../components/ErrorBoundary';
import { PipelineScene3D } from '../components/PipelineScene3D';
import { StatusBadge } from '../components/StatusBadge';
import type { ComponentId, IdentityContext, KBDocument, NavRoute } from '../types/rag';

interface OverviewViewProps {
  docs: KBDocument[];
  identity: IdentityContext;
  reducedMotion: boolean;
  onNavigate: (r: NavRoute) => void;
  totalRuns: number;
  connected: boolean;
  schemaCount: number;
}

const ARCH_COLORS: Record<ComponentId, string> = {
  A: '#191916',
  B: '#3949ab',
  C: '#0f5f7a',
  D: '#ef4826',
  E: '#146c43',
  BASE: '#9c5700',
};

export const OverviewView: React.FC<OverviewViewProps> = ({
  docs,
  identity,
  reducedMotion,
  onNavigate,
  totalRuns,
  connected,
  schemaCount,
}) => {
  const [sceneMode, setSceneMode] = useState<'architecture' | 'vectors'>('architecture');
  const [selected, setSelected] = useState<ComponentId>('D');
  const [pulse, setPulse] = useState<{ active: boolean; variant: 'happy' | 'conflict' | 'denied'; key: number }>({
    active: false,
    variant: 'happy',
    key: 0,
  });

  const activeDocs = docs.filter((d) => d.state === 'ACTIVE');
  const quarantinedDocs = docs.filter((d) => d.state === 'QUARANTINED');
  const totalChunks = docs.reduce((s, d) => s + d.chunks.length, 0);
  const meta = COMPONENT_META[selected];

  const triggerPulse = (variant: 'happy' | 'conflict' | 'denied') => {
    setSceneMode('architecture');
    setPulse({ active: true, variant, key: Date.now() });
    setTimeout(() => setPulse((p) => ({ ...p, active: false })), 4200);
  };

  return (
    <div className="page-stack">
      {/* Cortesia-style Top Signal Strip */}
      <div className="signal-line">
        <span>
          <span className="signal-dot" style={{ background: connected ? 'var(--emerald)' : 'var(--red)' }} />
          main 06c0f1d · {connected ? 'full-stack live · fastapi + components a–e' : 'backend connecting…'}
        </span>
        <span>Deterministic first · Fail-closed verification</span>
      </div>

      {/* Asymmetric Split Editorial Hero (44% Copy / 56% Interactive 3D Plate) */}
      <section className="hero-grid">
        <div className="hero-copy">
          <div className="hero-eyebrow">
            <span>Grounded RAG Harness</span>
            <span style={{ color: 'var(--line)' }}>/</span>
            <span>Components A — E</span>
          </div>

          <h1 className="hero-h1">
            Evidence before{' '}
            <span className="hero-highlight">answer.</span>
          </h1>

          <p className="hero-lede">
            An interactive research and verification workbench for the five-component RAG
            pipeline — separating document intake, ACL-enforced indexing, hybrid RRF retrieval,
            eight-stage assessment, and fail-closed publication.
          </p>

          <div className="hero-actions">
            <button className="ed-pill-cta" onClick={() => onNavigate('query')}>
              Run Query Harness
              <ArrowUpRight size={14} />
            </button>
            <button className="ed-link-arrow" onClick={() => onNavigate('ingestion')}>
              Open Ingestion Studio
              <ArrowRight size={15} />
            </button>
          </div>

          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 10,
              flexWrap: 'wrap',
              paddingTop: 10,
              borderTop: '1px solid var(--line-soft)',
            }}
          >
            <span className="mono" style={{ fontSize: 10.5, color: 'var(--ink-muted)', textTransform: 'uppercase' }}>
              Pulse flow:
            </span>
            <button className="btn btn-sm" onClick={() => triggerPulse('happy')}>
              <Play size={11} />
              Verified
            </button>
            <button className="btn btn-sm" onClick={() => triggerPulse('conflict')}>
              Conflict
            </button>
            <button className="btn btn-sm btn-danger" onClick={() => triggerPulse('denied')}>
              ACL Denied
            </button>
          </div>
        </div>

        {/* Right: Warm Archival 3D Plate */}
        <div className="canvas-shell">
          <div className="canvas-hud-top">
            <div className="tabs" style={{ background: 'rgba(255,255,255,0.9)', borderColor: 'var(--line)' }}>
              <button
                className={`tab-btn ${sceneMode === 'architecture' ? 'active' : ''}`}
                onClick={() => setSceneMode('architecture')}
              >
                Architecture Flow
              </button>
              <button
                className={`tab-btn ${sceneMode === 'vectors' ? 'active' : ''}`}
                onClick={() => setSceneMode('vectors')}
              >
                Vector Space
              </button>
            </div>
            {pulse.active && (
              <StatusBadge
                value={
                  pulse.variant === 'happy'
                    ? 'VERIFIED FLOW'
                    : pulse.variant === 'conflict'
                    ? 'CONFLICT DETECTED'
                    : 'ACL BLOCKED'
                }
                tone={pulse.variant === 'happy' ? 'emerald' : pulse.variant === 'conflict' ? 'amber' : 'rose'}
                dot
              />
            )}
          </div>

          <ErrorBoundary fallbackTitle="WebGL 3D scene fallback">
            <PipelineScene3D
              mode={sceneMode}
              selectedComponent={selected}
              onSelectComponent={setSelected}
              simulationPulse={pulse}
              docs={docs}
              identity={identity}
              reducedMotion={reducedMotion}
              height={460}
            />
          </ErrorBoundary>

          <div className="canvas-hud-bottom">
            <div className="hud-pill">Click any node · Drag to orbit · Scroll to zoom</div>
            <div className="hud-pill">
              Scope: {identity.tenant_id} ({identity.principals.length} roles)
            </div>
          </div>
        </div>
      </section>

      {/* Hairline Editorial KPI Strip */}
      <div className="grid-4">
        <div className="kpi-card">
          <div className="kpi-label">Active Corpus</div>
          <div className="kpi-value">{activeDocs.length}</div>
          <div className="kpi-meta">
            <span>{totalChunks} indexed chunks</span>
            <span>·</span>
            <span style={{ color: quarantinedDocs.length > 0 ? 'var(--red-deep)' : 'var(--emerald)' }}>
              {quarantinedDocs.length} quarantined
            </span>
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">ACL Isolation</div>
          <div className="kpi-value" style={{ color: 'var(--emerald)' }}>100%</div>
          <div className="kpi-meta">
            <span className="mono">acl_dropped = 0</span> · SQL pre-filter
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Simulated Latency</div>
          <div className="kpi-value">194 ms</div>
          <div className="kpi-meta">
            <span>P50 offline</span> · <span>{totalRuns} query run(s)</span>
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Exported Schemas</div>
          <div className="kpi-value">{schemaCount}</div>
          <div className="kpi-meta">Real disk JSON + ErrorCode enum</div>
        </div>
      </div>

      {/* Selected Component Contract Specimen + Numbered Method Cards */}
      <div className="grid-overview-lower">
        <div className="card">
          <div className="card-header">
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <span
                style={{
                  width: 10,
                  height: 10,
                  borderRadius: '50%',
                  background: ARCH_COLORS[selected],
                }}
              />
              <div>
                <h2 className="card-title">{meta.name}</h2>
                <p className="card-subtitle mono">{meta.path}</p>
              </div>
            </div>
            <div className="chip-group">
              {(['A', 'B', 'C', 'D', 'E', 'BASE'] as ComponentId[]).map((cid) => (
                <button
                  key={cid}
                  className={`chip ${selected === cid ? 'selected' : ''}`}
                  onClick={() => setSelected(cid)}
                >
                  {cid}
                </button>
              ))}
            </div>
          </div>

          <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <p style={{ margin: 0, fontSize: 13.8, color: 'var(--ink-secondary)', lineHeight: 1.6 }}>
              {meta.role}
            </p>

            <div>
              <div className="kv-k" style={{ marginBottom: 6 }}>Schemas Owned</div>
              <div className="chip-group">
                {meta.schemas.map((s) => (
                  <span key={s} className="badge badge-indigo">
                    {s}
                  </span>
                ))}
              </div>
            </div>

            <div className="grid-2" style={{ gap: 12 }}>
              <div className="kv-box">
                <div className="kv-k" style={{ marginBottom: 6 }}>Hard Invariants</div>
                <ul style={{ margin: 0, paddingLeft: 16, fontSize: 12, color: 'var(--ink-secondary)', display: 'flex', flexDirection: 'column', gap: 4 }}>
                  {meta.invariants.map((inv) => (
                    <li key={inv}>{inv}</li>
                  ))}
                </ul>
              </div>
              <div className="kv-box">
                <div className="kv-k" style={{ marginBottom: 6 }}>Must Not Own</div>
                <div className="chip-group">
                  {meta.mustNotOwn.map((item) => (
                    <span key={item} className="badge badge-slate">
                      {item}
                    </span>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">Pipeline Architecture</h2>
              <p className="card-subtitle">Two entry points, one release authority</p>
            </div>
          </div>
          <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div className="kv-box">
              <div className="kv-k" style={{ color: 'var(--ink)' }}>Offline Document Intake</div>
              <div className="mono" style={{ fontSize: 11.4, color: 'var(--ink-secondary)', marginTop: 6, lineHeight: 1.65 }}>
                Raw Doc → A (01–08)
                <br />
                &nbsp;&nbsp;--(component-a.delivery/1)--&gt; B (M1–M5)
                <br />
                &nbsp;&nbsp;&lt;--(component-a.receipt/1)-- Postgres
              </div>
            </div>
            <div className="kv-box" style={{ borderColor: 'var(--rose-line)', background: '#fffaf8' }}>
              <div className="kv-k" style={{ color: 'var(--red-deep)' }}>Online Query Runtime</div>
              <div className="mono" style={{ fontSize: 11.4, color: 'var(--ink-secondary)', marginTop: 6, lineHeight: 1.65 }}>
                Caller + Verified Identity
                <br />
                &nbsp;&nbsp;→ E (Controller / Budgets)
                <br />
                &nbsp;&nbsp;→ C (RRF) ⇄ B (SQL ACL Facade)
                <br />
                &nbsp;&nbsp;→ D (8-Stage + SupportMap)
                <br />
                &nbsp;&nbsp;→ E (Verify → Commit / Abstain)
              </div>
            </div>
            <div className="kv-box">
              <div className="kv-k">Attempt & Offset Rules</div>
              <div style={{ fontSize: 11.8, color: 'var(--ink-secondary)', marginTop: 4, lineHeight: 1.5 }}>
                <strong>E:</strong> 1-based attempts · <strong>D:</strong> 0-based snapshots.
                <br />
                <strong>B:</strong> page-relative offsets · <strong>D/E:</strong> chunk-relative code points.
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* 3 Numbered Editorial Feature Cards (Cortesia-style) */}
      <div className="grid-3">
        <button className="ed-method-card" onClick={() => onNavigate('query')}>
          <span className="ed-card-num">01 / ONLINE RUNTIME</span>
          <div style={{ fontFamily: 'var(--display)', fontWeight: 700, fontSize: 19, letterSpacing: '-0.025em', color: 'var(--ink)' }}>
            Query Harness Console
          </div>
          <div style={{ fontSize: 13, color: 'var(--ink-secondary)', lineHeight: 1.55 }}>
            Configure C, D, and E options — RRF weights, reranker, NLI verifier, budgets — and inspect chunk-relative SupportMap citations.
          </div>
          <span className="ed-link-arrow" style={{ marginTop: 'auto', paddingTop: 6 }}>
            Launch console <ArrowRight size={14} />
          </span>
        </button>

        <button className="ed-method-card" onClick={() => onNavigate('ingestion')}>
          <span className="ed-card-num">02 / OFFLINE INTAKE</span>
          <div style={{ fontFamily: 'var(--display)', fontWeight: 700, fontSize: 19, letterSpacing: '-0.025em', color: 'var(--ink)' }}>
            Ingestion & Redaction Studio
          </div>
          <div style={{ fontSize: 13, color: 'var(--ink-secondary)', lineHeight: 1.55 }}>
            Run PDF, DOCX, TXT, CSV, and HTML through YARA-X scanning, redact-v2 masking, and B's live ACL intersection quarantine checks.
          </div>
          <span className="ed-link-arrow" style={{ marginTop: 'auto', paddingTop: 6 }}>
            Ingest a document <ArrowRight size={14} />
          </span>
        </button>

        <button className="ed-method-card" onClick={() => onNavigate('evidence')}>
          <span className="ed-card-num">03 / VERIFICATION</span>
          <div style={{ fontFamily: 'var(--display)', fontWeight: 700, fontSize: 19, letterSpacing: '-0.025em', color: 'var(--ink)' }}>
            Fail-Closed Gate Simulator
          </div>
          <div style={{ fontSize: 13, color: 'var(--ink-secondary)', lineHeight: 1.55 }}>
            Test digest tampering, offset drift, stale representations, attempt mismatches, and revoked ACL grants against E's commit gate.
          </div>
          <span className="ed-link-arrow" style={{ marginTop: 'auto', paddingTop: 6 }}>
            Inspect gates <ArrowRight size={14} />
          </span>
        </button>
      </div>
    </div>
  );
};

import React, { Suspense, lazy, useMemo, useState } from 'react';
import {
  ArrowRight,
  ArrowUpRight,
  CheckCircle2,
  Cpu,
  Database,
  FileCode2,
  FileSearch,
  FolderUp,
  Layers,
  Lock,
  Play,
  ScanText,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Terminal,
  Zap,
} from 'lucide-react';
import type { LiveContractsResponse, LiveTelemetryPoint } from '../api/client';
import { COMPONENT_META } from '../data/mockCorpus';
import { COMPONENT_OWNERS } from '../config/owners';
import { IDENTITY_PRESETS, applyIdentityPreset, matchesPreset } from '../config/presets';
import { ErrorBoundary } from '../components/ErrorBoundary';
import { Illustration, OwnerPortrait } from '../components/Illustration';
import { LatencyBarChart } from '../components/LatencyBarChart';
import { ScopeCard } from '../components/ScopeCard';
import { StatusBadge } from '../components/StatusBadge';
import { Swash } from '../components/Swash';
import type { SessionRunEntry } from '../App';
import type { ComponentId, IdentityContext, KBDocument, NavRoute, SearchAuditEntry } from '../types/rag';

const LazyPipelineScene3D = lazy(() =>
  import('../components/PipelineScene3D').then((m) => ({ default: m.PipelineScene3D }))
);

interface OverviewViewProps {
  docs: KBDocument[];
  identity: IdentityContext;
  onIdentityChange: (next: IdentityContext) => void;
  reducedMotion: boolean;
  onNavigate: (r: NavRoute) => void;
  totalRuns: number;
  connected: boolean;
  contractsInfo: LiveContractsResponse | null;
  auditLog: SearchAuditEntry[];
  telemetry: LiveTelemetryPoint[];
  sessionRuns: SessionRunEntry[];
}

const ARCH_DOT_COLORS: Record<ComponentId, string> = {
  A: '#1C1C1C',
  B: '#6B7280',
  C: '#B5F23D',
  D: '#111111',
  E: '#A6E36B',
  BASE: '#9CA3AF',
};

const BUILT_WITH = [
  { name: 'FastAPI', icon: Zap },
  { name: 'React', icon: Layers },
  { name: 'TypeScript', icon: FileCode2 },
  { name: 'Three.js', icon: Sparkles },
  { name: 'Postgres (ParadeDB)', icon: Database },
  { name: 'SQLite', icon: Terminal },
  { name: 'YARA-X', icon: ShieldAlert },
  { name: 'Tesseract', icon: ScanText },
  { name: 'bge-small', icon: Cpu },
];

const FLOW_STEPS = [
  { num: '01', id: 'A', label: 'Intake', caption: 'Scan, OCR & redact', icon: FolderUp },
  { num: '02', id: 'B', label: 'Index', caption: 'ACL & origins stored', icon: Database },
  { num: '03', id: 'C', label: 'Retrieve', caption: 'Hybrid RRF fusion', icon: Search },
  { num: '04', id: 'D', label: 'Assess', caption: '8-stage SupportMap', icon: FileSearch },
  { num: '05', id: 'E', label: 'Release', caption: 'Fail-closed commit', icon: ShieldCheck },
];

function computeMedian(values: number[]): number | null {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1
    ? Math.round(sorted[mid])
    : Math.round((sorted[mid - 1] + sorted[mid]) / 2);
}

export const OverviewView: React.FC<OverviewViewProps> = ({
  docs,
  identity,
  onIdentityChange,
  reducedMotion,
  onNavigate,
  totalRuns,
  connected,
  contractsInfo,
  auditLog,
  telemetry,
  sessionRuns,
}) => {
  const [sceneMode, setSceneMode] = useState<'architecture' | 'vectors'>('architecture');
  const [selected, setSelected] = useState<ComponentId>('D');
  const [pulse, setPulse] = useState<{ active: boolean; variant: 'happy' | 'conflict' | 'denied'; key: number }>({
    active: false,
    variant: 'happy',
    key: 0,
  });

  const activeDocs = useMemo(() => docs.filter((d) => d.state === 'ACTIVE'), [docs]);
  const quarantinedDocs = useMemo(() => docs.filter((d) => d.state === 'QUARANTINED'), [docs]);
  const activeChunks = useMemo(
    () => activeDocs.reduce((s, d) => s + d.chunks.length, 0),
    [activeDocs]
  );
  const quarantinedChunks = useMemo(
    () => quarantinedDocs.reduce((s, d) => s + d.chunks.length, 0),
    [quarantinedDocs]
  );
  const totalChunks = activeChunks + quarantinedChunks;
  const docHealthPct = docs.length > 0 ? Math.round((activeDocs.length / docs.length) * 100) : 0;

  const totalAudited = auditLog.length;
  const totalAclDropped = useMemo(
    () => auditLog.reduce((s, e) => s + (e.acl_dropped ?? 0), 0),
    [auditLog]
  );

  const medianLatency = useMemo(() => {
    if (telemetry.length === 0) return null;
    const totals = telemetry.map((pt) => pt.b_ms + pt.c_ms + pt.d_ms + pt.e_ms);
    return computeMedian(totals);
  }, [telemetry]);

  const bSchemaCount = contractsInfo ? contractsInfo.b_schema_files.length : 19;
  const dSchemaCount = contractsInfo ? contractsInfo.d_schema_files.length : 3;
  const schemaCount = contractsInfo?.total_schema_files ?? bSchemaCount + dSchemaCount;

  const meta = COMPONENT_META[selected];

  const triggerPulse = (variant: 'happy' | 'conflict' | 'denied') => {
    setSceneMode('architecture');
    setPulse({ active: true, variant, key: Date.now() });
    setTimeout(() => setPulse((p) => ({ ...p, active: false })), 4200);
  };

  return (
    <div className="ov-stack">
      {/* Hero Greeting Card + 3D Scene Card */}
      <section className="ov-hero-card card">
        <div className="ov-hero-copy">
          <div className="row-wrap">
            <span className={`badge ${connected ? 'badge-emerald' : 'badge-rose'}`}>
              <span className="badge-dot" aria-hidden="true" />
              {connected ? 'Live backend · FastAPI + A–E' : 'Backend offline'}
            </span>
            <span className="badge badge-slate">
              Deterministic first
            </span>
          </div>

          <h2 className="ov-hero-title">
            Evidence before <span className="ov-hero-mark">answer.</span>
          </h2>
          <Swash width={118} />

          <p className="ov-hero-desc">
            Inspect the five-component Grounded RAG pipeline end to end — separating intake and
            redaction, SQL-enforced ACL indexing, hybrid RRF retrieval, eight-stage assessment, and
            fail-closed verification.
          </p>

          <div className="row-wrap">
            <button type="button" className="btn-lime btn-lg" onClick={() => onNavigate('query')}>
              Run Query Harness
              <ArrowUpRight size={15} strokeWidth={2} aria-hidden="true" />
            </button>
            <button type="button" className="btn-outline btn-lg" onClick={() => onNavigate('ingestion')}>
              Open Ingestion Studio
              <ArrowRight size={15} strokeWidth={1.75} aria-hidden="true" />
            </button>
          </div>

          <div className="ov-pulse-bar">
            <span className="mono ov-pulse-label">Pulse flow:</span>
            <button type="button" className="chip" onClick={() => triggerPulse('happy')}>
              <Play size={11} strokeWidth={2} aria-hidden="true" />
              Verified
            </button>
            <button type="button" className="chip" onClick={() => triggerPulse('conflict')}>
              Conflict
            </button>
            <button type="button" className="chip" onClick={() => triggerPulse('denied')}>
              ACL Denied
            </button>
          </div>
        </div>

        <div className="ov-hero-art">
          <Illustration
            name="overview-hero"
            alt="Developer sitting comfortably on a lime beanbag with a laptop beside a plant shelf and lamp"
            maxWidth={340}
          />
        </div>
      </section>

      {/* REF-B KPI Row: 3 colour-blocked cards (black, light grey, soft lime) + 4th plain latency card */}
      <section className="grid-4" aria-label="Key pipeline metrics">
        <article className="kpi-block kpi-dark">
          <div className="kpi-block-top">
            <div className="kpi-icon-badge kpi-icon-lime" aria-hidden="true">
              <Database size={18} strokeWidth={1.75} />
            </div>
            <span className="kpi-block-label">Active corpus</span>
          </div>
          <div className="kpi-block-bottom">
            <div className="kpi-block-num-wrap">
              <span className="kpi-block-num">{activeDocs.length}</span>
              <span className="kpi-block-delta">/{docs.length} docs</span>
            </div>
            <button
              type="button"
              className="kpi-arrow-btn"
              onClick={() => onNavigate('kb')}
              aria-label="Open Corpus view"
            >
              <ArrowUpRight size={15} strokeWidth={1.75} />
            </button>
          </div>
          <div className="kpi-block-foot">
            {activeChunks} indexed chunks · {quarantinedDocs.length} quarantined
          </div>
        </article>

        <article className="kpi-block kpi-light">
          <div className="kpi-block-top">
            <div className="kpi-icon-badge kpi-icon-white" aria-hidden="true">
              <Lock size={18} strokeWidth={1.75} />
            </div>
            <span className="kpi-block-label">ACL isolation</span>
          </div>
          <div className="kpi-block-bottom">
            <div className="kpi-block-num-wrap">
              <span className="kpi-block-num">{totalAudited > 0 ? totalAclDropped : '—'}</span>
              {totalAudited > 0 && <span className="kpi-block-delta">dropped</span>}
            </div>
            <button
              type="button"
              className="kpi-arrow-btn"
              onClick={() => onNavigate('evidence')}
              aria-label="Open Evidence gates view"
            >
              <ArrowUpRight size={15} strokeWidth={1.75} />
            </button>
          </div>
          <div className="kpi-block-foot mono">
            {totalAudited > 0 ? `${totalAclDropped} dropped / ${totalAudited} audited` : 'No audit entries yet'}
          </div>
        </article>

        <article className="kpi-block kpi-lime">
          <div className="kpi-block-top">
            <div className="kpi-icon-badge kpi-icon-dark" aria-hidden="true">
              <FileCode2 size={18} strokeWidth={1.75} />
            </div>
            <span className="kpi-block-label">Exported schemas</span>
          </div>
          <div className="kpi-block-bottom">
            <div className="kpi-block-num-wrap">
              <span className="kpi-block-num">{schemaCount}</span>
              <span className="kpi-block-delta">files</span>
            </div>
            <button
              type="button"
              className="kpi-arrow-btn"
              onClick={() => onNavigate('ops')}
              aria-label="Open Contracts view"
            >
              <ArrowUpRight size={15} strokeWidth={1.75} />
            </button>
          </div>
          <div className="kpi-block-foot">
            {bSchemaCount} contracts + {dSchemaCount} component D on disk
          </div>
        </article>

        <article className="kpi-block kpi-white">
          <div className="kpi-block-top">
            <div className="kpi-icon-badge kpi-icon-muted" aria-hidden="true">
              <Zap size={18} strokeWidth={1.75} />
            </div>
            <span className="kpi-block-label">Median latency</span>
          </div>
          <div className="kpi-block-bottom">
            <div className="kpi-block-num-wrap">
              <span className="kpi-block-num">{medianLatency !== null ? medianLatency : '—'}</span>
              {medianLatency !== null && <span className="kpi-block-delta">ms</span>}
            </div>
            <button
              type="button"
              className="kpi-arrow-btn"
              onClick={() => onNavigate('ops')}
              aria-label="Open Telemetry tab"
            >
              <ArrowUpRight size={15} strokeWidth={1.75} />
            </button>
          </div>
          <div className="kpi-block-foot">
            {telemetry.length > 0 ? `Live P50 across ${totalRuns} run(s)` : 'Run a query to measure'}
          </div>
        </article>
      </section>

      {/* 3D Interactive Scene Card + Right Rail (Scope Card, Quick Switcher, Quick Actions) */}
      <section className="ov-scene-bento">
        <div className="card ov-scene-card">
          <div className="ov-scene-hud-top">
            <div className="tabs" role="tablist" aria-label="3D visualization mode">
              <button
                type="button"
                role="tab"
                aria-selected={sceneMode === 'architecture'}
                className={`tab-btn ${sceneMode === 'architecture' ? 'active' : ''}`}
                onClick={() => setSceneMode('architecture')}
              >
                Architecture Flow
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={sceneMode === 'vectors'}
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
              />
            )}
          </div>

          <ErrorBoundary fallbackTitle="WebGL 3D scene fallback">
            <Suspense
              fallback={
                <div className="ov-scene-fallback">
                  <div className="pulse-lime-dot" aria-hidden="true" />
                  <span className="mono" style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                    Loading 3D topology scene…
                  </span>
                </div>
              }
            >
              <div style={{ width: '100%', flex: 1, display: 'flex', minHeight: 390 }}>
                <LazyPipelineScene3D
                  mode={sceneMode}
                  selectedComponent={selected}
                  onSelectComponent={setSelected}
                  simulationPulse={pulse}
                  docs={docs}
                  identity={identity}
                  reducedMotion={reducedMotion}
                  height={390}
                />
              </div>
            </Suspense>
          </ErrorBoundary>

          <div className="ov-scene-hud-bottom">
            <span className="ov-hud-pill mono">Click node · Drag to orbit · Scroll to zoom</span>
            <span className="ov-hud-pill mono">
              {identity.tenant_id} · {identity.principals.length} roles
            </span>
          </div>
        </div>

        <div className="ov-side-stack">
          <ScopeCard identity={identity} />

          {/* Quick Principal Switcher (6 full preset identities — Decision H) */}
          <div className="card ov-compact-card">
            <div className="ov-compact-head">
              <div>
                <h3 className="card-title">Quick identity switch</h3>
                <p className="card-sub">Switch full tenant, user & role presets</p>
              </div>
            </div>
            <div className="quick-preset-row" role="group" aria-label="Preset identity switcher">
              {IDENTITY_PRESETS.map((preset) => {
                const isActive = matchesPreset(identity, preset);
                return (
                  <button
                    key={preset.id}
                    type="button"
                    className={`preset-avatar-btn ${isActive ? 'is-active' : ''}`}
                    onClick={() => onIdentityChange(applyIdentityPreset(identity, preset))}
                    aria-pressed={isActive}
                    title={`${preset.label}: ${preset.description}`}
                  >
                    <span className={`preset-avatar tone-${preset.tone}`}>{preset.initials}</span>
                    <span className="preset-label">{preset.shortLabel}</span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Quick Actions (REF-A 3 small square tiles) */}
          <div className="card ov-compact-card">
            <div className="ov-compact-head">
              <h3 className="card-title">Quick actions</h3>
            </div>
            <div className="quick-actions-grid">
              <button type="button" className="qa-tile" onClick={() => onNavigate('query')}>
                <Search size={18} strokeWidth={1.75} aria-hidden="true" />
                <span>Run Query</span>
              </button>
              <button type="button" className="qa-tile" onClick={() => onNavigate('ingestion')}>
                <FolderUp size={18} strokeWidth={1.75} aria-hidden="true" />
                <span>Ingest Doc</span>
              </button>
              <button type="button" className="qa-tile" onClick={() => onNavigate('evidence')}>
                <ShieldCheck size={18} strokeWidth={1.75} aria-hidden="true" />
                <span>Inspect Gates</span>
              </button>
            </div>
          </div>
        </div>
      </section>

      {/* Corpus Usage (REF-B Plan & Usage) + Latency by Stage (REF-A Bar Chart) */}
      <section className="bento-asymmetric">
        <div className="card">
          <div className="card-head">
            <div>
              <h3 className="card-title">Latency by stage</h3>
              <p className="card-sub">Per-run online execution time across Components B–E</p>
            </div>
            <button type="button" className="btn btn-sm" onClick={() => onNavigate('ops')}>
              Telemetry <ArrowRight size={13} strokeWidth={1.75} />
            </button>
          </div>
          <LatencyBarChart telemetry={telemetry} reducedMotion={reducedMotion} height={210} />
        </div>

        <div className="card ov-usage-card">
          <div className="card-head">
            <div>
              <h3 className="card-title">Corpus usage</h3>
              <p className="card-sub">Active vs. quarantined documents and chunks</p>
            </div>
            <button type="button" className="btn btn-sm" onClick={() => onNavigate('kb')}>
              Open corpus <ArrowRight size={13} strokeWidth={1.75} />
            </button>
          </div>

          <div className="ov-usage-body">
            <div className="ov-usage-bar-wrap">
              <div className="row" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
                <span style={{ fontSize: 13, fontWeight: 500 }}>Active index share</span>
                <span className="mono" style={{ fontSize: 12, fontWeight: 600 }}>{docHealthPct}%</span>
              </div>
              <div
                className="hatch-progress"
                role="progressbar"
                aria-valuenow={docHealthPct}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-label="Active corpus document ratio"
              >
                <div className="hatch-progress-fill" style={{ width: `${docHealthPct}%` }} />
              </div>
            </div>

            <div className="grid-2" style={{ gap: 12 }}>
              <div className="tile ov-usage-tile">
                <div className="mono ov-tile-k">Documents</div>
                <div className="ov-tile-val">
                  {activeDocs.length}
                  <span className="ov-tile-denom">/{docs.length}</span>
                </div>
                <div className="ov-tile-sub">{quarantinedDocs.length} quarantined</div>
              </div>
              <div className="tile ov-usage-tile">
                <div className="mono ov-tile-k">Chunks</div>
                <div className="ov-tile-val">
                  {activeChunks}
                  <span className="ov-tile-denom">/{totalChunks || activeChunks}</span>
                </div>
                <div className="ov-tile-sub">{quarantinedChunks} quarantined</div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Latest Runs Table (REF-B Last files style — This session only per Decision D) */}
      <section className="card">
        <div className="card-head">
          <div>
            <div className="row-wrap">
              <h3 className="card-title">Latest runs</h3>
              <span className="badge badge-slate">This session</span>
            </div>
            <p className="card-sub">
              Held in browser memory only — cleared on refresh or reset. No query text is persisted.
            </p>
          </div>
          <button type="button" className="btn btn-sm" onClick={() => onNavigate('query')}>
            Open query console <ArrowRight size={13} strokeWidth={1.75} />
          </button>
        </div>

        {sessionRuns.length === 0 ? (
          <div className="empty-state">
            <Illustration name="audit-empty" decorative maxWidth={210} />
            <div className="empty-state-title">No runs in this session yet</div>
            <div className="empty-state-desc">
              Execute a query in the Query Harness Console to see its timestamp, principal, outcome,
              and total latency appear here.
            </div>
          </div>
        ) : (
          <div className="table-scroll">
            <table className="table">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Query</th>
                  <th>Principal</th>
                  <th>Status</th>
                  <th style={{ textAlign: 'right' }}>Latency</th>
                </tr>
              </thead>
              <tbody>
                {sessionRuns.map((run) => (
                  <tr key={run.id}>
                    <td className="mono" style={{ fontSize: 12, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>
                      {run.ts}
                    </td>
                    <td style={{ maxWidth: 320, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {run.query}
                    </td>
                    <td>
                      <div className="row" style={{ gap: 8 }}>
                        <span className="ov-row-avatar" aria-hidden="true">
                          {run.user_id.slice(0, 2).toUpperCase()}
                        </span>
                        <div>
                          <div style={{ fontSize: 13, fontWeight: 500 }}>{run.user_id}</div>
                          <div className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
                            {run.tenant_id}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td>
                      <StatusBadge value={run.outcome} />
                    </td>
                    <td className="mono" style={{ textAlign: 'right', fontSize: 12 }}>
                      {run.total_ms} ms
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Component Inspector (A–E & BASE pill tabs) */}
      <section className="card">
        <div className="card-head" style={{ flexWrap: 'wrap' }}>
          <div className="row" style={{ gap: 10 }}>
            <span
              style={{
                width: 11,
                height: 11,
                borderRadius: '50%',
                background: ARCH_DOT_COLORS[selected],
                border: '1px solid rgba(17,17,17,0.2)',
                flexShrink: 0,
              }}
              aria-hidden="true"
            />
            <div>
              <h3 className="card-title">{meta.name}</h3>
              <p className="card-sub mono">{meta.path}</p>
            </div>
          </div>
          <div className="tabs" role="tablist" aria-label="Component contract inspector">
            {(['A', 'B', 'C', 'D', 'E', 'BASE'] as ComponentId[]).map((cid) => (
              <button
                key={cid}
                type="button"
                role="tab"
                aria-selected={selected === cid}
                className={`tab-btn ${selected === cid ? 'active' : ''}`}
                onClick={() => setSelected(cid)}
              >
                {cid}
              </button>
            ))}
          </div>
        </div>

        <p style={{ fontSize: 14, color: 'var(--text-secondary)', lineHeight: 1.6, marginBottom: 16 }}>
          {meta.role}
        </p>

        <div className="row-wrap" style={{ marginBottom: 16 }}>
          <span className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)', textTransform: 'uppercase' }}>
            Schemas owned:
          </span>
          {meta.schemas.map((s) => (
            <span key={s} className="badge badge-indigo">
              {s}
            </span>
          ))}
        </div>

        <div className="grid-2" style={{ gap: 14 }}>
          <div className="tile">
            <div className="row" style={{ marginBottom: 8 }}>
              <CheckCircle2 size={15} strokeWidth={1.75} color="var(--success)" aria-hidden="true" />
              <span className="mono" style={{ fontSize: 11, fontWeight: 600, textTransform: 'uppercase' }}>
                Hard invariants
              </span>
            </div>
            <ul className="ov-clean-list">
              {meta.invariants.map((inv) => (
                <li key={inv}>{inv}</li>
              ))}
            </ul>
          </div>
          <div className="tile">
            <div className="row" style={{ marginBottom: 8 }}>
              <Lock size={15} strokeWidth={1.75} color="var(--ink)" aria-hidden="true" />
              <span className="mono" style={{ fontSize: 11, fontWeight: 600, textTransform: 'uppercase' }}>
                Must not own
              </span>
            </div>
            <div className="row-wrap">
              {meta.mustNotOwn.map((item) => (
                <span key={item} className="badge badge-slate">
                  {item}
                </span>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* Pipeline Architecture (REF-C dashed circular-node flows) + How a question flows */}
      <section className="card">
        <div className="card-head">
          <div>
            <h3 className="card-title">How a question flows</h3>
            <Swash width={82} />
            <p className="card-sub">Five circular stages from document intake to fail-closed release</p>
          </div>
        </div>

        <div className="flow-strip" role="list" aria-label="Five-component pipeline flow">
          {FLOW_STEPS.map((step, idx) => {
            const Icon = step.icon;
            return (
              <React.Fragment key={step.id}>
                <div className="flow-node" role="listitem">
                  <div className="flow-circle">
                    <Icon size={20} strokeWidth={1.75} aria-hidden="true" />
                  </div>
                  <div className="flow-num mono">{step.num} · {step.id}</div>
                  <div className="flow-label">{step.label}</div>
                  <div className="flow-caption">{step.caption}</div>
                </div>
                {idx < FLOW_STEPS.length - 1 && (
                  <div className="flow-connector" aria-hidden="true" />
                )}
              </React.Fragment>
            );
          })}
        </div>

        <div className="divider" />

        <div className="grid-2" style={{ gap: 14 }}>
          <div className="tile">
            <div className="mono ov-tile-k" style={{ marginBottom: 8 }}>Offline document intake</div>
            <div className="mono ov-arch-line">
              Raw Doc → A (01–08) → component-a.delivery/1 → B (M1–M5) → Postgres
            </div>
          </div>
          <div className="tile" style={{ background: 'var(--accent-lime-pale-2)', borderColor: 'rgba(17,17,17,0.08)' }}>
            <div className="mono ov-tile-k" style={{ marginBottom: 8, color: 'var(--ink)' }}>
              Online query runtime
            </div>
            <div className="mono ov-arch-line" style={{ color: 'var(--ink)' }}>
              Identity → E (Controller) → C (RRF) ⇄ B (ACL) → D (8-Stage) → E (Verify)
            </div>
          </div>
        </div>
      </section>

      {/* Built with tiles (REF-C Skills style — only visible real technologies) */}
      <section className="card">
        <div className="card-head">
          <div>
            <h3 className="card-title">Built with</h3>
            <Swash width={58} />
          </div>
        </div>
        <div className="built-grid">
          {BUILT_WITH.map(({ name, icon: Icon }) => (
            <div key={name} className="built-tile">
              <div className="built-icon" aria-hidden="true">
                <Icon size={18} strokeWidth={1.75} />
              </div>
              <span className="built-name">{name}</span>
            </div>
          ))}
        </div>
      </section>

      {/* 3 Launch Cards (REF-B style) */}
      <section className="grid-3" aria-label="Workspace modules">
        <button type="button" className="ov-launch-card" onClick={() => onNavigate('query')}>
          <span className="mono ov-launch-num">01 / ONLINE RUNTIME</span>
          <div className="ov-launch-title">Query Harness Console</div>
          <p className="ov-launch-desc">
            Configure C, D, and E options and inspect chunk-relative SupportMap citations.
          </p>
          <span className="ov-launch-link">
            Launch console <ArrowRight size={14} strokeWidth={1.75} aria-hidden="true" />
          </span>
        </button>

        <button type="button" className="ov-launch-card" onClick={() => onNavigate('ingestion')}>
          <span className="mono ov-launch-num">02 / OFFLINE INTAKE</span>
          <div className="ov-launch-title">Ingestion & Redaction Studio</div>
          <p className="ov-launch-desc">
            Run PDF, DOCX, TXT, CSV, and HTML through YARA-X, redact-v2, and live ACL checks.
          </p>
          <span className="ov-launch-link">
            Ingest a document <ArrowRight size={14} strokeWidth={1.75} aria-hidden="true" />
          </span>
        </button>

        <button type="button" className="ov-launch-card" onClick={() => onNavigate('evidence')}>
          <span className="mono ov-launch-num">03 / VERIFICATION</span>
          <div className="ov-launch-title">Fail-Closed Gate Checks</div>
          <p className="ov-launch-desc">
            Verify digest tampering, offset drift, stale representations, and revoked grants.
          </p>
          <span className="ov-launch-link">
            Inspect gates <ArrowRight size={14} strokeWidth={1.75} aria-hidden="true" />
          </span>
        </button>
      </section>

      {/* Components & Owners (shared constants in src/config/owners.ts) */}
      <section className="card">
        <div className="card-head">
          <div>
            <h3 className="card-title">Components and owners</h3>
            <Swash width={88} />
            <p className="card-sub">
              Update team names in <code className="code-inline">frontend/src/config/owners.ts</code>
            </p>
          </div>
        </div>
        <div className="owners-grid">
          {COMPONENT_OWNERS.map((entry) => (
            <article key={entry.id} className="owner-card">
              <OwnerPortrait id={entry.id} />
              <div className="mono owner-comp">{entry.name}</div>
              <div className="owner-role">{entry.role}</div>
              <div className="owner-name">{entry.owner}</div>
            </article>
          ))}
        </div>
      </section>
    </div>
  );
};

import React, { useCallback, useEffect, useState } from 'react';
import './App.css';
import { api, type HealthResponse, type LiveContractsResponse, type LiveTelemetryPoint } from './api/client';
import { INITIAL_AUDIT_LOG, INITIAL_CORPUS } from './data/mockCorpus';
import { Sidebar } from './components/Sidebar';
import { TopBar } from './components/TopBar';
import { OverviewView } from './views/OverviewView';
import { QueryConsoleView } from './views/QueryConsoleView';
import { IngestionStudioView } from './views/IngestionStudioView';
import { KnowledgeBaseView } from './views/KnowledgeBaseView';
import { EvidenceInspectorView } from './views/EvidenceInspectorView';
import { ContractsOpsView } from './views/ContractsOpsView';
import type {
  DocumentState,
  HarnessOutcome,
  IdentityContext,
  IngestionOptions,
  IngestionResult,
  KBDocument,
  NavRoute,
  QueryOptions,
  QuerySimulationResult,
  SearchAuditEntry,
} from './types/rag';

export interface SessionRunEntry {
  id: string;
  ts: string;
  query: string;
  user_id: string;
  tenant_id: string;
  outcome: HarnessOutcome;
  total_ms: number;
}

interface AppProps {
  onNavigateExternal?: (path: string) => void;
}

const INITIAL_IDENTITY: IdentityContext = {
  user_id: 'alice',
  tenant_id: 'acme',
  principals: ['group:staff', 'group:hr'],
  acl_version: 1,
  request_id: 'req-demo-01',
  trace_id: 'tr-9a4f2c',
};

const ROUTE_META: Record<NavRoute, { eyebrow: string; title: string; subtitle: string }> = {
  overview: {
    eyebrow: '00 / Overview & Topology',
    title: 'Grounded RAG Overview',
    subtitle: 'Stay on top of your checks, monitor runs, and track evidence status across Components A–E.',
  },
  query: {
    eyebrow: '01 / Online Runtime · E → C ⇄ B → D → E',
    title: 'Query Harness Console',
    subtitle: 'Executes live against the FastAPI backend: Component B facade, C retrieval/RRF, D 8-stage assessment, and E SQLite Store.',
  },
  ingestion: {
    eyebrow: '02 / Offline Pipeline · Component A → B',
    title: 'Ingestion & Protection Studio',
    subtitle: 'Runs normalizer, secret scanner, NormalizedDocument v1.0 validation, B enrich (M1), and chunk_with_origins (M2).',
  },
  kb: {
    eyebrow: '03 / Storage & Lifecycle · Component B',
    title: 'Corpus, ACL & 3D Vector Space',
    subtitle: 'Live document generations, real-time ACL mutations, and numpy SVD 3D embedding projections.',
  },
  evidence: {
    eyebrow: '04 / Release Authority · Component D & E',
    title: 'Evidence SupportMap & Fail-Closed Gates',
    subtitle: 'Calls component_e.b_registry.lookup_chunk_to_source and Source.citation() fail-closed checks.',
  },
  ops: {
    eyebrow: '05 / Observability & Contracts',
    title: 'Schemas, Errors & Telemetry',
    subtitle: 'Live schemas read from disk, ErrorCode enums, per-run latency telemetry, and facade audit log.',
  },
};

export const App: React.FC<AppProps> = ({ onNavigateExternal }) => {
  const [route, setRoute] = useState<NavRoute>('overview');
  const [identity, setIdentity] = useState<IdentityContext>(INITIAL_IDENTITY);
  const [docs, setDocs] = useState<KBDocument[]>(INITIAL_CORPUS);
  const [auditLog, setAuditLog] = useState<SearchAuditEntry[]>(INITIAL_AUDIT_LOG);
  const [telemetry, setTelemetry] = useState<LiveTelemetryPoint[]>([]);
  const [sessionRuns, setSessionRuns] = useState<SessionRunEntry[]>([]);
  const [contractsInfo, setContractsInfo] = useState<LiveContractsResponse | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<QuerySimulationResult | null>(null);
  const [runCount, setRunCount] = useState(0);
  const [reducedMotion, setReducedMotion] = useState<boolean>(() =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false
  );

  const refreshBackendState = useCallback(async () => {
    try {
      const [h, c, a, t, ct] = await Promise.all([
        api.health(),
        api.corpus(),
        api.audit(),
        api.telemetry(),
        api.contracts(),
      ]);
      setHealth(h);
      setDocs(c.docs);
      setAuditLog(a.entries);
      setTelemetry(t.points);
      setContractsInfo(ct);
      setBackendError(null);
    } catch (err) {
      setHealth(null);
      setBackendError(err instanceof Error ? err.message : 'Backend API unreachable');
    }
  }, []);

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const [h, c, a, t, ct] = await Promise.all([
          api.health(),
          api.corpus(),
          api.audit(),
          api.telemetry(),
          api.contracts(),
        ]);
        if (!active) return;
        setHealth(h);
        setDocs(c.docs);
        setAuditLog(a.entries);
        setTelemetry(t.points);
        setContractsInfo(ct);
        setBackendError(null);
      } catch (err) {
        if (!active) return;
        setHealth(null);
        setBackendError(err instanceof Error ? err.message : 'Backend API unreachable');
      }
    };
    void load();
    return () => {
      active = false;
    };
  }, []);

  const handleNavigate = (next: NavRoute) => {
    setRoute(next);
    window.scrollTo({ top: 0, behavior: reducedMotion ? 'auto' : 'smooth' });
  };

  const handleRunQuery = async (opts: QueryOptions): Promise<QuerySimulationResult> => {
    const reqId = `req-${Math.random().toString(16).slice(2, 6)}`;
    const trId = `tr-${Math.random().toString(16).slice(2, 6)}`;
    const nextIdentity = { ...identity, request_id: reqId, trace_id: trId };
    const result = await api.runQuery(nextIdentity, opts);
    setLastResult(result);
    setRunCount((c) => c + 1);
    setSessionRuns((prev) => [
      {
        id: result.run_id,
        ts: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
        query: opts.query,
        user_id: nextIdentity.user_id,
        tenant_id: nextIdentity.tenant_id,
        outcome: result.outcome,
        total_ms: result.total_ms,
      },
      ...prev.slice(0, 19),
    ]);
    setBackendError(null);
    const [a, t] = await Promise.all([api.audit(), api.telemetry()]);
    setAuditLog(a.entries);
    setTelemetry(t.points);
    return result;
  };

  const handleIngest = async (opts: IngestionOptions, uploadedFile?: File | null): Promise<IngestionResult> => {
    const res = uploadedFile ? await api.uploadFile(uploadedFile, opts) : await api.ingestJson(opts);
    const [c, h] = await Promise.all([api.corpus(), api.health()]);
    setDocs(c.docs);
    setHealth(h);
    return res;
  };

  const handleUpdateDocAcl = async (docId: string, version: string, nextAcl: string[]) => {
    await api.updateDocAcl(docId, version, nextAcl);
    const [c, h] = await Promise.all([api.corpus(), api.health()]);
    setDocs(c.docs);
    setHealth(h);
  };

  const handleChangeDocState = async (docId: string, version: string, nextState: DocumentState) => {
    await api.updateDocState(docId, version, nextState);
    const [c, h] = await Promise.all([api.corpus(), api.health()]);
    setDocs(c.docs);
    setHealth(h);
  };

  const handleResetAll = async () => {
    const res = await api.reset();
    setDocs(res.docs);
    setAuditLog(res.audit);
    setIdentity(INITIAL_IDENTITY);
    setLastResult(null);
    setRunCount(0);
    setTelemetry([]);
    setSessionRuns([]);
    const h = await api.health();
    setHealth(h);
  };

  const meta = ROUTE_META[route];
  const connected = Boolean(health && health.status === 'ok');

  return (
    <div className={`app-viewport ${reducedMotion ? 'reduced-motion' : ''}`}>
      <a href="#app-main-content" className="skip-link">
        Skip to main content
      </a>
      <div className="app-shell">
        <Sidebar
          route={route}
          onChange={handleNavigate}
          docCount={docs.length}
          connected={connected}
          onGoHome={onNavigateExternal ? () => onNavigateExternal('/') : undefined}
          onOpenHarness={() => handleNavigate('query')}
        />

        <div className="app-content">
          <TopBar
            eyebrow={meta.eyebrow}
            title={meta.title}
            subtitle={meta.subtitle}
            identity={identity}
            onIdentityChange={setIdentity}
            onResetAll={() => void handleResetAll()}
            auditLog={auditLog}
            telemetry={telemetry}
          />

          <div className="app-body">
            <main id="app-main-content" className="app-main" tabIndex={-1}>
              {backendError && (
                <div className="backend-banner" role="alert">
                  <span className="mono backend-banner-text">
                    Backend API error: {backendError} — check backend connectivity (local port 8000 or configured API URL).
                  </span>
                  <button type="button" className="btn btn-sm" onClick={() => void refreshBackendState()}>
                    Retry
                  </button>
                </div>
              )}

              <div key={route} className="route-stage">
                {route === 'overview' && (
                  <OverviewView
                    docs={docs}
                    identity={identity}
                    onIdentityChange={setIdentity}
                    reducedMotion={reducedMotion}
                    onNavigate={handleNavigate}
                    totalRuns={runCount}
                    connected={connected}
                    contractsInfo={contractsInfo}
                    auditLog={auditLog}
                    telemetry={telemetry}
                    sessionRuns={sessionRuns}
                  />
                )}
                {route === 'query' && (
                  <QueryConsoleView
                    docs={docs}
                    identity={identity}
                    onIdentityChange={setIdentity}
                    lastResult={lastResult}
                    onRunQuery={handleRunQuery}
                  />
                )}
                {route === 'ingestion' && (
                  <IngestionStudioView onIngest={handleIngest} />
                )}
                {route === 'kb' && (
                  <KnowledgeBaseView
                    docs={docs}
                    identity={identity}
                    reducedMotion={reducedMotion}
                    onUpdateDocAcl={(docId, ver, acl) => void handleUpdateDocAcl(docId, ver, acl)}
                    onChangeDocState={(docId, ver, st) => void handleChangeDocState(docId, ver, st)}
                  />
                )}
                {route === 'evidence' && (
                  <EvidenceInspectorView docs={docs} identity={identity} lastResult={lastResult} />
                )}
                {route === 'ops' && (
                  <ContractsOpsView
                    auditLog={auditLog}
                    telemetry={telemetry}
                    contractsInfo={contractsInfo}
                    reducedMotion={reducedMotion}
                    onToggleReducedMotion={() => setReducedMotion((m) => !m)}
                  />
                )}
              </div>
            </main>

            <footer className="app-footer">
              <span>
                Grounded RAG Harness · {connected ? 'Full-Stack Live (FastAPI + Components A–E)' : 'Disconnected'}
              </span>
              <span>Frontend branch · 30baa95 · React + TypeScript + Three.js</span>
            </footer>
          </div>
        </div>
      </div>
    </div>
  );
};

export default App;

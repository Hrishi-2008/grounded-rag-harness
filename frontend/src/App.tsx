import React, { useCallback, useEffect, useState } from 'react';
import { api, type HealthResponse, type LiveContractsResponse, type LiveTelemetryPoint } from './api/client';
import { INITIAL_AUDIT_LOG, INITIAL_CORPUS } from './data/mockCorpus';
import { Header } from './components/Header';
import { OverviewView } from './views/OverviewView';
import { QueryConsoleView } from './views/QueryConsoleView';
import { IngestionStudioView } from './views/IngestionStudioView';
import { KnowledgeBaseView } from './views/KnowledgeBaseView';
import { EvidenceInspectorView } from './views/EvidenceInspectorView';
import { ContractsOpsView } from './views/ContractsOpsView';
import type {
  DocumentState,
  IdentityContext,
  IngestionOptions,
  IngestionResult,
  KBDocument,
  NavRoute,
  QueryOptions,
  QuerySimulationResult,
  SearchAuditEntry,
} from './types/rag';

const INITIAL_IDENTITY: IdentityContext = {
  user_id: 'alice',
  tenant_id: 'acme',
  principals: ['group:staff', 'group:hr'],
  acl_version: 1,
  request_id: 'req-demo-01',
  trace_id: 'tr-9a4f2c',
};

const ROUTE_TITLES: Record<Exclude<NavRoute, 'overview'>, { title: string; desc: string; eyebrow: string }> = {
  query: {
    eyebrow: '01 / Online Runtime · E → C ⇄ B → D → E',
    title: 'Query Harness Console',
    desc: 'Executes live against real Component B facade, Component C retrieval/RRF, Component D 8-stage assessment, and Component E SQLite Store.',
  },
  ingestion: {
    eyebrow: '02 / Offline Pipeline · Component A → B',
    title: 'Ingestion & Protection Studio',
    desc: 'Runs real normalizer, secret scanner, NormalizedDocument v1.0 validation, B enrich (M1), and chunk_with_origins (M2).',
  },
  kb: {
    eyebrow: '03 / Storage & Lifecycle · Component B',
    title: 'Corpus, ACL & 3D Vector Space',
    desc: 'Live document generations, real-time ACL mutations, and numpy SVD 3D embedding projections.',
  },
  evidence: {
    eyebrow: '04 / Release Authority · Component D & E',
    title: 'Evidence SupportMap & Fail-Closed Gates',
    desc: 'Calls real component_e.b_registry.lookup_chunk_to_source and Source.citation() fail-closed checks.',
  },
  ops: {
    eyebrow: '05 / Observability & Contracts',
    title: 'Schemas, Errors & Telemetry',
    desc: 'Live schemas read from disk, real ErrorCode enums, per-run latency telemetry, and live facade audit log.',
  },
};

export const App: React.FC = () => {
  const [route, setRoute] = useState<NavRoute>('overview');
  const [identity, setIdentity] = useState<IdentityContext>(INITIAL_IDENTITY);
  const [docs, setDocs] = useState<KBDocument[]>(INITIAL_CORPUS);
  const [auditLog, setAuditLog] = useState<SearchAuditEntry[]>(INITIAL_AUDIT_LOG);
  const [telemetry, setTelemetry] = useState<LiveTelemetryPoint[]>([]);
  const [contractsInfo, setContractsInfo] = useState<LiveContractsResponse | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<QuerySimulationResult | null>(null);
  const [runCount, setRunCount] = useState(0);
  const [reducedMotion, setReducedMotion] = useState(false);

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
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const handleRunQuery = async (opts: QueryOptions): Promise<QuerySimulationResult> => {
    const reqId = `req-${Math.random().toString(16).slice(2, 6)}`;
    const trId = `tr-${Math.random().toString(16).slice(2, 6)}`;
    const nextIdentity = { ...identity, request_id: reqId, trace_id: trId };
    const result = await api.runQuery(nextIdentity, opts);
    setLastResult(result);
    setRunCount((c) => c + 1);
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
    const h = await api.health();
    setHealth(h);
  };

  const subMeta = route === 'overview' ? null : ROUTE_TITLES[route];
  const connected = Boolean(health && health.status === 'ok');

  return (
    <div className="editorial-shell">
      <Header
        route={route}
        onChange={handleNavigate}
        identity={identity}
        onIdentityChange={setIdentity}
        onResetAll={() => void handleResetAll()}
        docCount={docs.length}
      />

      <main className="ed-main">
        {backendError && (
          <div
            className="card"
            style={{
              marginBottom: 16,
              borderColor: 'var(--rose-line)',
              background: '#fff5f2',
              padding: '10px 14px',
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: 10,
            }}
          >
            <span className="mono" style={{ fontSize: 11.5, color: 'var(--rose)' }}>
              Backend API error: {backendError} — check backend connectivity (https://aegisrag-3bk5.onrender.com or local port 8000).
            </span>
            <button className="btn btn-sm" onClick={() => void refreshBackendState()}>
              Retry
            </button>
          </div>
        )}

        <div key={route} className="route-stage">
          {subMeta && (
            <div className="view-header" style={{ marginBottom: 20 }}>
              <div>
                <div className="ed-card-num" style={{ marginBottom: 6 }}>
                  {subMeta.eyebrow}
                </div>
                <h1 className="view-title">{subMeta.title}</h1>
                <p className="view-desc">{subMeta.desc}</p>
              </div>
              <span className={`badge ${connected ? 'badge-emerald' : 'badge-rose'}`}>
                {connected ? 'LIVE BACKEND · CONNECTED' : 'BACKEND OFFLINE'}
              </span>
            </div>
          )}

          {route === 'overview' && (
            <OverviewView
              docs={docs}
              identity={identity}
              reducedMotion={reducedMotion}
              onNavigate={handleNavigate}
              totalRuns={runCount}
              connected={connected}
              schemaCount={contractsInfo?.total_schema_files ?? 22}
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

      <footer className="ed-footer">
        <span>
          Grounded RAG Harness · {connected ? 'Full-Stack Live (FastAPI + Components A–E)' : 'Disconnected'}
        </span>
        <span>Frontend branch · 30baa95 · React + TypeScript + Three.js</span>
      </footer>
    </div>
  );
};

export default App;

import React, { useState } from 'react';
import { INITIAL_AUDIT_LOG, INITIAL_CORPUS } from './data/mockCorpus';
import { simulateQuery } from './engine/simulator';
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
    desc: 'Tune every retrieval, assessment, and policy parameter and verify exact chunk-relative citations.',
  },
  ingestion: {
    eyebrow: '02 / Offline Pipeline · Component A → B',
    title: 'Ingestion & Protection Studio',
    desc: 'Inspect 8-stage intake, redaction diffs, ACL narrowing intersections, and M1–M5 index activation.',
  },
  kb: {
    eyebrow: '03 / Storage & Lifecycle · Component B',
    title: 'Corpus, ACL & 3D Vector Space',
    desc: 'Manage document generations, narrow permissions in real time, and explore chunk geometry.',
  },
  evidence: {
    eyebrow: '04 / Release Authority · Component D & E',
    title: 'Evidence SupportMap & Fail-Closed Gates',
    desc: 'Verify digest bindings, offset coordinate frames, and tamper-rejection error codes.',
  },
  ops: {
    eyebrow: '05 / Observability & Contracts',
    title: 'Schemas, Errors & Telemetry',
    desc: 'Browse the 8 shared wire contracts, error catalog, stage latency breakdown, and security audit log.',
  },
};

export const App: React.FC = () => {
  const [route, setRoute] = useState<NavRoute>('overview');
  const [identity, setIdentity] = useState<IdentityContext>(INITIAL_IDENTITY);
  const [docs, setDocs] = useState<KBDocument[]>(INITIAL_CORPUS);
  const [auditLog, setAuditLog] = useState<SearchAuditEntry[]>(INITIAL_AUDIT_LOG);
  const [lastResult, setLastResult] = useState<QuerySimulationResult | null>(null);
  const [runCount, setRunCount] = useState(0);
  const [reducedMotion, setReducedMotion] = useState(false);

  const handleNavigate = (next: NavRoute) => {
    setRoute(next);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const handleRunQuery = (opts: QueryOptions): QuerySimulationResult => {
    const reqId = `req-${Math.random().toString(16).slice(2, 6)}`;
    const trId = `tr-${Math.random().toString(16).slice(2, 6)}`;
    const nextIdentity = { ...identity, request_id: reqId, trace_id: trId };
    const result = simulateQuery(docs, nextIdentity, opts);
    setLastResult(result);
    setRunCount((c) => c + 1);
    const now = new Date().toTimeString().slice(0, 8);
    setAuditLog((prev) => [
      {
        id: `aud-${Date.now()}`,
        ts: now,
        op: opts.strategy === 'hybrid' ? 'b.facade.hybrid_search' : 'b.facade.keyword_search',
        request_id: reqId,
        trace_id: trId,
        tenant_id: identity.tenant_id,
        returned: result.returned_count,
        acl_dropped: result.acl_dropped_count,
        took_ms: result.total_ms,
        status: result.outcome === 'ERROR' ? 'error' : result.outcome === 'DENIED' ? 'denied' : 'ok',
        error_code: result.error_code ?? undefined,
      },
      ...prev.slice(0, 29),
    ]);
    return result;
  };

  const handleDocumentActivated = (doc: KBDocument) => {
    setDocs((prev) => [doc, ...prev]);
  };

  const handleUpdateDocAcl = (docId: string, version: string, nextAcl: string[]) => {
    setDocs((prev) =>
      prev.map((d) => {
        if (d.document_id !== docId || d.document_version !== version) return d;
        const nextState: DocumentState =
          nextAcl.length === 0 ? 'QUARANTINED' : d.state === 'QUARANTINED' ? 'ACTIVE' : d.state;
        return {
          ...d,
          access_control: nextAcl,
          state: nextState,
          chunks: d.chunks.map((c) => ({ ...c, access_control: nextAcl })),
        };
      })
    );
  };

  const handleChangeDocState = (docId: string, version: string, nextState: DocumentState) => {
    setDocs((prev) =>
      prev.map((d) =>
        d.document_id === docId && d.document_version === version ? { ...d, state: nextState } : d
      )
    );
  };

  const handleResetAll = () => {
    setDocs(INITIAL_CORPUS);
    setIdentity(INITIAL_IDENTITY);
    setAuditLog(INITIAL_AUDIT_LOG);
    setLastResult(null);
    setRunCount(0);
  };

  const subMeta = route === 'overview' ? null : ROUTE_TITLES[route];

  return (
    <div className="editorial-shell">
      <Header
        route={route}
        onChange={handleNavigate}
        identity={identity}
        onIdentityChange={setIdentity}
        onResetAll={handleResetAll}
        docCount={docs.length}
      />

      <main className="ed-main">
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
              <span className="badge badge-amber">PROTOTYPE · SIMULATED</span>
            </div>
          )}

          {route === 'overview' && (
            <OverviewView
              docs={docs}
              identity={identity}
              reducedMotion={reducedMotion}
              onNavigate={handleNavigate}
              totalRuns={runCount}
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
            <IngestionStudioView onDocumentActivated={handleDocumentActivated} />
          )}
          {route === 'kb' && (
            <KnowledgeBaseView
              docs={docs}
              identity={identity}
              reducedMotion={reducedMotion}
              onUpdateDocAcl={handleUpdateDocAcl}
              onChangeDocState={handleChangeDocState}
            />
          )}
          {route === 'evidence' && (
            <EvidenceInspectorView docs={docs} lastResult={lastResult} />
          )}
          {route === 'ops' && (
            <ContractsOpsView
              auditLog={auditLog}
              reducedMotion={reducedMotion}
              onToggleReducedMotion={() => setReducedMotion((m) => !m)}
            />
          )}
        </div>
      </main>

      <footer className="ed-footer">
        <span>Grounded RAG Harness · Frontend Prototype (Simulated Backend)</span>
        <span>main 06c0f1d · React + TypeScript + Three.js</span>
      </footer>
    </div>
  );
};

export default App;

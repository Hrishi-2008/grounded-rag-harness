import React, { useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Lock,
  Play,
  ShieldAlert,
} from 'lucide-react';
import { AVAILABLE_PRINCIPALS, QUERY_SCENARIOS } from '../data/mockCorpus';
import { Illustration } from '../components/Illustration';
import { JsonViewer } from '../components/JsonViewer';
import { StatusBadge } from '../components/StatusBadge';
import type { IdentityContext, KBDocument, QueryOptions, QuerySimulationResult } from '../types/rag';

interface QueryConsoleViewProps {
  docs: KBDocument[];
  identity: IdentityContext;
  onIdentityChange: (id: IdentityContext) => void;
  lastResult: QuerySimulationResult | null;
  onRunQuery: (opts: QueryOptions) => Promise<QuerySimulationResult>;
}

const DEFAULT_OPTIONS: QueryOptions = {
  query: QUERY_SCENARIOS[0].query,
  max_chunks: 10,
  deadline_ms: 4000,
  budget_usd_micros: 10000,
  strategy: 'hybrid',
  rrf_k: 60,
  vector_weight: 0.6,
  keyword_weight: 0.4,
  max_refinement_rungs: 2,
  include_parent_context: true,
  strict_embedding_version: true,
  as_of: '2026-12-30',
  require_registered_sources: true,
  temporal_mode: 'effective_on',
  reranker: 'lexical_baseline',
  nli_verifier: 'deterministic_demo',
  context_token_budget: 2048,
  allow_external_providers: false,
  provider_route: 'fixture_offline',
  enable_fallback: true,
  entailment_mode: 'exact_quotation_only',
  max_attempts: 3,
};

const NotAppliedTag: React.FC = () => (
  <span className="not-applied-tag">Not applied by backend</span>
);

export const QueryConsoleView: React.FC<QueryConsoleViewProps> = ({
  identity,
  onIdentityChange,
  lastResult,
  onRunQuery,
}) => {
  const [opts, setOpts] = useState<QueryOptions>(DEFAULT_OPTIONS);
  const [result, setResult] = useState<QuerySimulationResult | null>(lastResult);
  const [running, setRunning] = useState(false);
  const [queryError, setQueryError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<'answer' | 'd_stages' | 'c_rrf' | 'e_ledger' | 'wire'>('answer');
  const [wireKey, setWireKey] = useState<'b_search' | 'c_retrieval' | 'd_envelope' | 'd_support_map' | 'e_receipt'>('d_support_map');
  const [activeCite, setActiveCite] = useState<number>(1);
  const [openGroups, setOpenGroups] = useState({ c: true, d: false, e: false });

  const toggleGroup = (k: 'c' | 'd' | 'e') =>
    setOpenGroups((prev) => ({ ...prev, [k]: !prev[k] }));

  const togglePrincipal = (p: string) => {
    const next = identity.principals.includes(p)
      ? identity.principals.filter((x) => x !== p)
      : [...identity.principals, p];
    onIdentityChange({ ...identity, principals: next });
  };

  const execute = async (override?: Partial<QueryOptions>) => {
    const nextOpts = { ...opts, ...override };
    setOpts(nextOpts);
    setRunning(true);
    setQueryError(null);
    try {
      const res = await onRunQuery(nextOpts);
      setResult(res);
      setActiveCite(1);
    } catch (err) {
      setQueryError(err instanceof Error ? err.message : 'Query failed');
    } finally {
      setRunning(false);
    }
  };

  const selectedCitation = result?.citations.find((c) => c.index === activeCite) ?? result?.citations[0];
  const maxRrf = result && result.c_hits.length > 0
    ? Math.max(...result.c_hits.map((h) => h.rrf_score), 0.001)
    : 0.001;

  const principalInitials = (p: string) => {
    const part = p.includes(':') ? p.split(':')[1] : p;
    return part.slice(0, 2).toUpperCase();
  };

  const packedTokens = result
    ? result.citations.reduce((sum, c) => sum + Math.ceil(c.quote.length / 4), 0)
    : 0;
  const budgetPct = Math.min(100, Math.round((packedTokens / Math.max(1, opts.context_token_budget)) * 100));

  return (
    <div className="q-stack">
      {/* Scenario Presets Row (pill cards) */}
      <section className="card q-presets-card" aria-label="Preset query scenarios">
        <div className="q-presets-row">
          <span className="mono q-presets-label">Scenarios</span>
          {QUERY_SCENARIOS.map((sc) => (
            <button
              key={sc.id}
              type="button"
              className="q-preset-pill"
              onClick={() => void execute({ query: sc.query })}
              title={sc.description}
            >
              <StatusBadge value={sc.badge} tone={sc.tone} />
              <span>{sc.label}</span>
            </button>
          ))}
        </div>
      </section>

      <div className="q-layout">
        {/* LEFT CONTROL RAIL */}
        <section className="card q-controls-card" aria-label="Harness inputs and options">
          <div className="card-head">
            <div>
              <h2 className="card-title">Harness inputs</h2>
              <p className="card-sub">Configure live C, D & E parameters</p>
            </div>
            <span className="mono q-char-count">{opts.query.length}/2000</span>
          </div>

          <div className="stack">
            <div className="field">
              <label className="label" htmlFor="q-prompt">User query</label>
              <textarea
                id="q-prompt"
                className="textarea"
                value={opts.query}
                onChange={(e) => setOpts({ ...opts, query: e.target.value })}
                placeholder="Ask a grounded policy, engineering, or compensation question…"
              />
            </div>

            <div className="field">
              <div className="label">
                <span>Trusted principals ({identity.tenant_id})</span>
                <span className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
                  acl_v{identity.acl_version}
                </span>
              </div>
              <div className="q-principal-wrap">
                {AVAILABLE_PRINCIPALS.map((p) => {
                  const selected = identity.principals.includes(p);
                  return (
                    <button
                      key={p}
                      type="button"
                      aria-pressed={selected}
                      className={`q-principal-pill ${selected ? 'is-selected' : ''}`}
                      onClick={() => togglePrincipal(p)}
                    >
                      <span className="q-principal-dot" aria-hidden="true">
                        {principalInitials(p)}
                      </span>
                      <span className="mono">{p}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="grid-2" style={{ gap: 10 }}>
              <div className="field">
                <label className="label" htmlFor="q-topk">max_chunks (k)</label>
                <input
                  id="q-topk"
                  type="number"
                  min={1}
                  max={50}
                  className="input mono"
                  value={opts.max_chunks}
                  onChange={(e) => setOpts({ ...opts, max_chunks: Number(e.target.value) || 1 })}
                />
              </div>
              <div className="field">
                <label className="label" htmlFor="q-deadline">deadline_ms</label>
                <input
                  id="q-deadline"
                  type="number"
                  min={50}
                  max={30000}
                  step={50}
                  className="input mono"
                  value={opts.deadline_ms}
                  onChange={(e) => setOpts({ ...opts, deadline_ms: Number(e.target.value) || 50 })}
                />
              </div>
            </div>

            {/* Component C Accordion */}
            <div className="accordion">
              <button
                type="button"
                className="accordion-head"
                aria-expanded={openGroups.c}
                onClick={() => toggleGroup('c')}
              >
                <span>Component C · Retrieval & RRF</span>
                {openGroups.c ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
              </button>
              {openGroups.c && (
                <div className="accordion-body">
                  <div className="grid-2" style={{ gap: 10 }}>
                    <div className="field">
                      <label className="label" htmlFor="q-strategy">strategy</label>
                      <select
                        id="q-strategy"
                        className="select mono"
                        value={opts.strategy}
                        onChange={(e) => setOpts({ ...opts, strategy: e.target.value as QueryOptions['strategy'] })}
                      >
                        <option value="hybrid">hybrid (BM25 + vec)</option>
                        <option value="keyword">keyword (BM25)</option>
                      </select>
                    </div>
                    <div className="field">
                      <label className="label" htmlFor="q-rrfk">rrf_k</label>
                      <input
                        id="q-rrfk"
                        type="number"
                        className="input mono"
                        value={opts.rrf_k}
                        onChange={(e) => setOpts({ ...opts, rrf_k: Number(e.target.value) || 60 })}
                      />
                    </div>
                  </div>
                  <div className="grid-2" style={{ gap: 10 }}>
                    <div className="field">
                      <label className="label" htmlFor="q-vw">vector_weight</label>
                      <input
                        id="q-vw"
                        type="number"
                        step={0.1}
                        min={0}
                        max={1}
                        className="input mono"
                        value={opts.vector_weight}
                        onChange={(e) => setOpts({ ...opts, vector_weight: Number(e.target.value) })}
                      />
                    </div>
                    <div className="field">
                      <label className="label" htmlFor="q-kw">keyword_weight</label>
                      <input
                        id="q-kw"
                        type="number"
                        step={0.1}
                        min={0}
                        max={1}
                        className="input mono"
                        value={opts.keyword_weight}
                        onChange={(e) => setOpts({ ...opts, keyword_weight: Number(e.target.value) })}
                      />
                    </div>
                  </div>

                  {/* Disabled per Decision A */}
                  <div className="field">
                    <label className="label" htmlFor="q-rungs">
                      <span>max_refinement_rungs</span>
                      <NotAppliedTag />
                    </label>
                    <select
                      id="q-rungs"
                      className="select mono"
                      value={opts.max_refinement_rungs}
                      disabled
                    >
                      <option value={1}>1 rung (query rewrite)</option>
                      <option value={2}>2 rungs (widen + reformulate)</option>
                    </select>
                  </div>
                  <div className="q-toggle-row is-disabled">
                    <div>
                      <div className="q-toggle-title">Include parent chunk context</div>
                      <NotAppliedTag />
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={opts.include_parent_context}
                      aria-label="Include parent chunk context (not applied by backend)"
                      className="toggle-switch"
                      disabled
                    />
                  </div>
                  <div className="q-toggle-row is-disabled">
                    <div>
                      <div className="q-toggle-title">Strict embedding_version match</div>
                      <NotAppliedTag />
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={opts.strict_embedding_version}
                      aria-label="Strict embedding version match (not applied by backend)"
                      className="toggle-switch"
                      disabled
                    />
                  </div>
                </div>
              )}
            </div>

            {/* Component D Accordion */}
            <div className="accordion">
              <button
                type="button"
                className="accordion-head"
                aria-expanded={openGroups.d}
                onClick={() => toggleGroup('d')}
              >
                <span>Component D · Evidence Assessment</span>
                {openGroups.d ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
              </button>
              {openGroups.d && (
                <div className="accordion-body">
                  <div className="grid-2" style={{ gap: 10 }}>
                    <div className="field">
                      <label className="label" htmlFor="q-asof">as_of date</label>
                      <input
                        id="q-asof"
                        type="date"
                        className="input mono"
                        value={opts.as_of}
                        onChange={(e) => setOpts({ ...opts, as_of: e.target.value })}
                      />
                    </div>
                    <div className="field">
                      <label className="label" htmlFor="q-ctx">context_budget</label>
                      <input
                        id="q-ctx"
                        type="number"
                        step={128}
                        className="input mono"
                        value={opts.context_token_budget}
                        onChange={(e) => setOpts({ ...opts, context_token_budget: Number(e.target.value) || 512 })}
                      />
                    </div>
                  </div>
                  <div className="field">
                    <label className="label" htmlFor="q-temporal">
                      <span>temporal_mode</span>
                      <NotAppliedTag />
                    </label>
                    <select
                      id="q-temporal"
                      className="select mono"
                      value={opts.temporal_mode}
                      disabled
                    >
                      <option value="effective_on">effective_on</option>
                      <option value="latest_active">latest_active</option>
                    </select>
                  </div>
                  <div className="field">
                    <label className="label" htmlFor="q-reranker">reranker provider</label>
                    <select
                      id="q-reranker"
                      className="select mono"
                      value={opts.reranker}
                      onChange={(e) => setOpts({ ...opts, reranker: e.target.value as QueryOptions['reranker'] })}
                    >
                      <option value="lexical_baseline">lexical_baseline (default)</option>
                      <option value="cross_encoder" disabled>
                        cross_encoder (Not applied by backend)
                      </option>
                      <option value="llm_reranker">llm_reranker (batch fn)</option>
                    </select>
                  </div>
                  <div className="field">
                    <label className="label" htmlFor="q-verifier">support_verifier (Stage 6)</label>
                    <select
                      id="q-verifier"
                      className="select mono"
                      value={opts.nli_verifier}
                      onChange={(e) => setOpts({ ...opts, nli_verifier: e.target.value as QueryOptions['nli_verifier'] })}
                    >
                      <option value="deterministic_demo">deterministic_demo (exact)</option>
                      <option value="local_nli">local_nli (entailment)</option>
                      <option value="none">none (forces unknown/abstain)</option>
                    </select>
                  </div>
                  <div className="q-toggle-row">
                    <span>require_registered_sources</span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={opts.require_registered_sources}
                      aria-label="Toggle registered sources requirement"
                      className="toggle-switch"
                      onClick={() => setOpts({ ...opts, require_registered_sources: !opts.require_registered_sources })}
                    />
                  </div>
                </div>
              )}
            </div>

            {/* Component E Accordion */}
            <div className="accordion">
              <button
                type="button"
                className="accordion-head"
                aria-expanded={openGroups.e}
                onClick={() => toggleGroup('e')}
              >
                <span>Component E · Policy & Gateway</span>
                {openGroups.e ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
              </button>
              {openGroups.e && (
                <div className="accordion-body">
                  <div className="field">
                    <label className="label" htmlFor="q-route">provider_route</label>
                    <select
                      id="q-route"
                      className="select mono"
                      value={opts.provider_route}
                      onChange={(e) => setOpts({ ...opts, provider_route: e.target.value as QueryOptions['provider_route'] })}
                    >
                      <option value="fixture_offline">fixture_offline (no LLM)</option>
                      <option value="gemini_hosted">gemini_hosted (policy gated)</option>
                    </select>
                  </div>
                  <div className="field">
                    <label className="label" htmlFor="q-entail">entailment_mode</label>
                    <select
                      id="q-entail"
                      className="select mono"
                      value={opts.entailment_mode}
                      onChange={(e) => setOpts({ ...opts, entailment_mode: e.target.value as QueryOptions['entailment_mode'] })}
                    >
                      <option value="exact_quotation_only">exact_quotation_only</option>
                      <option value="single_judge_paraphrase">single_judge_paraphrase</option>
                      <option value="dual_judge_high_risk">dual_judge_high_risk</option>
                    </select>
                  </div>
                  <div className="grid-2" style={{ gap: 10 }}>
                    <div className="field">
                      <label className="label" htmlFor="q-attempts">
                        <span>max_attempts</span>
                        <NotAppliedTag />
                      </label>
                      <select
                        id="q-attempts"
                        className="select mono"
                        value={opts.max_attempts}
                        disabled
                      >
                        <option value={1}>1 (no refine)</option>
                        <option value={2}>2 (1 retry)</option>
                        <option value={3}>3 (max)</option>
                      </select>
                    </div>
                    <div className="field">
                      <label className="label" htmlFor="q-budget">
                        <span>budget (µUSD)</span>
                        <NotAppliedTag />
                      </label>
                      <input
                        id="q-budget"
                        type="number"
                        step={500}
                        className="input mono"
                        value={opts.budget_usd_micros}
                        disabled
                      />
                    </div>
                  </div>
                  <div className="q-toggle-row is-disabled">
                    <div>
                      <div className="q-toggle-title">enable_fallback</div>
                      <NotAppliedTag />
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={opts.enable_fallback}
                      aria-label="Enable fallback (not applied by backend)"
                      className="toggle-switch"
                      disabled
                    />
                  </div>
                  <div className="q-toggle-row">
                    <span>allow_external_providers</span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={opts.allow_external_providers}
                      aria-label="Toggle external providers"
                      className="toggle-switch"
                      onClick={() => setOpts({ ...opts, allow_external_providers: !opts.allow_external_providers })}
                    />
                  </div>
                  <div className="q-toggle-row">
                    <span className="row" style={{ gap: 6 }}>
                      <Lock size={13} color="var(--success)" aria-hidden="true" />
                      Fail-closed ACL & digest gate
                    </span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={true}
                      className="toggle-switch"
                      disabled
                      aria-label="Fail-closed ACL and digest gate locked on"
                    />
                  </div>
                </div>
              )}
            </div>

            <button
              type="button"
              className="btn-lime btn-lg btn-block"
              disabled={running}
              onClick={() => void execute()}
            >
              {running ? (
                <span className="pulse-lime-dot" style={{ width: 8, height: 8, background: '#111111', boxShadow: 'none' }} aria-hidden="true" />
              ) : (
                <Play size={15} fill="#111111" strokeWidth={1.75} aria-hidden="true" />
              )}
              {running ? 'Running E → C ⇄ B → D → E…' : 'Run Harness'}
            </button>

            {queryError && (
              <div className="backend-banner" style={{ marginBottom: 0 }} role="alert">
                <span className="mono backend-banner-text">API error: {queryError}</span>
              </div>
            )}
          </div>
        </section>

        {/* RIGHT RESULTS WORKBENCH */}
        <section className="card q-results-card" aria-label="Execution output">
          <div className="card-head" style={{ flexWrap: 'wrap' }}>
            <div className="row-wrap" style={{ gap: 8 }}>
              <h2 className="card-title">Execution output</h2>
              {result && <StatusBadge value={result.outcome} />}
              {result?.error_code && <span className="badge badge-rose">{result.error_code}</span>}
            </div>

            <div className="tabs" role="tablist" aria-label="Query output sections">
              <button type="button" role="tab" aria-selected={activeTab === 'answer'} className={`tab-btn ${activeTab === 'answer' ? 'active' : ''}`} onClick={() => setActiveTab('answer')}>
                Answer & Citations
              </button>
              <button type="button" role="tab" aria-selected={activeTab === 'd_stages'} className={`tab-btn ${activeTab === 'd_stages' ? 'active' : ''}`} onClick={() => setActiveTab('d_stages')}>
                D 8-Stage
              </button>
              <button type="button" role="tab" aria-selected={activeTab === 'c_rrf'} className={`tab-btn ${activeTab === 'c_rrf' ? 'active' : ''}`} onClick={() => setActiveTab('c_rrf')}>
                C RRF ({result?.returned_count ?? 0})
              </button>
              <button type="button" role="tab" aria-selected={activeTab === 'e_ledger'} className={`tab-btn ${activeTab === 'e_ledger' ? 'active' : ''}`} onClick={() => setActiveTab('e_ledger')}>
                E Ledger
              </button>
              <button type="button" role="tab" aria-selected={activeTab === 'wire'} className={`tab-btn ${activeTab === 'wire' ? 'active' : ''}`} onClick={() => setActiveTab('wire')}>
                Wire JSON
              </button>
            </div>
          </div>

          {running ? (
            <div className="stack" aria-busy="true" aria-live="polite">
              <div className="row" style={{ gap: 10 }}>
                <span className="pulse-lime-dot" aria-hidden="true" />
                <span className="mono" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                  Executing live pipeline E → C ⇄ B → D → E…
                </span>
              </div>
              <div className="skeleton" style={{ height: 68 }} />
              <div className="skeleton" style={{ height: 128 }} />
              <div className="skeleton" style={{ height: 96 }} />
            </div>
          ) : !result ? (
            <div className="empty-state">
              <Illustration name="query-empty" decorative maxWidth={240} />
              <div className="empty-state-title">Ready for your first question</div>
              <div className="empty-state-desc">
                Choose a scenario preset above or click <strong>Run Harness</strong> to run the live E → C ⇄ B → D → E pipeline.
              </div>
            </div>
          ) : (
            <div className="stack" style={{ gap: 16 }}>
              {/* Compact Metadata Tiles */}
              <div className="grid-4" style={{ gap: 10 }}>
                <div className="tile">
                  <div className="mono ov-tile-k">Run ID</div>
                  <div className="mono q-meta-val">{result.run_id}</div>
                </div>
                <div className="tile">
                  <div className="mono ov-tile-k">Attempt mapping</div>
                  <div className="mono q-meta-val">E={result.e_attempt} · D={result.d_attempt}</div>
                </div>
                <div className="tile">
                  <div className="mono ov-tile-k">Total / reason</div>
                  <div className="mono q-meta-val">{result.total_ms} ms · {result.status_reason}</div>
                </div>
                <div className="tile">
                  <div className="mono ov-tile-k">Scope hash</div>
                  <div className="mono q-meta-val">{result.permission_scope_hash}</div>
                </div>
              </div>

              {/* TAB: ANSWER & CITATIONS */}
              {activeTab === 'answer' && (
                <>
                    <div className={`q-answer-card outcome-${result.outcome.toLowerCase()}`}>
                      {(result.outcome === 'ABSTAINED' || result.outcome === 'DENIED') && (
                        <div style={{ display: 'flex', justifyContent: 'center', marginBottom: 12 }}>
                          <Illustration
                            name={result.outcome === 'ABSTAINED' ? 'abstain' : 'acl-denied'}
                            alt={
                              result.outcome === 'ABSTAINED'
                                ? 'Character shrugging beside an empty folder'
                                : 'Character standing at a locked door holding a key card'
                            }
                            maxWidth={210}
                          />
                        </div>
                      )}
                    <div className="row" style={{ gap: 8, marginBottom: 10 }}>
                      {result.outcome === 'VERIFIED' ? (
                        <CheckCircle2 size={18} color="var(--success)" aria-hidden="true" />
                      ) : result.outcome === 'PARTIAL' ? (
                        <AlertTriangle size={18} color="var(--warning-dot)" aria-hidden="true" />
                      ) : (
                        <ShieldAlert size={18} color="var(--danger)" aria-hidden="true" />
                      )}
                      <span className="q-answer-heading">
                        {result.outcome === 'VERIFIED'
                          ? 'Verified evidence-backed response'
                          : result.outcome === 'PARTIAL'
                          ? 'Partial response (conflict or authority caveat)'
                          : 'Fail-closed non-publication'}
                      </span>
                    </div>

                    <div className="q-answer-text">
                      {result.answer_segments.map((seg, i) =>
                        seg.citationIndex ? (
                          <button
                            key={i}
                            type="button"
                            className={`q-cite-chip ${activeCite === seg.citationIndex ? 'is-active' : ''}`}
                            onClick={() => setActiveCite(seg.citationIndex!)}
                          >
                            {seg.text}
                          </button>
                        ) : (
                          <span key={i}>{seg.text}</span>
                        )
                      )}
                    </div>
                  </div>

                  {result.conflicts.length > 0 && (
                    <div className="tile" style={{ background: 'var(--warning-bg)', borderColor: 'var(--warning-line)' }}>
                      <div className="mono ov-tile-k" style={{ color: 'var(--warning)', marginBottom: 6 }}>
                        Stage 5 contradiction detected
                      </div>
                      {result.conflicts.map((cf, i) => (
                        <div key={i} style={{ fontSize: 13, color: 'var(--ink)' }}>
                          <strong>{cf.claim}</strong> — {cf.source_a} vs {cf.source_b}. {cf.resolution}
                        </div>
                      ))}
                    </div>
                  )}

                  {selectedCitation && (
                    <div className="tile q-cite-detail">
                      <div className="row-wrap" style={{ justifyContent: 'space-between', marginBottom: 12 }}>
                        <div className="row-wrap">
                          <span className="badge badge-lime">Citation [{selectedCitation.index}]</span>
                          <span className="mono" style={{ fontSize: 11.5 }}>
                            ({selectedCitation.document_id}, {selectedCitation.document_version}, {selectedCitation.chunk_id})
                          </span>
                          <StatusBadge value={selectedCitation.trust_level} />
                        </div>
                        {result.citations.length > 1 && (
                          <div className="row-wrap">
                            {result.citations.map((c) => (
                              <button
                                key={c.index}
                                type="button"
                                className={`chip ${activeCite === c.index ? 'selected' : ''}`}
                                onClick={() => setActiveCite(c.index)}
                              >
                                [{c.index}] {c.document_id}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>

                      <div className="q-quote-box">
                        <mark className="lime-highlight">{selectedCitation.quote}</mark>
                      </div>

                      <div className="grid-3" style={{ gap: 10, marginTop: 12 }}>
                        <div className="q-kv">
                          <div className="mono ov-tile-k">D/E chunk-relative</div>
                          <div className="mono q-meta-val">[{selectedCitation.start}, {selectedCitation.end}) code pts</div>
                        </div>
                        <div className="q-kv">
                          <div className="mono ov-tile-k">B page-relative</div>
                          <div className="mono q-meta-val">
                            p.{selectedCitation.page_start ?? '—'} [{selectedCitation.page_char_start}, {selectedCitation.page_char_end})
                          </div>
                        </div>
                        <div className="q-kv">
                          <div className="mono ov-tile-k">SupportMap binding</div>
                          <div className="mono q-meta-val" style={{ color: 'var(--success)' }}>
                            {selectedCitation.binding}
                          </div>
                        </div>
                      </div>
                    </div>
                  )}
                </>
              )}

              {/* TAB: D 8-STAGE (Decision B: no measured ms, show status + "nominal") */}
              {activeTab === 'd_stages' && (
                <div className="v-timeline">
                  {result.d_stages.length === 0 ? (
                    <div className="empty-state" style={{ padding: '24px 12px' }}>
                      <div className="empty-state-desc">
                        Component D did not run because upstream admission or policy blocked the request.
                      </div>
                    </div>
                  ) : (
                    result.d_stages.map((st, idx) => (
                      <div key={st.id} className="v-timeline-row">
                        <div className="v-timeline-rail" aria-hidden="true">
                          <span className={`v-node status-${st.status}`}>{st.id}</span>
                          {idx < result.d_stages.length - 1 && <span className="v-dashed" />}
                        </div>
                        <div className="v-timeline-card">
                          <div className="row-wrap" style={{ justifyContent: 'space-between' }}>
                            <div className="q-stage-name">{st.name}</div>
                            <div className="row" style={{ gap: 8 }}>
                              <StatusBadge value={st.status} />
                              <span className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
                                nominal
                              </span>
                            </div>
                          </div>
                          <div className="q-stage-summary">{st.summary}</div>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              )}

              {/* TAB: C RRF (slim horizontal score bars) */}
              {activeTab === 'c_rrf' && (
                <div className="stack" style={{ gap: 10 }}>
                  {result.c_hits.length === 0 ? (
                    <div className="empty-state" style={{ padding: '24px 12px' }}>
                      <div className="empty-state-desc">
                        No authorized chunks matched (returned=0, acl_dropped={result.acl_dropped_count}).
                      </div>
                    </div>
                  ) : (
                    result.c_hits.map((h) => {
                      const pct = Math.max(8, Math.round((h.rrf_score / maxRrf) * 100));
                      return (
                        <div key={h.chunk.chunk_id} className="q-rrf-row">
                          <div className="q-rrf-top">
                            <div className="row-wrap">
                              <span className="q-rrf-rank mono">#{h.fused_rank}</span>
                              <span className="mono" style={{ fontSize: 12, fontWeight: 600 }}>
                                ({h.chunk.document_id}, {h.chunk.document_version}, {h.chunk.chunk_id})
                              </span>
                              <StatusBadge value={h.chunk.trust_level} />
                              <StatusBadge value={h.version_consistent ? 'MATCH' : 'DROP'} tone={h.version_consistent ? 'emerald' : 'rose'} />
                            </div>
                            <span className="mono" style={{ fontSize: 12, fontWeight: 600 }}>
                              RRF {h.rrf_score}
                            </span>
                          </div>
                          <div className="q-rrf-bar-track" aria-hidden="true">
                            <div className="q-rrf-bar-fill" style={{ width: `${pct}%` }} />
                          </div>
                          <div className="row-wrap mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                            <span>KW: {h.keyword_score ?? '—'} {h.keyword_rank ? `(#${h.keyword_rank})` : ''}</span>
                            <span>·</span>
                            <span>Vec: {h.vector_score ?? '—'} {h.vector_rank ? `(#${h.vector_rank})` : ''}</span>
                            <span>·</span>
                            <span>Sub-queries: {h.sub_query_ids.join(', ')}</span>
                          </div>
                        </div>
                      );
                    })
                  )}
                </div>
              )}

              {/* TAB: E LEDGER (Decision B: hatched usage bar + "no paid model calls") */}
              {activeTab === 'e_ledger' && (
                <div className="stack" style={{ gap: 14 }}>
                  <div className="tile">
                    <div className="row-wrap" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
                      <div>
                        <div className="mono ov-tile-k">Context token budget</div>
                        <div style={{ fontSize: 13.5, fontWeight: 600, marginTop: 2 }}>
                          {packedTokens} / {opts.context_token_budget} tokens packed
                        </div>
                      </div>
                      <span className="badge badge-emerald">
                        <span className="badge-dot" aria-hidden="true" />
                        No paid model calls
                      </span>
                    </div>
                    <div className="hatch-progress" role="progressbar" aria-valuenow={budgetPct} aria-valuemin={0} aria-valuemax={100}>
                      <div className="hatch-progress-fill" style={{ width: `${budgetPct}%` }} />
                    </div>
                  </div>

                  <div className="grid-2" style={{ gap: 10 }}>
                    <div className="tile">
                      <div className="mono ov-tile-k">Committed receipt digest</div>
                      <div className="mono q-meta-val" style={{ wordBreak: 'break-all' }}>
                        {result.committed_digest ?? 'NOT COMMITTED (fail-closed)'}
                      </div>
                    </div>
                    <div className="tile">
                      <div className="mono ov-tile-k">Refinement rungs used</div>
                      <div className="mono q-meta-val">
                        {result.refinement_rungs_used} / {opts.max_refinement_rungs} (widen + reformulate)
                      </div>
                    </div>
                  </div>

                  <div className="table-scroll">
                    <table className="table">
                      <thead>
                        <tr>
                          <th>Operation</th>
                          <th>Phase</th>
                          <th>Attempt</th>
                          <th>Tokens</th>
                          <th>Cost</th>
                          <th>Note</th>
                        </tr>
                      </thead>
                      <tbody>
                        {result.ledger.map((row, idx) => (
                          <tr key={idx}>
                            <td className="mono" style={{ fontWeight: 500 }}>{row.op}</td>
                            <td>
                              <StatusBadge
                                value={row.phase}
                                tone={row.phase === 'commit' ? 'emerald' : row.phase === 'reserve' ? 'amber' : 'cyan'}
                              />
                            </td>
                            <td className="mono">{row.attempt}</td>
                            <td className="mono">{row.tokens}</td>
                            <td className="mono" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                              {row.usd_micros === 0 ? 'no paid model calls' : `${row.usd_micros} µUSD`}
                            </td>
                            <td style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>{row.note}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* TAB: WIRE JSON */}
              {activeTab === 'wire' && (
                <div className="stack" style={{ gap: 12 }}>
                  <div className="row-wrap">
                    {([
                      ['b_search', 'component-b.search.v1'],
                      ['c_retrieval', 'component-c.retrieval.v1'],
                      ['d_envelope', 'AssessmentEnvelope'],
                      ['d_support_map', 'component-d.support-map.v1'],
                      ['e_receipt', 'Store.committed'],
                    ] as const).map(([key, label]) => (
                      <button
                        key={key}
                        type="button"
                        className={`chip ${wireKey === key ? 'selected' : ''}`}
                        onClick={() => setWireKey(key)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                  <JsonViewer
                    title={wireKey}
                    data={result.wire[wireKey] ?? { status: 'absent', reason: 'fail-closed: no sufficient support map emitted' }}
                  />
                </div>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  );
};

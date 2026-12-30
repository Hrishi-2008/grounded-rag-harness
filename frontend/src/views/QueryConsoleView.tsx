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

  return (
    <div className="page-stack">
      {/* Preset Scenario Strip */}
      <div className="card">
        <div className="card-body" style={{ padding: '12px 14px', display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <span className="kv-k" style={{ marginRight: 6 }}>Scenarios</span>
          {QUERY_SCENARIOS.map((sc) => (
            <button
              key={sc.id}
              className="btn btn-sm"
              onClick={() => execute({ query: sc.query })}
              title={sc.description}
            >
              <StatusBadge value={sc.badge} tone={sc.tone} />
              {sc.label}
            </button>
          ))}
        </div>
      </div>

      <div className="grid-query">
        {/* LEFT CONTROL RAIL — Every Real Backend Option */}
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Harness Inputs & Options</h2>
            <span className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
              {opts.query.length} / 2000 chars
            </span>
          </div>

          <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 11 }}>
            <div className="field">
              <div className="field-label">
                <span>User Query</span>
                <span className="field-hint">limit ≤ 2000</span>
              </div>
              <textarea
                className="textarea"
                value={opts.query}
                onChange={(e) => setOpts({ ...opts, query: e.target.value })}
                placeholder="Ask a grounded policy, engineering, or compensation question…"
              />
            </div>

            <div className="field">
              <div className="field-label">
                <span>Trusted Principals ({identity.tenant_id})</span>
                <span className="field-hint">acl_v{identity.acl_version}</span>
              </div>
              <div className="chip-group">
                {AVAILABLE_PRINCIPALS.map((p) => (
                  <button
                    key={p}
                    type="button"
                    className={`chip ${identity.principals.includes(p) ? 'selected' : ''}`}
                    onClick={() => togglePrincipal(p)}
                  >
                    {p}
                  </button>
                ))}
              </div>
            </div>

            <div className="grid-2" style={{ gap: 8 }}>
              <div className="field">
                <label className="field-label" htmlFor="q-topk">max_chunks (k)</label>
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
                <label className="field-label" htmlFor="q-deadline">deadline_ms</label>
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

            {/* Component C Options */}
            <div className="option-group">
              <button className="option-group-header" onClick={() => toggleGroup('c')}>
                <span>Component C · Retrieval & RRF</span>
                {openGroups.c ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              </button>
              {openGroups.c && (
                <div className="option-group-body">
                  <div className="grid-2" style={{ gap: 8 }}>
                    <div className="field">
                      <label className="field-label">strategy</label>
                      <select
                        className="select mono"
                        value={opts.strategy}
                        onChange={(e) => setOpts({ ...opts, strategy: e.target.value as QueryOptions['strategy'] })}
                      >
                        <option value="hybrid">hybrid (BM25+vec)</option>
                        <option value="keyword">keyword (BM25)</option>
                      </select>
                    </div>
                    <div className="field">
                      <label className="field-label">rrf_k</label>
                      <input
                        type="number"
                        className="input mono"
                        value={opts.rrf_k}
                        onChange={(e) => setOpts({ ...opts, rrf_k: Number(e.target.value) || 60 })}
                      />
                    </div>
                  </div>
                  <div className="grid-2" style={{ gap: 8 }}>
                    <div className="field">
                      <label className="field-label">vector_weight</label>
                      <input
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
                      <label className="field-label">keyword_weight</label>
                      <input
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
                  <div className="field">
                    <div className="field-label">
                      <span>max_refinement_rungs</span>
                      <span className="field-hint">rung 3 unavailable</span>
                    </div>
                    <select
                      className="select mono"
                      value={opts.max_refinement_rungs}
                      onChange={(e) => setOpts({ ...opts, max_refinement_rungs: Number(e.target.value) as 1 | 2 })}
                    >
                      <option value={1}>1 rung (query rewrite)</option>
                      <option value={2}>2 rungs (expand + relax)</option>
                    </select>
                  </div>
                  <div className="toggle-row">
                    <span>Include parent chunk context</span>
                    <button
                      type="button"
                      className={`switch ${opts.include_parent_context ? 'on' : ''}`}
                      onClick={() => setOpts({ ...opts, include_parent_context: !opts.include_parent_context })}
                      aria-label="Toggle parent chunk context"
                    />
                  </div>
                  <div className="toggle-row">
                    <span>Strict embedding_version match</span>
                    <button
                      type="button"
                      className={`switch ${opts.strict_embedding_version ? 'on' : ''}`}
                      onClick={() => setOpts({ ...opts, strict_embedding_version: !opts.strict_embedding_version })}
                      aria-label="Toggle strict embedding version"
                    />
                  </div>
                </div>
              )}
            </div>

            {/* Component D Options */}
            <div className="option-group">
              <button className="option-group-header" onClick={() => toggleGroup('d')}>
                <span>Component D · Evidence Assessment</span>
                {openGroups.d ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              </button>
              {openGroups.d && (
                <div className="option-group-body">
                  <div className="grid-2" style={{ gap: 8 }}>
                    <div className="field">
                      <label className="field-label">as_of date</label>
                      <input
                        type="date"
                        className="input mono"
                        value={opts.as_of}
                        onChange={(e) => setOpts({ ...opts, as_of: e.target.value })}
                      />
                    </div>
                    <div className="field">
                      <label className="field-label">context_budget</label>
                      <input
                        type="number"
                        step={128}
                        className="input mono"
                        value={opts.context_token_budget}
                        onChange={(e) => setOpts({ ...opts, context_token_budget: Number(e.target.value) || 512 })}
                      />
                    </div>
                  </div>
                  <div className="field">
                    <label className="field-label">reranker provider</label>
                    <select
                      className="select mono"
                      value={opts.reranker}
                      onChange={(e) => setOpts({ ...opts, reranker: e.target.value as QueryOptions['reranker'] })}
                    >
                      <option value="lexical_baseline">lexical_baseline (default)</option>
                      <option value="cross_encoder">cross_encoder (local ST)</option>
                      <option value="llm_reranker">llm_reranker (batch fn)</option>
                    </select>
                  </div>
                  <div className="field">
                    <label className="field-label">support_verifier (Stage 6)</label>
                    <select
                      className="select mono"
                      value={opts.nli_verifier}
                      onChange={(e) => setOpts({ ...opts, nli_verifier: e.target.value as QueryOptions['nli_verifier'] })}
                    >
                      <option value="deterministic_demo">deterministic_demo (exact)</option>
                      <option value="local_nli">local_nli (entailment)</option>
                      <option value="none">none (forces unknown/abstain)</option>
                    </select>
                  </div>
                  <div className="toggle-row">
                    <span>require_registered_sources</span>
                    <button
                      type="button"
                      className={`switch ${opts.require_registered_sources ? 'on' : ''}`}
                      onClick={() => setOpts({ ...opts, require_registered_sources: !opts.require_registered_sources })}
                      aria-label="Toggle registered sources requirement"
                    />
                  </div>
                </div>
              )}
            </div>

            {/* Component E Options */}
            <div className="option-group">
              <button className="option-group-header" onClick={() => toggleGroup('e')}>
                <span>Component E · Policy & Gateway</span>
                {openGroups.e ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              </button>
              {openGroups.e && (
                <div className="option-group-body">
                  <div className="field">
                    <label className="field-label">provider_route</label>
                    <select
                      className="select mono"
                      value={opts.provider_route}
                      onChange={(e) => setOpts({ ...opts, provider_route: e.target.value as QueryOptions['provider_route'] })}
                    >
                      <option value="fixture_offline">fixture_offline (no LLM)</option>
                      <option value="gemini_hosted">gemini_hosted (policy gated)</option>
                    </select>
                  </div>
                  <div className="field">
                    <label className="field-label">entailment_mode</label>
                    <select
                      className="select mono"
                      value={opts.entailment_mode}
                      onChange={(e) => setOpts({ ...opts, entailment_mode: e.target.value as QueryOptions['entailment_mode'] })}
                    >
                      <option value="exact_quotation_only">exact_quotation_only</option>
                      <option value="single_judge_paraphrase">single_judge_paraphrase</option>
                      <option value="dual_judge_high_risk">dual_judge_high_risk</option>
                    </select>
                  </div>
                  <div className="grid-2" style={{ gap: 8 }}>
                    <div className="field">
                      <label className="field-label">max_attempts</label>
                      <select
                        className="select mono"
                        value={opts.max_attempts}
                        onChange={(e) => setOpts({ ...opts, max_attempts: Number(e.target.value) as 1 | 2 | 3 })}
                      >
                        <option value={1}>1 (no refine)</option>
                        <option value={2}>2 (1 retry)</option>
                        <option value={3}>3 (max)</option>
                      </select>
                    </div>
                    <div className="field">
                      <label className="field-label">budget (µUSD)</label>
                      <input
                        type="number"
                        step={500}
                        className="input mono"
                        value={opts.budget_usd_micros}
                        onChange={(e) => setOpts({ ...opts, budget_usd_micros: Number(e.target.value) || 0 })}
                      />
                    </div>
                  </div>
                  <div className="toggle-row">
                    <span>allow_external_providers</span>
                    <button
                      type="button"
                      className={`switch ${opts.allow_external_providers ? 'on' : ''}`}
                      onClick={() => setOpts({ ...opts, allow_external_providers: !opts.allow_external_providers })}
                      aria-label="Toggle external providers"
                    />
                  </div>
                  <div className="toggle-row">
                    <span style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
                      <Lock size={12} color="#146c43" />
                      Fail-closed ACL & digest gate
                    </span>
                    <button type="button" className="switch locked" disabled aria-label="Locked on" />
                  </div>
                </div>
              )}
            </div>

            <button className="btn btn-primary" disabled={running} onClick={() => void execute()}>
              <Play size={14} />
              {running ? 'Running E → C ⇄ B → D → E…' : 'Run Harness'}
            </button>
            {queryError && (
              <div className="mono" style={{ fontSize: 11, color: 'var(--rose)' }}>
                API Error: {queryError}
              </div>
            )}
          </div>
        </div>

        {/* RIGHT RESULTS WORKBENCH */}
        <div className="card">
          <div className="card-header" style={{ flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <h2 className="card-title">Execution Output</h2>
              {result && <StatusBadge value={result.outcome} dot />}
              {result?.error_code && <span className="badge badge-rose">{result.error_code}</span>}
            </div>

            <div className="tabs">
              <button className={`tab-btn ${activeTab === 'answer' ? 'active' : ''}`} onClick={() => setActiveTab('answer')}>
                Answer & Citations
              </button>
              <button className={`tab-btn ${activeTab === 'd_stages' ? 'active' : ''}`} onClick={() => setActiveTab('d_stages')}>
                D 8-Stage
              </button>
              <button className={`tab-btn ${activeTab === 'c_rrf' ? 'active' : ''}`} onClick={() => setActiveTab('c_rrf')}>
                C RRF ({result?.returned_count ?? 0})
              </button>
              <button className={`tab-btn ${activeTab === 'e_ledger' ? 'active' : ''}`} onClick={() => setActiveTab('e_ledger')}>
                E Ledger
              </button>
              <button className={`tab-btn ${activeTab === 'wire' ? 'active' : ''}`} onClick={() => setActiveTab('wire')}>
                Wire JSON
              </button>
            </div>
          </div>

          <div className="card-body">
            {!result ? (
              <div style={{ padding: '44px 16px', textAlign: 'center', color: 'var(--text-muted)' }}>
                Pick a preset scenario above or click <strong>Run Harness</strong> to execute the simulated E → C ⇄ B → D → E pipeline.
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                {/* Compact Telemetry Strip */}
                <div className="kv-grid">
                  <div className="kv-box">
                    <div className="kv-k">Run ID</div>
                    <div className="kv-v">{result.run_id}</div>
                  </div>
                  <div className="kv-box">
                    <div className="kv-k">Attempt Mapping</div>
                    <div className="kv-v">E={result.e_attempt} (1-based) · D={result.d_attempt} (0-based)</div>
                  </div>
                  <div className="kv-box">
                    <div className="kv-k">Latency / Status</div>
                    <div className="kv-v">{result.total_ms} ms · {result.status_reason}</div>
                  </div>
                  <div className="kv-box">
                    <div className="kv-k">Permission Scope</div>
                    <div className="kv-v" style={{ color: 'var(--accent-cyan)' }}>{result.permission_scope_hash}</div>
                  </div>
                </div>

                {/* TAB: ANSWER & CITATIONS */}
                {activeTab === 'answer' && (
                  <>
                    <div
                      className="card-elevated"
                      style={{
                        padding: 16,
                        borderColor:
                          result.outcome === 'VERIFIED'
                            ? 'var(--emerald-line)'
                            : result.outcome === 'PARTIAL'
                            ? 'var(--amber-line)'
                            : 'var(--rose-line)',
                        background:
                          result.outcome === 'VERIFIED'
                            ? '#f5fbf7'
                            : result.outcome === 'PARTIAL'
                            ? '#fefaf0'
                            : '#fff5f2',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
                        {result.outcome === 'VERIFIED' ? (
                          <CheckCircle2 size={16} color="#146c43" />
                        ) : result.outcome === 'PARTIAL' ? (
                          <AlertTriangle size={16} color="#9c5700" />
                        ) : (
                          <ShieldAlert size={16} color="#c63513" />
                        )}
                        <span style={{ fontWeight: 650, fontSize: 13 }}>
                          {result.outcome === 'VERIFIED'
                            ? 'Verified Evidence-Backed Response'
                            : result.outcome === 'PARTIAL'
                            ? 'Partial Response (Conflict / Non-Approved Caveat)'
                            : 'Fail-Closed Non-Publication'}
                        </span>
                      </div>
                      <div style={{ fontSize: 13.8, lineHeight: 1.65, color: 'var(--text-primary)' }}>
                        {result.answer_segments.map((seg, i) =>
                          seg.citationIndex ? (
                            <button
                              key={i}
                              className={`cite-inline ${activeCite === seg.citationIndex ? 'active' : ''}`}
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
                      <div className="card-elevated" style={{ padding: 12, borderColor: 'var(--amber-line)', background: '#fefaf0' }}>
                        <div className="kv-k" style={{ color: 'var(--amber)', marginBottom: 4 }}>Stage 5 Contradiction Detected</div>
                        {result.conflicts.map((cf, i) => (
                          <div key={i} style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                            <strong style={{ color: 'var(--text-primary)' }}>{cf.claim}</strong> — {cf.source_a} vs {cf.source_b}. {cf.resolution}
                          </div>
                        ))}
                      </div>
                    )}

                    {selectedCitation && (
                      <div className="card-elevated" style={{ padding: 14 }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10, flexWrap: 'wrap', gap: 8 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <span className="badge badge-cyan">Citation [{selectedCitation.index}]</span>
                            <span className="mono" style={{ fontSize: 12, color: 'var(--text-primary)' }}>
                              ({selectedCitation.document_id}, {selectedCitation.document_version}, {selectedCitation.chunk_id})
                            </span>
                            <StatusBadge value={selectedCitation.trust_level} />
                          </div>
                          {result.citations.length > 1 && (
                            <div className="chip-group">
                              {result.citations.map((c) => (
                                <button
                                  key={c.index}
                                  className={`chip ${activeCite === c.index ? 'selected' : ''}`}
                                  onClick={() => setActiveCite(c.index)}
                                >
                                  [{c.index}] {c.document_id}
                                </button>
                              ))}
                            </div>
                          )}
                        </div>

                        <div
                          style={{
                            background: 'var(--bg-input)',
                            border: '1px solid var(--border-subtle)',
                            borderRadius: 6,
                            padding: 12,
                            fontSize: 12.8,
                            lineHeight: 1.6,
                            marginBottom: 10,
                          }}
                        >
                          <span className="span-highlight">{selectedCitation.quote}</span>
                        </div>

                        <div className="kv-grid">
                          <div className="kv-box">
                            <div className="kv-k">D/E Chunk-Relative Span</div>
                            <div className="kv-v">[{selectedCitation.start}, {selectedCitation.end}) code pts</div>
                          </div>
                          <div className="kv-box">
                            <div className="kv-k">B Page-Relative Offset</div>
                            <div className="kv-v">
                              p.{selectedCitation.page_start ?? '—'} [{selectedCitation.page_char_start}, {selectedCitation.page_char_end})
                            </div>
                          </div>
                          <div className="kv-box">
                            <div className="kv-k">exact_digest (B)</div>
                            <div className="kv-v">{selectedCitation.exact_digest.slice(0, 26)}…</div>
                          </div>
                          <div className="kv-box">
                            <div className="kv-k">protected_digest (A)</div>
                            <div className="kv-v">{selectedCitation.protected_digest.slice(0, 26)}…</div>
                          </div>
                          <div className="kv-box">
                            <div className="kv-k">representation_id</div>
                            <div className="kv-v">{selectedCitation.representation_id.slice(0, 22)}…</div>
                          </div>
                          <div className="kv-box">
                            <div className="kv-k">SupportMap Binding</div>
                            <div className="kv-v" style={{ color: 'var(--emerald)' }}>{selectedCitation.binding}</div>
                          </div>
                        </div>
                      </div>
                    )}
                  </>
                )}

                {/* TAB: D 8-STAGE TRACE */}
                {activeTab === 'd_stages' && (
                  <div className="stage-list">
                    {result.d_stages.length === 0 ? (
                      <div style={{ color: 'var(--text-muted)', fontSize: 12.5 }}>
                        Component D did not run because upstream admission or policy blocked the request.
                      </div>
                    ) : (
                      result.d_stages.map((st) => (
                        <div key={st.id} className={`stage-item ${st.status}`}>
                          <div className="stage-num">{st.id}</div>
                          <div>
                            <div style={{ fontWeight: 600, color: 'var(--text-primary)', fontSize: 12.5 }}>
                              {st.name}
                            </div>
                            <div style={{ fontSize: 11.8, color: 'var(--text-secondary)', marginTop: 1 }}>
                              {st.summary}
                            </div>
                          </div>
                          <div style={{ textAlign: 'right' }}>
                            <StatusBadge value={st.status} />
                            <div className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)', marginTop: 3 }}>
                              {st.duration_ms} ms
                            </div>
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                )}

                {/* TAB: C RETRIEVAL & RRF */}
                {activeTab === 'c_rrf' && (
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Rank</th>
                          <th>Composite ID</th>
                          <th>Trust</th>
                          <th>KW Score / Rank</th>
                          <th>Vec Score / Rank</th>
                          <th>RRF Fused</th>
                          <th>Sub-Queries</th>
                          <th>C-R01 Check</th>
                        </tr>
                      </thead>
                      <tbody>
                        {result.c_hits.length === 0 ? (
                          <tr>
                            <td colSpan={8} style={{ textAlign: 'center', color: 'var(--text-muted)', padding: 20 }}>
                              No authorized chunks matched (returned=0, acl_dropped={result.acl_dropped_count}).
                            </td>
                          </tr>
                        ) : (
                          result.c_hits.map((h) => (
                            <tr key={h.chunk.chunk_id}>
                              <td className="mono" style={{ fontWeight: 700, color: 'var(--accent-cyan)' }}>
                                #{h.fused_rank}
                              </td>
                              <td className="mono" style={{ fontSize: 11.5, color: 'var(--text-primary)' }}>
                                ({h.chunk.document_id}, {h.chunk.document_version}, {h.chunk.chunk_id})
                              </td>
                              <td><StatusBadge value={h.chunk.trust_level} /></td>
                              <td className="mono">{h.keyword_score ?? '—'} {h.keyword_rank ? `(#${h.keyword_rank})` : ''}</td>
                              <td className="mono">{h.vector_score ?? '—'} {h.vector_rank ? `(#${h.vector_rank})` : ''}</td>
                              <td className="mono" style={{ fontWeight: 600, color: 'var(--emerald)' }}>{h.rrf_score}</td>
                              <td className="mono">{h.sub_query_ids.join(', ')}</td>
                              <td><StatusBadge value={h.version_consistent ? 'MATCH' : 'DROP'} tone={h.version_consistent ? 'emerald' : 'rose'} /></td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                )}

                {/* TAB: E LEDGER */}
                {activeTab === 'e_ledger' && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div className="kv-grid">
                      <div className="kv-box">
                        <div className="kv-k">Committed Receipt Digest</div>
                        <div className="kv-v">{result.committed_digest ?? 'NOT COMMITTED (fail-closed)'}</div>
                      </div>
                      <div className="kv-box">
                        <div className="kv-k">Refinement Rungs Used</div>
                        <div className="kv-v">{result.refinement_rungs_used} / {opts.max_refinement_rungs} (rung 3 unavailable)</div>
                      </div>
                    </div>
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Operation</th>
                            <th>Phase</th>
                            <th>Attempt</th>
                            <th>Tokens</th>
                            <th>µUSD</th>
                            <th>Note</th>
                          </tr>
                        </thead>
                        <tbody>
                          {result.ledger.map((row, idx) => (
                            <tr key={idx}>
                              <td className="mono" style={{ color: 'var(--text-primary)' }}>{row.op}</td>
                              <td><StatusBadge value={row.phase} tone={row.phase === 'commit' ? 'emerald' : row.phase === 'reserve' ? 'amber' : 'cyan'} /></td>
                              <td className="mono">{row.attempt}</td>
                              <td className="mono">{row.tokens}</td>
                              <td className="mono">{row.usd_micros}</td>
                              <td>{row.note}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {/* TAB: WIRE JSON */}
                {activeTab === 'wire' && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div className="chip-group">
                      {([
                        ['b_search', 'component-b.search.v1'],
                        ['c_retrieval', 'component-c.retrieval.v1'],
                        ['d_envelope', 'AssessmentEnvelope'],
                        ['d_support_map', 'component-d.support-map.v1'],
                        ['e_receipt', 'Store.committed'],
                      ] as const).map(([key, label]) => (
                        <button
                          key={key}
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
          </div>
        </div>
      </div>
    </div>
  );
};

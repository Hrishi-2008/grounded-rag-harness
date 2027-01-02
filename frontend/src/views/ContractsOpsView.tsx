import React, { useMemo, useState } from 'react';
import { Activity, FileCode2, Info, Settings, ShieldCheck } from 'lucide-react';
import { CONTRACT_CATALOG, ERROR_CODE_CATALOG } from '../data/mockCorpus';
import { Illustration } from '../components/Illustration';
import { LatencyBarChart } from '../components/LatencyBarChart';
import { StatusBadge } from '../components/StatusBadge';
import type { LiveContractsResponse, LiveTelemetryPoint } from '../api/client';
import type { SearchAuditEntry } from '../types/rag';

interface ContractsOpsViewProps {
  auditLog: SearchAuditEntry[];
  telemetry: LiveTelemetryPoint[];
  contractsInfo: LiveContractsResponse | null;
  reducedMotion: boolean;
  onToggleReducedMotion: () => void;
}

export const ContractsOpsView: React.FC<ContractsOpsViewProps> = ({
  auditLog,
  telemetry,
  contractsInfo,
  reducedMotion,
  onToggleReducedMotion,
}) => {
  const [tab, setTab] = useState<'contracts' | 'errors' | 'telemetry' | 'audit'>('contracts');

  const bSchemaCount = contractsInfo ? contractsInfo.b_schema_files.length : 19;
  const dSchemaCount = contractsInfo ? contractsInfo.d_schema_files.length : 3;
  const totalSchemas = contractsInfo?.total_schema_files ?? bSchemaCount + dSchemaCount;

  const totalAclDropped = useMemo(
    () => auditLog.reduce((sum, entry) => sum + (entry.acl_dropped ?? 0), 0),
    [auditLog]
  );

  return (
    <div className="ops-stack">
      <section className="card">
        <div className="card-head" style={{ flexWrap: 'wrap' }}>
          <div>
            <h2 className="card-title">Shared contracts, errors & observability</h2>
            <p className="card-sub">
              {totalSchemas} schema files on disk ({bSchemaCount} contracts + {dSchemaCount} component D)
            </p>
          </div>
          <div className="tabs" role="tablist" aria-label="Contracts and observability views">
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'contracts'}
              className={`tab-btn ${tab === 'contracts' ? 'active' : ''}`}
              onClick={() => setTab('contracts')}
            >
              <FileCode2 size={13} strokeWidth={1.75} aria-hidden="true" />
              Contracts ({CONTRACT_CATALOG.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'errors'}
              className={`tab-btn ${tab === 'errors' ? 'active' : ''}`}
              onClick={() => setTab('errors')}
            >
              Errors ({ERROR_CODE_CATALOG.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'telemetry'}
              className={`tab-btn ${tab === 'telemetry' ? 'active' : ''}`}
              onClick={() => setTab('telemetry')}
            >
              <Activity size={13} strokeWidth={1.75} aria-hidden="true" />
              Telemetry
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'audit'}
              className={`tab-btn ${tab === 'audit' ? 'active' : ''}`}
              onClick={() => setTab('audit')}
            >
              <ShieldCheck size={13} strokeWidth={1.75} aria-hidden="true" />
              Audit Log ({auditLog.length})
            </button>
          </div>
        </div>

        {/* Decision C explanation banner */}
        {(tab === 'contracts' || tab === 'errors') && (
          <div className="ops-info-banner">
            <Info size={16} strokeWidth={1.75} aria-hidden="true" style={{ flexShrink: 0 }} />
            <span style={{ flex: 1 }}>
              <strong>
                {totalSchemas} schema files on disk ({bSchemaCount} contracts + {dSchemaCount} component D)
              </strong>{' '}
              — the curated catalogue below highlights the <strong>{CONTRACT_CATALOG.length} core contracts</strong>{' '}
              and <strong>{ERROR_CODE_CATALOG.length} key error codes</strong> used across the UI.
            </span>
            <div className="ops-handover-art">
              <Illustration name="contracts-handover" decorative maxWidth={140} />
            </div>
          </div>
        )}

        {tab === 'contracts' && (
          <div className="grid-2" style={{ gap: 14 }}>
            {CONTRACT_CATALOG.map((c) => (
              <article key={c.schema} className="ops-contract-card">
                <div className="row-wrap" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
                  <span className="mono ops-schema-name">{c.schema}</span>
                  <span className="badge badge-slate">
                    {c.producer} → {c.consumer}
                  </span>
                </div>
                <p className="ops-contract-summary">{c.summary}</p>
                <ul className="ov-clean-list">
                  {c.invariants.map((inv) => (
                    <li key={inv}>{inv}</li>
                  ))}
                </ul>
              </article>
            ))}
          </div>
        )}

        {tab === 'errors' && (
          <div className="table-scroll">
            <table className="table">
              <thead>
                <tr>
                  <th>Error code</th>
                  <th>Owner</th>
                  <th>Phase</th>
                  <th>Retryable</th>
                  <th>Description</th>
                </tr>
              </thead>
              <tbody>
                {ERROR_CODE_CATALOG.map((e) => (
                  <tr key={e.code}>
                    <td className="mono" style={{ color: 'var(--danger)', fontWeight: 600 }}>
                      {e.code}
                    </td>
                    <td>
                      <StatusBadge value={`Component ${e.owner}`} tone="indigo" />
                    </td>
                    <td className="mono" style={{ fontSize: 12 }}>
                      {e.phase}
                    </td>
                    <td>
                      <StatusBadge value={e.retryable ? 'YES' : 'NO'} tone={e.retryable ? 'amber' : 'slate'} />
                    </td>
                    <td style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>{e.meaning}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {tab === 'telemetry' && (
          <div className="stack" style={{ gap: 18 }}>
            <div className="tile" style={{ padding: 20 }}>
              <div style={{ marginBottom: 12 }}>
                <div className="card-title" style={{ fontSize: 15 }}>Stage latency chart</div>
                <div className="card-sub">Per-run total pipeline duration (B + C + D nominal + E)</div>
              </div>
              <LatencyBarChart telemetry={telemetry} reducedMotion={reducedMotion} height={220} />
            </div>

            <div className="grid-3" style={{ gap: 14 }}>
              <div className="tile">
                <div className="mono ov-tile-k">Audited ACL drops</div>
                <div
                  className="ops-stat-val"
                  style={{ color: totalAclDropped === 0 ? 'var(--success)' : 'var(--danger)' }}
                >
                  {auditLog.length > 0 ? totalAclDropped : '—'}
                </div>
                <div className="ov-tile-sub">
                  Summed across {auditLog.length} audit log entr{auditLog.length === 1 ? 'y' : 'ies'}
                </div>
              </div>

              <div className="tile">
                <div className="mono ov-tile-k">Refinement rung 3</div>
                <div className="ops-stat-val" style={{ color: 'var(--warning)' }}>
                  Unsupported
                </div>
                <div className="ov-tile-sub">Returns status_reason=&quot;rung_unavailable&quot;</div>
              </div>

              <div className="tile">
                <div className="mono ov-tile-k">Schema files on disk</div>
                <div className="ops-stat-val">{totalSchemas}</div>
                <div className="ov-tile-sub">
                  {bSchemaCount} contracts + {dSchemaCount} component D
                </div>
              </div>
            </div>
          </div>
        )}

        {tab === 'audit' && (
          auditLog.length === 0 ? (
            <div className="empty-state">
              <Illustration name="audit-empty" decorative maxWidth={220} />
              <div className="empty-state-title">Audit log is empty</div>
              <div className="empty-state-desc">
                Facade search and lookup events will appear here automatically as queries run.
              </div>
            </div>
          ) : (
            <div className="table-scroll">
              <table className="table">
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Operation</th>
                    <th>Request / Trace</th>
                    <th>Tenant</th>
                    <th>Returned</th>
                    <th>ACL dropped</th>
                    <th>Took</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {auditLog.map((row) => (
                    <tr key={row.id}>
                      <td className="mono" style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                        {row.ts}
                      </td>
                      <td className="mono" style={{ fontSize: 12, fontWeight: 500 }}>
                        {row.op}
                      </td>
                      <td className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                        {row.request_id} / {row.trace_id}
                      </td>
                      <td className="mono" style={{ fontSize: 12 }}>{row.tenant_id}</td>
                      <td className="mono" style={{ fontSize: 12 }}>{row.returned}</td>
                      <td
                        className="mono"
                        style={{
                          fontSize: 12,
                          fontWeight: 600,
                          color: row.acl_dropped === 0 ? 'var(--success)' : 'var(--danger)',
                        }}
                      >
                        {row.acl_dropped}
                      </td>
                      <td className="mono" style={{ fontSize: 12 }}>{row.took_ms} ms</td>
                      <td>
                        <StatusBadge
                          value={row.error_code ?? row.status}
                          tone={row.status === 'ok' ? 'emerald' : 'rose'}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        )}
      </section>

      {/* Display and performance */}
      <section className="card">
        <div className="card-head" style={{ marginBottom: 12 }}>
          <div className="row" style={{ gap: 8 }}>
            <Settings size={16} strokeWidth={1.75} aria-hidden="true" />
            <h2 className="card-title">Display and performance</h2>
          </div>
        </div>

        <div className="ev-toggle-row">
          <div>
            <div className="ev-toggle-title">
              Reduced motion (pause Three.js auto-orbit, packet flow, pulsing & chart transitions)
            </div>
            <div className="ev-toggle-desc">
              Helpful for battery saver or accessibility preferences. System prefers-reduced-motion is always honoured.
            </div>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={reducedMotion}
            aria-label="Toggle reduced motion"
            className="toggle-switch"
            onClick={onToggleReducedMotion}
          />
        </div>
      </section>
    </div>
  );
};

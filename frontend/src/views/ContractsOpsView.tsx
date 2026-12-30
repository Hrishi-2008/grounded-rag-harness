import React, { useState } from 'react';
import { Activity, FileCode2, Settings, ShieldCheck } from 'lucide-react';
import { CONTRACT_CATALOG, ERROR_CODE_CATALOG, TELEMETRY_SERIES } from '../data/mockCorpus';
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

  const chartData = telemetry.length > 0
    ? telemetry
    : TELEMETRY_SERIES.map((p) => ({ label: p.label, a_ms: p.a_ms, b_ms: p.b_ms, c_ms: p.c_ms, d_ms: p.d_ms, e_ms: p.e_ms, outcome: 'BASELINE' }));
  const maxTotal = Math.max(10, ...chartData.map((p) => p.a_ms + p.b_ms + p.c_ms + p.d_ms + p.e_ms));

  return (
    <div className="page-stack">
      <div className="card">
        <div className="card-header" style={{ flexWrap: 'wrap' }}>
          <h2 className="card-title">Shared Contracts, Error Catalog & Observability</h2>
          <div className="tabs">
            <button className={`tab-btn ${tab === 'contracts' ? 'active' : ''}`} onClick={() => setTab('contracts')}>
              <FileCode2 size={12} style={{ marginRight: 4, verticalAlign: -1 }} />
              Contracts ({CONTRACT_CATALOG.length})
            </button>
            <button className={`tab-btn ${tab === 'errors' ? 'active' : ''}`} onClick={() => setTab('errors')}>
              Errors ({ERROR_CODE_CATALOG.length})
            </button>
            <button className={`tab-btn ${tab === 'telemetry' ? 'active' : ''}`} onClick={() => setTab('telemetry')}>
              <Activity size={12} style={{ marginRight: 4, verticalAlign: -1 }} />
              Telemetry
            </button>
            <button className={`tab-btn ${tab === 'audit' ? 'active' : ''}`} onClick={() => setTab('audit')}>
              <ShieldCheck size={12} style={{ marginRight: 4, verticalAlign: -1 }} />
              Audit Log ({auditLog.length})
            </button>
          </div>
        </div>

        <div className="card-body">
          {tab === 'contracts' && (
            <div className="grid-2">
              {CONTRACT_CATALOG.map((c) => (
                <div key={c.schema} className="kv-box" style={{ padding: 13 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                    <span className="mono" style={{ fontWeight: 700, color: 'var(--accent-cyan)', fontSize: 12 }}>
                      {c.schema}
                    </span>
                    <span className="badge badge-slate">
                      {c.producer} → {c.consumer}
                    </span>
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 8 }}>{c.summary}</div>
                  <ul style={{ margin: 0, paddingLeft: 16, fontSize: 11.4, color: 'var(--text-muted)' }}>
                    {c.invariants.map((inv) => (
                      <li key={inv}>{inv}</li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          )}

          {tab === 'errors' && (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Error Code</th>
                    <th>Owner</th>
                    <th>Phase</th>
                    <th>Retryable</th>
                    <th>Behavior</th>
                  </tr>
                </thead>
                <tbody>
                  {ERROR_CODE_CATALOG.map((e) => (
                    <tr key={e.code}>
                      <td className="mono" style={{ color: 'var(--rose)', fontWeight: 600 }}>{e.code}</td>
                      <td><StatusBadge value={`Component ${e.owner}`} tone="indigo" /></td>
                      <td className="mono">{e.phase}</td>
                      <td><StatusBadge value={e.retryable ? 'YES' : 'NO'} tone={e.retryable ? 'amber' : 'slate'} /></td>
                      <td>{e.meaning}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {tab === 'telemetry' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              <div className="kv-box" style={{ padding: 16 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14, flexWrap: 'wrap', gap: 8 }}>
                  <div>
                    <div style={{ fontWeight: 650, fontSize: 13 }}>Stage Latency Breakdown (ms)</div>
                    <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>Stacked prototype metrics across Components A–E</div>
                  </div>
                  <div className="chip-group">
                    <span className="badge badge-cyan">A Intake</span>
                    <span className="badge badge-indigo">B Facade</span>
                    <span className="badge badge-slate">C RRF</span>
                    <span className="badge badge-amber">D Assess</span>
                    <span className="badge badge-emerald">E Verify</span>
                  </div>
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: `repeat(${chartData.length}, 1fr)`, gap: 10, alignItems: 'end', height: 180 }}>
                  {chartData.map((pt, i) => {
                    const h = (v: number) => `${Math.max(4, (v / maxTotal) * 145)}px`;
                    return (
                      <div key={`${pt.label}-${i}`} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6 }}>
                        <div style={{ width: '100%', maxWidth: 44, display: 'flex', flexDirection: 'column-reverse', borderRadius: 5, overflow: 'hidden' }}>
                          <div style={{ height: h(pt.e_ms), background: '#146c43' }} title={`E: ${pt.e_ms}ms`} />
                          <div style={{ height: h(pt.d_ms), background: '#ef4826' }} title={`D: ${pt.d_ms}ms`} />
                          <div style={{ height: h(pt.c_ms), background: '#0f5f7a' }} title={`C: ${pt.c_ms}ms`} />
                          <div style={{ height: h(pt.b_ms), background: '#3949ab' }} title={`B: ${pt.b_ms}ms`} />
                          <div style={{ height: h(pt.a_ms), background: '#191916', opacity: 0.78 }} title={`A: ${pt.a_ms}ms`} />
                        </div>
                        <span className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>{pt.label}</span>
                      </div>
                    );
                  })}
                </div>
              </div>

              <div className="grid-3">
                <div className="kv-box">
                  <div className="kv-k">Zero-Tolerance ACL Drops</div>
                  <div style={{ fontSize: 22, fontFamily: 'var(--display)', fontWeight: 700, color: 'var(--emerald)', marginTop: 4 }}>0 alerts</div>
                  <div style={{ fontSize: 11.2, color: 'var(--text-muted)' }}>Logged on component_b.security</div>
                </div>
                <div className="kv-box">
                  <div className="kv-k">Refinement Rung 3</div>
                  <div style={{ fontSize: 22, fontFamily: 'var(--display)', fontWeight: 700, color: 'var(--amber)', marginTop: 4 }}>Unsupported</div>
                  <div style={{ fontSize: 11.2, color: 'var(--text-muted)' }}>Returns status_reason="rung_unavailable"</div>
                </div>
                <div className="kv-box">
                  <div className="kv-k">Exported Schemas (Live Disk)</div>
                  <div style={{ fontSize: 22, fontFamily: 'var(--display)', fontWeight: 700, color: 'var(--cyan)', marginTop: 4 }}>
                    {contractsInfo?.total_schema_files ?? 22} schemas
                  </div>
                  <div style={{ fontSize: 11.2, color: 'var(--text-muted)' }}>
                    {contractsInfo?.b_schema_files.length ?? 19} in contracts/schemas + {contractsInfo?.d_schema_files.length ?? 3} in D
                  </div>
                </div>
              </div>
            </div>
          )}

          {tab === 'audit' && (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Operation</th>
                    <th>Request / Trace</th>
                    <th>Tenant</th>
                    <th>Returned</th>
                    <th>ACL Dropped</th>
                    <th>Took</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {auditLog.map((row) => (
                    <tr key={row.id}>
                      <td className="mono">{row.ts}</td>
                      <td className="mono" style={{ color: 'var(--text-primary)' }}>{row.op}</td>
                      <td className="mono" style={{ fontSize: 11 }}>{row.request_id} / {row.trace_id}</td>
                      <td className="mono">{row.tenant_id}</td>
                      <td className="mono">{row.returned}</td>
                      <td className="mono" style={{ color: row.acl_dropped === 0 ? 'var(--emerald)' : 'var(--rose)' }}>
                        {row.acl_dropped}
                      </td>
                      <td className="mono">{row.took_ms} ms</td>
                      <td>
                        <StatusBadge value={row.error_code ?? row.status} tone={row.status === 'ok' ? 'emerald' : 'rose'} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      {/* Prototype Settings */}
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            <Settings size={14} color="#ef4826" />
            Prototype Display & Performance Settings
          </h2>
        </div>
        <div className="card-body">
          <div className="toggle-row">
            <div>
              <div style={{ color: 'var(--text-primary)', fontWeight: 550 }}>Reduced Motion (pause Three.js auto-orbit & packet flow)</div>
              <div style={{ fontSize: 11.2, color: 'var(--text-muted)' }}>Helpful for battery saver or accessibility preferences.</div>
            </div>
            <button
              type="button"
              className={`switch ${reducedMotion ? 'on' : ''}`}
              onClick={onToggleReducedMotion}
              aria-label="Toggle reduced motion"
            />
          </div>
        </div>
      </div>
    </div>
  );
};

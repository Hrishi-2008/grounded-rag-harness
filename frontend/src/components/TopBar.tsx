import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Bell, Check, ChevronDown, RotateCcw, Shield } from 'lucide-react';
import { AVAILABLE_PRINCIPALS, AVAILABLE_TENANTS } from '../data/mockCorpus';
import { computeScopeHash } from '../engine/simulator';
import { Swash } from './Swash';
import type { LiveTelemetryPoint } from '../api/client';
import type { IdentityContext, SearchAuditEntry } from '../types/rag';

interface TopBarProps {
  eyebrow: string;
  title: string;
  subtitle: string;
  identity: IdentityContext;
  onIdentityChange: (next: IdentityContext) => void;
  onResetAll: () => void;
  auditLog: SearchAuditEntry[];
  telemetry: LiveTelemetryPoint[];
}

export const TopBar: React.FC<TopBarProps> = ({
  eyebrow,
  title,
  subtitle,
  identity,
  onIdentityChange,
  onResetAll,
  auditLog,
  telemetry,
}) => {
  const scopeHash = useMemo(() => computeScopeHash(identity), [identity]);
  const [rolesOpen, setRolesOpen] = useState(false);
  const [bellOpen, setBellOpen] = useState(false);
  const rolesRef = useRef<HTMLDivElement>(null);
  const bellRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (rolesRef.current && !rolesRef.current.contains(e.target as Node)) {
        setRolesOpen(false);
      }
      if (bellRef.current && !bellRef.current.contains(e.target as Node)) {
        setBellOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setRolesOpen(false);
        setBellOpen(false);
      }
    };
    document.addEventListener('mousedown', onDocClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocClick);
      document.removeEventListener('keydown', onKey);
    };
  }, []);

  const togglePrincipal = (p: string) => {
    const exists = identity.principals.includes(p);
    const next = exists
      ? identity.principals.filter((x) => x !== p)
      : [...identity.principals, p];
    onIdentityChange({ ...identity, principals: next });
  };

  const hasEvents = auditLog.length > 0 || telemetry.length > 0;
  const initials = identity.user_id.slice(0, 2).toUpperCase();

  return (
    <header className="app-topbar">
      <div className="app-topbar-inner">
      <div className="tb-heading">
        <div className="tb-eyebrow mono">{eyebrow}</div>
        <h1 className="tb-title">{title}</h1>
        <Swash width={76} className="tb-swash" />
        <p className="tb-subtitle">{subtitle}</p>
      </div>

      <div className="tb-controls" role="region" aria-label="Active identity scope controls">
        <label className="tb-pill tb-tenant-pill" title="Active tenant">
          <Shield size={13} strokeWidth={1.75} aria-hidden="true" />
          <span className="sr-only">Tenant</span>
          <select
            aria-label="Tenant"
            className="tb-select"
            value={identity.tenant_id}
            onChange={(e) => onIdentityChange({ ...identity, tenant_id: e.target.value })}
          >
            {AVAILABLE_TENANTS.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>

        <div className="tb-popover-wrap" ref={rolesRef}>
          <button
            type="button"
            className="tb-pill tb-pill-btn"
            aria-expanded={rolesOpen}
            aria-haspopup="menu"
            onClick={() => setRolesOpen((o) => !o)}
          >
            <span>{identity.principals.length} roles</span>
            <ChevronDown size={13} strokeWidth={1.75} aria-hidden="true" />
          </button>
          {rolesOpen && (
            <div className="tb-popover" role="menu" aria-label="Toggle principal roles">
              <div className="tb-popover-title mono">Active principals</div>
              {AVAILABLE_PRINCIPALS.map((p) => {
                const active = identity.principals.includes(p);
                return (
                  <button
                    key={p}
                    type="button"
                    role="menuitemcheckbox"
                    aria-checked={active}
                    className={`tb-popover-item ${active ? 'is-checked' : ''}`}
                    onClick={() => togglePrincipal(p)}
                  >
                    <span className="tb-check-box" aria-hidden="true">
                      {active && <Check size={11} strokeWidth={2.5} />}
                    </span>
                    <span className="mono">{p}</span>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <span
          className="tb-pill tb-hash mono"
          title={`Permission scope hash: ${scopeHash}`}
        >
          {scopeHash.slice(0, 12)}
        </span>

        <button
          type="button"
          className="tb-icon-btn"
          onClick={onResetAll}
          title="Reset demo state"
          aria-label="Reset demo state"
        >
          <RotateCcw size={15} strokeWidth={1.75} />
        </button>

        {hasEvents && (
          <div className="tb-popover-wrap" ref={bellRef}>
            <button
              type="button"
              className="tb-icon-btn tb-bell-btn"
              aria-label={`Recent events (${auditLog.length + telemetry.length})`}
              aria-expanded={bellOpen}
              onClick={() => setBellOpen((o) => !o)}
            >
              <Bell size={15} strokeWidth={1.75} />
              <span className="tb-bell-dot" aria-hidden="true" />
            </button>
            {bellOpen && (
              <div className="tb-popover tb-bell-popover" role="region" aria-label="Recent audit and telemetry events">
                <div className="tb-popover-title mono">
                  Recent events ({auditLog.length} audit · {telemetry.length} runs)
                </div>
                <div className="tb-event-list">
                  {auditLog.slice(0, 6).map((e) => (
                    <div key={e.id} className="tb-event-row">
                      <div className="tb-event-main">
                        <span className="mono tb-event-op">{e.op.replace('b.facade.', '')}</span>
                        <span className="mono tb-event-meta">
                          {e.ts} · {e.tenant_id} · {e.took_ms}ms
                        </span>
                      </div>
                      <span className={`badge badge-${e.status === 'ok' ? 'emerald' : 'rose'}`}>
                        <span className="badge-dot" aria-hidden="true" />
                        {e.status}
                      </span>
                    </div>
                  ))}
                  {auditLog.length === 0 && (
                    <div className="tb-event-empty">No facade audit events recorded yet.</div>
                  )}
                </div>
              </div>
            )}
          </div>
        )}

        <div
          className="tb-avatar"
          title={`Signed in as ${identity.user_id} (${identity.tenant_id})`}
          aria-label={`Current principal ${identity.user_id}`}
        >
          {initials}
        </div>
      </div>
      </div>
    </header>
  );
};

import React, { useMemo } from 'react';
import { ArrowUpRight, Layers, RotateCcw } from 'lucide-react';
import { AVAILABLE_PRINCIPALS, AVAILABLE_TENANTS } from '../data/mockCorpus';
import { computeScopeHash } from '../engine/simulator';
import type { IdentityContext, NavRoute } from '../types/rag';

interface HeaderProps {
  route: NavRoute;
  onChange: (r: NavRoute) => void;
  identity: IdentityContext;
  onIdentityChange: (next: IdentityContext) => void;
  onResetAll: () => void;
  docCount: number;
}

const NAV_ITEMS: Array<{ id: NavRoute; label: string }> = [
  { id: 'overview', label: 'Topology' },
  { id: 'query', label: 'Query' },
  { id: 'ingestion', label: 'Ingestion' },
  { id: 'kb', label: 'Corpus' },
  { id: 'evidence', label: 'Evidence' },
  { id: 'ops', label: 'Contracts' },
];

export const Header: React.FC<HeaderProps> = ({
  route,
  onChange,
  identity,
  onIdentityChange,
  onResetAll,
  docCount,
}) => {
  const scopeHash = useMemo(() => computeScopeHash(identity), [identity]);

  const togglePrincipal = (p: string) => {
    const exists = identity.principals.includes(p);
    const next = exists
      ? identity.principals.filter((x) => x !== p)
      : [...identity.principals, p];
    onIdentityChange({ ...identity, principals: next });
  };

  return (
    <div className="ed-header-wrap">
      <header className="ed-header">
        <button className="ed-brand" onClick={() => onChange('overview')}>
          <span className="ed-brand-mark">
            <Layers size={16} strokeWidth={2.2} />
          </span>
          <span>
            <span className="ed-brand-name" style={{ display: 'block' }}>
              Grounded RAG
            </span>
            <span className="ed-brand-sub" style={{ display: 'block' }}>
              harness · v1.2
            </span>
          </span>
        </button>

        <nav className="ed-nav" aria-label="Primary navigation">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              className="ed-nav-link"
              aria-current={route === item.id ? 'page' : undefined}
              onClick={() => onChange(item.id)}
            >
              {item.label}
              {item.id === 'kb' && (
                <span className="mono" style={{ fontSize: 10.5, color: 'var(--ink-muted)' }}>
                  ({docCount})
                </span>
              )}
            </button>
          ))}
        </nav>

        <div className="ed-header-actions">
          <div className="ed-scope-bar" title="Active tenant & canonical principal scope">
            <select
              aria-label="Tenant"
              className="ed-scope-select"
              value={identity.tenant_id}
              onChange={(e) => onIdentityChange({ ...identity, tenant_id: e.target.value })}
            >
              {AVAILABLE_TENANTS.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
            <span style={{ color: 'var(--line)' }}>|</span>
            <select
              aria-label="Toggle principal"
              className="ed-scope-select"
              value=""
              onChange={(e) => {
                if (e.target.value) togglePrincipal(e.target.value);
              }}
            >
              <option value="">{identity.principals.length} roles</option>
              {AVAILABLE_PRINCIPALS.map((p) => (
                <option key={p} value={p}>
                  {identity.principals.includes(p) ? '✓ ' : '+ '}
                  {p}
                </option>
              ))}
            </select>
            <span className="ed-scope-hash">{scopeHash.slice(0, 12)}</span>
          </div>

          <button className="btn btn-sm btn-ghost" onClick={onResetAll} title="Reset demo state" aria-label="Reset demo state">
            <RotateCcw size={14} />
          </button>

          <button className="ed-pill-cta" onClick={() => onChange('query')}>
            Open Harness
            <ArrowUpRight size={14} />
          </button>
        </div>
      </header>
    </div>
  );
};

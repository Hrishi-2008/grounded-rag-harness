import React from 'react';
import {
  ArrowUpRight,
  Database,
  FileCode2,
  FolderUp,
  Layers,
  LayoutDashboard,
  Search,
  ShieldCheck,
} from 'lucide-react';
import type { NavRoute } from '../types/rag';

interface SidebarProps {
  route: NavRoute;
  onChange: (r: NavRoute) => void;
  docCount: number;
  connected: boolean;
  onGoHome?: (e: React.MouseEvent<HTMLAnchorElement>) => void;
  onOpenHarness?: () => void;
}

const NAV_ITEMS: Array<{ id: NavRoute; label: string; icon: React.ComponentType<{ size?: number; strokeWidth?: number }> }> = [
  { id: 'overview', label: 'Topology', icon: LayoutDashboard },
  { id: 'query', label: 'Query', icon: Search },
  { id: 'ingestion', label: 'Ingestion', icon: FolderUp },
  { id: 'kb', label: 'Corpus', icon: Database },
  { id: 'evidence', label: 'Evidence', icon: ShieldCheck },
  { id: 'ops', label: 'Contracts', icon: FileCode2 },
];

export const Sidebar: React.FC<SidebarProps> = ({
  route,
  onChange,
  docCount,
  connected,
  onGoHome,
  onOpenHarness,
}) => {
  return (
    <aside className="app-sidebar" aria-label="Workspace navigation">
      <div className="sb-top">
        <a
          href="/"
          className="sb-brand"
          onClick={(e) => {
            if (onGoHome) {
              e.preventDefault();
              onGoHome(e);
            }
          }}
          title="Back to Grounded RAG landing page"
        >
          <span className="sb-brand-mark" aria-hidden="true">
            <Layers size={18} strokeWidth={1.75} />
          </span>
          <span className="sb-brand-text">
            <span className="sb-brand-name">Grounded RAG</span>
            <span className="sb-brand-sub">harness v1.2</span>
          </span>
        </a>

        <nav className="sb-nav" aria-label="Primary sections">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
            const active = route === id;
            return (
              <button
                key={id}
                type="button"
                className={`sb-nav-item ${active ? 'is-active' : ''}`}
                aria-current={active ? 'page' : undefined}
                aria-label={label}
                title={label}
                onClick={() => onChange(id)}
              >
                <span className="sb-nav-icon" aria-hidden="true">
                  <Icon size={18} strokeWidth={1.75} />
                </span>
                <span className="sb-nav-label">{label}</span>
                {id === 'kb' && (
                  <span className="sb-nav-badge mono" aria-label={`${docCount} documents`}>
                    {docCount}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>

      <div className="sb-bottom">
        <a
          href="/app"
          className="btn-lime sb-cta"
          onClick={(e) => {
            e.preventDefault();
            if (onOpenHarness) onOpenHarness();
            else onChange('query');
          }}
        >
          <span className="sb-cta-label">Open Harness</span>
          <ArrowUpRight size={15} strokeWidth={2} aria-hidden="true" />
        </a>

        <div
          className={`sb-status ${connected ? 'is-online' : 'is-offline'}`}
          role="status"
          aria-live="polite"
        >
          <span className="sb-status-dot" aria-hidden="true" />
          <span className="sb-status-text">
            {connected ? 'LIVE BACKEND CONNECTED' : 'BACKEND OFFLINE'}
          </span>
        </div>
      </div>
    </aside>
  );
};

import React, { Suspense, lazy } from 'react';
import { ErrorBoundary } from './ErrorBoundary';
import type { IdentityContext, KBDocument } from '../types/rag';

const LazyPipelineScene3D = lazy(() =>
  import('./PipelineScene3D').then((m) => ({ default: m.PipelineScene3D }))
);

interface VectorSpace3DProps {
  docs: KBDocument[];
  identity: IdentityContext;
  reducedMotion: boolean;
}

export const VectorSpace3D: React.FC<VectorSpace3DProps> = ({ docs, identity, reducedMotion }) => {
  const visibleCount = docs
    .filter((d) => d.state === 'ACTIVE')
    .flatMap((d) => d.chunks)
    .filter(
      (c) =>
        c.tenant_id.toLowerCase() === identity.tenant_id.toLowerCase() &&
        c.access_control.some((p) => identity.principals.includes(p))
    ).length;

  const totalChunks = docs.flatMap((d) => d.chunks).length;

  return (
    <div className="vs-shell">
      <div className="ov-scene-hud-top">
        <span className="ov-hud-pill mono">
          <span className="vs-dot vs-dot-allowed" aria-hidden="true" />
          Allowed ({identity.tenant_id}): {visibleCount}/{totalChunks}
        </span>
        <span className="ov-hud-pill mono">
          <span className="vs-dot vs-dot-denied" aria-hidden="true" />
          ACL / Tenant denied (dimmed)
        </span>
      </div>
      <ErrorBoundary fallbackTitle="WebGL Vector Space unavailable">
        <Suspense
          fallback={
            <div className="ov-scene-fallback" style={{ minHeight: 350 }}>
              <div className="pulse-lime-dot" aria-hidden="true" />
              <span className="mono" style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                Loading 3D vector space…
              </span>
            </div>
          }
        >
          <div style={{ width: '100%', flex: 1, display: 'flex', minHeight: 350 }}>
            <LazyPipelineScene3D
              mode="vectors"
              selectedComponent="B"
              onSelectComponent={() => {}}
              simulationPulse={{ active: false, variant: 'happy', key: 0 }}
              docs={docs}
              identity={identity}
              reducedMotion={reducedMotion}
              height={350}
            />
          </div>
        </Suspense>
      </ErrorBoundary>
      <div className="ov-scene-hud-bottom">
        <span className="ov-hud-pill mono">Drag to orbit · Scroll to zoom</span>
        <span className="ov-hud-pill mono">bge-small-en-v1.5@v1 · 3D projection</span>
      </div>
    </div>
  );
};

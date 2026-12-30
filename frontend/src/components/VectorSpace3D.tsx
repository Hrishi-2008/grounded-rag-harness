import React from 'react';
import { PipelineScene3D } from './PipelineScene3D';
import { ErrorBoundary } from './ErrorBoundary';
import type { IdentityContext, KBDocument } from '../types/rag';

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
    <div className="canvas-shell">
      <div className="canvas-hud-top">
        <div className="hud-pill">
          <span style={{ color: '#146c43' }}>●</span> Allowed ({identity.tenant_id}): {visibleCount}/{totalChunks}
        </div>
        <div className="hud-pill">
          <span style={{ color: '#ef4826' }}>●</span> ACL / Tenant Denied dimmed
        </div>
      </div>
      <ErrorBoundary fallbackTitle="WebGL Vector Space unavailable">
        <PipelineScene3D
          mode="vectors"
          selectedComponent="B"
          onSelectComponent={() => {}}
          simulationPulse={{ active: false, variant: 'happy', key: 0 }}
          docs={docs}
          identity={identity}
          reducedMotion={reducedMotion}
          height={350}
        />
      </ErrorBoundary>
      <div className="canvas-hud-bottom">
        <div className="hud-pill">Drag to orbit · Scroll to zoom</div>
        <div className="hud-pill">bge-small-en-v1.5@v1 · 3D projection</div>
      </div>
    </div>
  );
};

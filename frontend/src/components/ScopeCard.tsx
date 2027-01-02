import React, { useMemo } from 'react';
import { Lock, ShieldCheck } from 'lucide-react';
import { computeScopeHash } from '../engine/simulator';
import type { IdentityContext } from '../types/rag';

interface ScopeCardProps {
  identity: IdentityContext;
}

export const ScopeCard: React.FC<ScopeCardProps> = ({ identity }) => {
  const scopeHash = useMemo(() => computeScopeHash(identity), [identity]);

  return (
    <section className="scope-card" aria-label="Active permission scope card">
      <div className="scope-card-top">
        <div className="scope-card-chip" aria-hidden="true">
          <Lock size={15} strokeWidth={1.75} />
        </div>
        <span className="scope-card-badge mono">ACL v{identity.acl_version}</span>
      </div>

      <div className="scope-card-hash mono" title={scopeHash}>
        {scopeHash.slice(0, 6)} •••• {scopeHash.slice(-6)}
      </div>

      <div className="scope-card-roles">
        {identity.principals.length > 0 ? (
          identity.principals.map((p) => (
            <span key={p} className="scope-role-pill mono">
              {p}
            </span>
          ))
        ) : (
          <span className="scope-role-pill mono scope-role-empty">no principals (deny-all)</span>
        )}
      </div>

      <div className="scope-card-bottom">
        <div>
          <div className="scope-card-meta-label mono">Tenant · Principal</div>
          <div className="scope-card-meta-val">
            {identity.tenant_id} · {identity.user_id}
          </div>
        </div>
        <div className="scope-card-seal" aria-hidden="true">
          <ShieldCheck size={20} strokeWidth={1.75} />
        </div>
      </div>
    </section>
  );
};

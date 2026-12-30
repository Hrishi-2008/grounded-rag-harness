import React, { useMemo, useState } from 'react';
import { Eye, EyeOff, RefreshCw, Search, Trash2 } from 'lucide-react';
import { AVAILABLE_PRINCIPALS } from '../data/mockCorpus';
import { isChunkVisible } from '../engine/simulator';
import { StatusBadge } from '../components/StatusBadge';
import { VectorSpace3D } from '../components/VectorSpace3D';
import type { DocumentState, IdentityContext, KBDocument } from '../types/rag';

interface KnowledgeBaseViewProps {
  docs: KBDocument[];
  identity: IdentityContext;
  reducedMotion: boolean;
  onUpdateDocAcl: (docId: string, version: string, nextAcl: string[]) => void;
  onChangeDocState: (docId: string, version: string, nextState: DocumentState) => void;
}

export const KnowledgeBaseView: React.FC<KnowledgeBaseViewProps> = ({
  docs,
  identity,
  reducedMotion,
  onUpdateDocAcl,
  onChangeDocState,
}) => {
  const [search, setSearch] = useState('');
  const [stateFilter, setStateFilter] = useState<'ALL' | DocumentState>('ALL');
  const [show3D, setShow3D] = useState(true);
  const [selectedKey, setSelectedKey] = useState<string>(`${docs[0]?.document_id}@${docs[0]?.document_version}`);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return docs.filter((d) => {
      if (stateFilter !== 'ALL' && d.state !== stateFilter) return false;
      if (!q) return true;
      return (
        d.title.toLowerCase().includes(q) ||
        d.document_id.toLowerCase().includes(q) ||
        d.tenant_id.toLowerCase().includes(q) ||
        d.doc_type.toLowerCase().includes(q)
      );
    });
  }, [docs, search, stateFilter]);

  const selectedDoc = docs.find((d) => `${d.document_id}@${d.document_version}` === selectedKey) ?? filtered[0] ?? null;

  const toggleDocPrincipal = (doc: KBDocument, principal: string) => {
    const exists = doc.access_control.includes(principal);
    const next = exists
      ? doc.access_control.filter((x) => x !== principal)
      : [...doc.access_control, principal];
    onUpdateDocAcl(doc.document_id, doc.document_version, next);
  };

  return (
    <div className="page-stack">
      {/* Top 3D Corpus Explorer Toggle */}
      <div className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title">Component B Corpus & 3D Embedding Projection</h2>
            <p className="card-subtitle">
              Live ACL visibility updates immediately when you change tenant, principals, or document ACLs below.
            </p>
          </div>
          <button className="btn btn-sm" onClick={() => setShow3D((v) => !v)}>
            {show3D ? <EyeOff size={13} /> : <Eye size={13} />}
            {show3D ? 'Hide 3D Space' : 'Show 3D Space'}
          </button>
        </div>
        {show3D && (
          <div className="card-body" style={{ paddingTop: 12 }}>
            <VectorSpace3D docs={docs} identity={identity} reducedMotion={reducedMotion} />
          </div>
        )}
      </div>

      {/* Filters */}
      <div className="card">
        <div className="card-body" style={{ padding: '12px 14px', display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
          <div style={{ position: 'relative', flex: '1 1 260px' }}>
            <Search size={14} style={{ position: 'absolute', left: 10, top: 10, color: 'var(--text-muted)' }} />
            <input
              className="input"
              style={{ paddingLeft: 32 }}
              placeholder="Filter by document ID, title, tenant, or doc_type…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <select
            className="select mono"
            style={{ width: 170 }}
            value={stateFilter}
            onChange={(e) => setStateFilter(e.target.value as 'ALL' | DocumentState)}
          >
            <option value="ALL">All States ({docs.length})</option>
            <option value="ACTIVE">ACTIVE</option>
            <option value="SUPERSEDED">SUPERSEDED</option>
            <option value="QUARANTINED">QUARANTINED</option>
            <option value="DELETED">DELETED</option>
          </select>
        </div>

        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Document</th>
                <th>State</th>
                <th>Trust</th>
                <th>Tenant</th>
                <th>Effective</th>
                <th>Visible?</th>
                <th>Chunks</th>
                <th>ACL Principals</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((doc) => {
                const key = `${doc.document_id}@${doc.document_version}`;
                const visible =
                  doc.state === 'ACTIVE' &&
                  isChunkVisible({ tenant_id: doc.tenant_id, access_control: doc.access_control }, identity);
                return (
                  <tr
                    key={key}
                    className={selectedDoc && `${selectedDoc.document_id}@${selectedDoc.document_version}` === key ? 'row-selected' : ''}
                    style={{ cursor: 'pointer' }}
                    onClick={() => setSelectedKey(key)}
                  >
                    <td>
                      <div style={{ fontWeight: 600, color: 'var(--text-primary)' }}>{doc.title}</div>
                      <div className="mono" style={{ fontSize: 10.8, color: 'var(--text-muted)' }}>
                        {doc.document_id} · {doc.document_version} · {doc.generation_id} · {doc.format.toUpperCase()}
                      </div>
                    </td>
                    <td><StatusBadge value={doc.state} dot /></td>
                    <td><StatusBadge value={doc.trust_level} /></td>
                    <td className="mono">{doc.tenant_id}</td>
                    <td className="mono">{doc.effective_date}</td>
                    <td>
                      <StatusBadge value={visible ? 'ALLOWED' : 'DENIED'} tone={visible ? 'emerald' : 'rose'} />
                    </td>
                    <td className="mono">{doc.chunks.length}</td>
                    <td>
                      <div className="chip-group">
                        {doc.access_control.length === 0 ? (
                          <span className="badge badge-rose">EMPTY (DENY ALL)</span>
                        ) : (
                          doc.access_control.map((g) => (
                            <span key={g} className="badge badge-slate">{g}</span>
                          ))
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Selected Document Lifecycle & ChunkOrigin Inspector */}
      {selectedDoc && (
        <div className="card">
          <div className="card-header" style={{ flexWrap: 'wrap' }}>
            <div>
              <h3 className="card-title">
                {selectedDoc.document_id}@{selectedDoc.document_version} — {selectedDoc.title}
              </h3>
              <p className="card-subtitle mono">
                {selectedDoc.source_path} · {selectedDoc.embedding_version} · {selectedDoc.representation_id}
              </p>
            </div>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              <button
                className="btn btn-sm"
                onClick={() => onChangeDocState(selectedDoc.document_id, selectedDoc.document_version, 'ACTIVE')}
                disabled={selectedDoc.state === 'ACTIVE' || selectedDoc.access_control.length === 0}
              >
                <RefreshCw size={12} />
                Set ACTIVE
              </button>
              <button
                className="btn btn-sm"
                onClick={() => onChangeDocState(selectedDoc.document_id, selectedDoc.document_version, 'SUPERSEDED')}
                disabled={selectedDoc.state === 'SUPERSEDED'}
              >
                Supersede
              </button>
              <button
                className="btn btn-sm btn-danger"
                onClick={() => onChangeDocState(selectedDoc.document_id, selectedDoc.document_version, 'DELETED')}
                disabled={selectedDoc.state === 'DELETED'}
              >
                <Trash2 size={12} />
                Mark DELETED
              </button>
            </div>
          </div>

          <div className="card-body" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div className="field">
              <div className="field-label">
                <span>Live ACL Mutation (removing all principals forces QUARANTINED / B_ACL_MISSING)</span>
              </div>
              <div className="chip-group">
                {AVAILABLE_PRINCIPALS.slice(0, 5).map((p) => (
                  <button
                    key={p}
                    className={`chip ${selectedDoc.access_control.includes(p) ? 'selected' : ''}`}
                    onClick={() => toggleDocPrincipal(selectedDoc, p)}
                  >
                    {selectedDoc.access_control.includes(p) ? '✓ ' : '+ '}
                    {p}
                  </button>
                ))}
              </div>
            </div>

            <div className="divider" />

            <div>
              <div className="kv-k" style={{ marginBottom: 8 }}>
                Stored Chunks & ChunkOrigin Segment Maps ({selectedDoc.chunks.length})
              </div>
              {selectedDoc.chunks.length === 0 ? (
                <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                  No chunks indexed (document quarantined or pending ingestion).
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {selectedDoc.chunks.map((c) => (
                    <div key={c.chunk_id} className="kv-box">
                      <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 6, marginBottom: 6 }}>
                        <span className="mono" style={{ fontWeight: 600, color: 'var(--accent-cyan)', fontSize: 11.5 }}>
                          {c.chunk_id} · {c.chunk_type} · {c.token_count} tok
                        </span>
                        <span className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
                          page-relative [{c.char_start}, {c.char_end}) · exact_digest={c.exact_digest.slice(0, 18)}…
                        </span>
                      </div>
                      <div style={{ fontSize: 12.2, color: 'var(--text-primary)', lineHeight: 1.55, marginBottom: 6 }}>
                        {c.text}
                      </div>
                      <div className="mono" style={{ fontSize: 10.5, color: 'var(--text-secondary)' }}>
                        section={c.section_path.join(' > ')} · origin=
                        {c.origin_segments.map((s) => `${s.locator.kind}:${s.locator.kind === 'html_element' ? s.locator.ref : `${s.locator.start}-${s.locator.end}`}`).join(', ')}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

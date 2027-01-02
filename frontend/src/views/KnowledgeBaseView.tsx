import React, { Suspense, lazy, useMemo, useState } from 'react';
import {
  Eye,
  EyeOff,
  FileSpreadsheet,
  FileText,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react';
import { AVAILABLE_PRINCIPALS } from '../data/mockCorpus';
import { isChunkVisible } from '../engine/simulator';
import { Illustration } from '../components/Illustration';
import { StatusBadge } from '../components/StatusBadge';
import type { DocFormat, DocumentState, IdentityContext, KBDocument } from '../types/rag';

const LazyVectorSpace3D = lazy(() =>
  import('../components/VectorSpace3D').then((m) => ({ default: m.VectorSpace3D }))
);

interface KnowledgeBaseViewProps {
  docs: KBDocument[];
  identity: IdentityContext;
  reducedMotion: boolean;
  onUpdateDocAcl: (docId: string, version: string, nextAcl: string[]) => void;
  onChangeDocState: (docId: string, version: string, nextState: DocumentState) => void;
}

function DocFormatTile({ format }: { format: DocFormat }) {
  const cls =
    format === 'pdf' ? 'ft-pdf' : format === 'docx' ? 'ft-docx' : format === 'csv' ? 'ft-csv' : 'ft-txt';
  return (
    <span className={`file-tile ${cls}`} aria-hidden="true">
      {format === 'csv' ? <FileSpreadsheet size={15} strokeWidth={1.75} /> : <FileText size={15} strokeWidth={1.75} />}
      <span className="file-tile-ext mono">{format.toUpperCase()}</span>
    </span>
  );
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
  const [selectedKey, setSelectedKey] = useState<string>(
    docs[0] ? `${docs[0].document_id}@${docs[0].document_version}` : ''
  );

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

  const selectedDoc =
    docs.find((d) => `${d.document_id}@${d.document_version}` === selectedKey) ?? filtered[0] ?? null;

  const toggleDocPrincipal = (doc: KBDocument, principal: string) => {
    const exists = doc.access_control.includes(principal);
    const next = exists
      ? doc.access_control.filter((x) => x !== principal)
      : [...doc.access_control, principal];
    onUpdateDocAcl(doc.document_id, doc.document_version, next);
  };

  return (
    <div className="kb-stack">
      {/* 3D Embedding Space Card */}
      <section className="card">
        <div className="card-head" style={{ flexWrap: 'wrap' }}>
          <div>
            <h2 className="card-title">3D embedding projection</h2>
            <p className="card-sub">
              Allowed chunks appear in lime & ink; denied chunks are dimmed in light grey.
            </p>
          </div>
          <button type="button" className="btn btn-sm" onClick={() => setShow3D((v) => !v)}>
            {show3D ? <EyeOff size={14} strokeWidth={1.75} /> : <Eye size={14} strokeWidth={1.75} />}
            {show3D ? 'Hide 3D space' : 'Show 3D space'}
          </button>
        </div>

        {show3D && (
          <Suspense
            fallback={
              <div className="ov-scene-fallback" style={{ height: 350 }}>
                <div className="pulse-lime-dot" aria-hidden="true" />
                <span className="mono" style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                  Loading 3D vector space…
                </span>
              </div>
            }
          >
            <LazyVectorSpace3D docs={docs} identity={identity} reducedMotion={reducedMotion} />
          </Suspense>
        )}
      </section>

      {/* REF-B Last files style Corpus Table */}
      <section className="card">
        <div className="kb-filter-bar">
          <div className="kb-search-wrap">
            <Search size={15} className="kb-search-icon" aria-hidden="true" />
            <input
              className="input kb-search-input"
              placeholder="Filter by document ID, title, tenant, or doc_type…"
              aria-label="Filter corpus documents"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <select
            className="select mono kb-state-select"
            aria-label="Filter by document state"
            value={stateFilter}
            onChange={(e) => setStateFilter(e.target.value as 'ALL' | DocumentState)}
          >
            <option value="ALL">All states ({docs.length})</option>
            <option value="ACTIVE">ACTIVE</option>
            <option value="SUPERSEDED">SUPERSEDED</option>
            <option value="QUARANTINED">QUARANTINED</option>
            <option value="DELETED">DELETED</option>
          </select>
        </div>

        {filtered.length === 0 ? (
          <div className="empty-state">
            <Illustration name="corpus-archive" decorative maxWidth={230} />
            <div className="empty-state-title">No matching documents</div>
            <div className="empty-state-desc">
              Adjust your search filter or state dropdown to inspect documents in the corpus.
            </div>
          </div>
        ) : (
          <div className="table-scroll">
            <table className="table">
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
                  const isSel = selectedDoc && `${selectedDoc.document_id}@${selectedDoc.document_version}` === key;
                  return (
                    <tr
                      key={key}
                      className={isSel ? 'is-selected' : ''}
                      style={{ cursor: 'pointer' }}
                      onClick={() => setSelectedKey(key)}
                    >
                      <td>
                        <div className="row" style={{ gap: 11 }}>
                          <DocFormatTile format={doc.format} />
                          <div style={{ minWidth: 0 }}>
                            <div style={{ fontWeight: 600, color: 'var(--ink)' }}>{doc.title}</div>
                            <div className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
                              {doc.document_id} · {doc.document_version} · {doc.generation_id}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td><StatusBadge value={doc.state} /></td>
                      <td><StatusBadge value={doc.trust_level} /></td>
                      <td className="mono" style={{ fontSize: 12 }}>{doc.tenant_id}</td>
                      <td className="mono" style={{ fontSize: 12, whiteSpace: 'nowrap' }}>{doc.effective_date}</td>
                      <td>
                        <StatusBadge value={visible ? 'ALLOWED' : 'DENIED'} tone={visible ? 'emerald' : 'rose'} />
                      </td>
                      <td className="mono" style={{ fontSize: 12 }}>{doc.chunks.length}</td>
                      <td>
                        <div className="row-wrap" style={{ gap: 5 }}>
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
        )}
      </section>

      {/* Selected Document Detail & Live ACL Mutation */}
      {selectedDoc && (
        <section className="card">
          <div className="card-head" style={{ flexWrap: 'wrap' }}>
            <div>
              <h3 className="card-title">
                {selectedDoc.document_id}@{selectedDoc.document_version} — {selectedDoc.title}
              </h3>
              <p className="card-sub mono">
                {selectedDoc.source_path} · {selectedDoc.embedding_version} · {selectedDoc.representation_id}
              </p>
            </div>
            <div className="row-wrap">
              <button
                type="button"
                className="btn btn-sm btn-outline"
                onClick={() => onChangeDocState(selectedDoc.document_id, selectedDoc.document_version, 'ACTIVE')}
                disabled={selectedDoc.state === 'ACTIVE' || selectedDoc.access_control.length === 0}
              >
                <RefreshCw size={12} strokeWidth={1.75} aria-hidden="true" />
                Set Active
              </button>
              <button
                type="button"
                className="btn btn-sm btn-outline"
                onClick={() => onChangeDocState(selectedDoc.document_id, selectedDoc.document_version, 'SUPERSEDED')}
                disabled={selectedDoc.state === 'SUPERSEDED'}
              >
                Supersede
              </button>
              <button
                type="button"
                className="btn btn-sm btn-danger"
                onClick={() => onChangeDocState(selectedDoc.document_id, selectedDoc.document_version, 'DELETED')}
                disabled={selectedDoc.state === 'DELETED'}
              >
                <Trash2 size={12} strokeWidth={1.75} aria-hidden="true" />
                Mark Deleted
              </button>
            </div>
          </div>

          <div className="field">
            <div className="label">
              Live ACL mutation (removing all principals forces QUARANTINED / B_ACL_MISSING)
            </div>
            <div className="row-wrap">
              {AVAILABLE_PRINCIPALS.slice(0, 5).map((p) => {
                const active = selectedDoc.access_control.includes(p);
                return (
                  <button
                    key={p}
                    type="button"
                    aria-pressed={active}
                    className={`chip ${active ? 'selected' : ''}`}
                    onClick={() => toggleDocPrincipal(selectedDoc, p)}
                  >
                    {active ? '✓ ' : '+ '}
                    {p}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="divider" />

          <div>
            <div className="mono ov-tile-k" style={{ marginBottom: 12 }}>
              Stored chunks & origin segment maps ({selectedDoc.chunks.length})
            </div>
            {selectedDoc.chunks.length === 0 ? (
              <div className="empty-state" style={{ padding: '20px 12px' }}>
                <div className="empty-state-desc">
                  No chunks indexed (document quarantined or pending ingestion).
                </div>
              </div>
            ) : (
              <div className="stack" style={{ gap: 10 }}>
                {selectedDoc.chunks.map((c) => (
                  <article key={c.chunk_id} className="tile kb-chunk-card">
                    <div className="row-wrap" style={{ justifyContent: 'space-between', marginBottom: 6 }}>
                      <span className="mono" style={{ fontWeight: 600, fontSize: 12, color: 'var(--ink)' }}>
                        {c.chunk_id} · {c.chunk_type} · {c.token_count} tok
                      </span>
                      <span className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
                        page-relative [{c.char_start}, {c.char_end}) · {c.exact_digest.slice(0, 20)}…
                      </span>
                    </div>
                    <p style={{ fontSize: 13, lineHeight: 1.6, color: 'var(--ink)', marginBottom: 6 }}>
                      {c.text}
                    </p>
                    <div className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
                      section={c.section_path.join(' > ')} · origin=
                      {c.origin_segments
                        .map((s) =>
                          `${s.locator.kind}:${
                            s.locator.kind === 'html_element'
                              ? s.locator.ref
                              : `${s.locator.start}-${s.locator.end}`
                          }`
                        )
                        .join(', ')}
                    </div>
                  </article>
                ))}
              </div>
            )}
          </div>
        </section>
      )}
    </div>
  );
};

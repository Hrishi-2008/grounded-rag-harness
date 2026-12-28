-- Vector search (cosine). Queries must ORDER BY embedding <=> $1 to use this.
CREATE INDEX chunks_embedding_hnsw ON chunks
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);

-- BM25 over header + text (ParadeDB pg_search). First column is the key.
CREATE INDEX chunks_bm25 ON chunks USING paradedb (chunk_id, context_header, text);

-- Permission filter: access_control && $groups
CREATE INDEX chunks_access_control_gin ON chunks USING gin (access_control);

-- Tenant / status / latest filter applied to every search
CREATE INDEX chunks_tenant_status_latest ON chunks (tenant_id, status, is_latest);

-- Lifecycle and lookup helpers
CREATE INDEX chunks_document_version ON chunks (document_id, document_version);
CREATE INDEX parent_chunks_document_version ON parent_chunks (document_id, document_version);
CREATE INDEX documents_tenant_state ON documents (tenant_id, state, is_latest);
CREATE INDEX embedding_cache_version ON embedding_cache (embedding_version);

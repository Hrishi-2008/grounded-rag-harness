-- 1. Re-embedding: a chunk needs a vector for the ACTIVE embedding (and the pending one while a
--    backfill runs), not necessarily for the built-in model. At least one must exist.
ALTER TABLE chunks ALTER COLUMN embedding DROP NOT NULL;
ALTER TABLE chunks ALTER COLUMN embedding_version DROP NOT NULL;
ALTER TABLE chunks ADD CONSTRAINT chunks_has_a_vector
    CHECK (embedding IS NOT NULL OR embedding_next IS NOT NULL);
-- the cache holds vectors of any model (the key contains the embedding version)
ALTER TABLE embedding_cache ALTER COLUMN embedding TYPE vector;

-- 2. Failed documents are rows too: QUARANTINED, EMBED_FAILED, INDEX_FAILED. They carry the
--    error code, a message that never contains document text, and when it happened. They have no
--    searchable chunks (search filters on ACTIVE / SUPERSEDED chunk status).
ALTER TABLE documents ADD COLUMN error_code text;
ALTER TABLE documents ADD COLUMN error_message text;
ALTER TABLE documents ADD COLUMN error_stage text;
ALTER TABLE documents ADD COLUMN error_retryable boolean;
ALTER TABLE documents ADD COLUMN failed_at timestamptz;

ALTER TABLE documents ALTER COLUMN trust_level DROP NOT NULL;
ALTER TABLE documents ALTER COLUMN doc_type DROP NOT NULL;
ALTER TABLE documents ALTER COLUMN title DROP NOT NULL;
ALTER TABLE documents ALTER COLUMN chunker_version DROP NOT NULL;

-- deny by default stays: only a failed (never searchable) row may have an empty ACL
ALTER TABLE documents DROP CONSTRAINT documents_access_control_check;
ALTER TABLE documents ADD CONSTRAINT documents_acl_required
    CHECK (state IN ('QUARANTINED', 'EMBED_FAILED', 'INDEX_FAILED')
           OR cardinality(access_control) > 0);
ALTER TABLE documents ADD CONSTRAINT documents_failure_has_error
    CHECK (state NOT IN ('QUARANTINED', 'EMBED_FAILED', 'INDEX_FAILED')
           OR (error_code IS NOT NULL AND failed_at IS NOT NULL));
CREATE INDEX documents_failed ON documents (tenant_id, failed_at DESC)
    WHERE state IN ('QUARANTINED', 'EMBED_FAILED', 'INDEX_FAILED');

-- 3. health(): counts of documents by state, without giving the facade role the documents table.
--    A view runs with its owner's rights, so b_facade sees only these counts.
CREATE VIEW document_state_counts AS
    SELECT state, count(*) AS documents FROM documents GROUP BY state;
GRANT SELECT ON document_state_counts TO b_facade;

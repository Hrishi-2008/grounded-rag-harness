-- 008 Generations and tenant-scoped keys (docs/component_b.md section 24; closes integration
-- risk register item 2 and B remediation item 1).
--
-- BEFORE: documents were keyed by (document_id, document_version). The key had no tenant, and the
-- same version reprocessed under a new ACL or policy looked like a duplicate (it compared A's
-- original-bytes content_hash).
-- AFTER: a *generation* is one indexed rendition of (tenant_id, document_id, document_version).
--   documents PRIMARY KEY (tenant_id, document_id, document_version, generation_id)
--   parent_chunks / chunks carry generation_id and reference that four-column key.
--   chunk_id and parent_id are hashes that include tenant_id and generation_id (chunker v1.0.0).
--   documents.content_hash is renamed original_content_hash (A's hash of the original bytes);
--   protected_digest (what B indexes), acl_digest, policy_digest, embedding_version,
--   representation_id (NULL until A sends a descriptor) and source_ingested_at are new.
--   A replaced generation becomes DELETED with replaced_by = the new generation_id. Search
--   serves ACTIVE/SUPERSEDED rows only, so a replaced generation is gone the moment the
--   replacement commits.
--   One live generation (ACTIVE or SUPERSEDED) and one STAGING generation per version, and one
--   latest version per (tenant, document), are enforced by partial unique indexes.
--
-- EXISTING ROWS: each gets generation_id 'legacy-' || sha256(tenant|document|version|hash), and
-- 'legacy' placeholders for the digests. Their chunk_ids are NOT rewritten (they cannot be
-- recomputed in SQL). The next ingest of the same version creates a real generation and replaces
-- the legacy one. Failed rows with no generation (QUARANTINED before M1 finished) use the
-- generation_id 'unresolved'.
--
-- ROLLBACK (manual; only safe while no version has more than one generation row):
--   DROP INDEX documents_one_live_generation, documents_one_staging_generation;
--   ALTER TABLE chunks DROP CONSTRAINT chunks_generation_fkey;
--   ALTER TABLE parent_chunks DROP CONSTRAINT parent_chunks_generation_fkey;
--   ALTER TABLE documents DROP CONSTRAINT documents_pkey;
--   ALTER TABLE documents ADD PRIMARY KEY (document_id, document_version);
--   ALTER TABLE chunks ADD FOREIGN KEY (document_id, document_version)
--       REFERENCES documents (document_id, document_version) ON DELETE CASCADE;
--   ALTER TABLE parent_chunks ADD FOREIGN KEY (document_id, document_version)
--       REFERENCES documents (document_id, document_version) ON DELETE CASCADE;
--   DROP INDEX documents_one_latest;
--   CREATE UNIQUE INDEX documents_one_latest ON documents (document_id) WHERE is_latest;
--   ALTER TABLE chunks DROP COLUMN generation_id;  ALTER TABLE parent_chunks DROP COLUMN generation_id;
--   ALTER TABLE documents RENAME COLUMN original_content_hash TO content_hash;
--   ALTER TABLE documents DROP COLUMN generation_id, DROP COLUMN protected_digest, ...;
--   DELETE FROM schema_migrations WHERE name = '008_generations.sql';
-- Chunk ids written after this migration contain tenant and generation and stay valid.

-- 1. documents: new columns, backfill, new key
ALTER TABLE documents RENAME COLUMN content_hash TO original_content_hash;
ALTER TABLE documents ADD COLUMN generation_id text;
ALTER TABLE documents ADD COLUMN protected_digest text;
ALTER TABLE documents ADD COLUMN acl_digest text;
ALTER TABLE documents ADD COLUMN policy_digest text;
ALTER TABLE documents ADD COLUMN embedding_version text;
ALTER TABLE documents ADD COLUMN representation_id text;
ALTER TABLE documents ADD COLUMN source_ingested_at timestamptz;
ALTER TABLE documents ADD COLUMN replaced_by text;

UPDATE documents SET
    generation_id = CASE
        WHEN state IN ('QUARANTINED', 'EMBED_FAILED', 'INDEX_FAILED') THEN 'unresolved'
        ELSE 'legacy-' || encode(sha256(convert_to(
            tenant_id || '|' || document_id || '|' || document_version || '|'
            || original_content_hash, 'UTF8')), 'hex') END,
    protected_digest = CASE WHEN state IN ('QUARANTINED', 'EMBED_FAILED', 'INDEX_FAILED')
        THEN NULL ELSE 'legacy' END,
    policy_digest = CASE WHEN state IN ('QUARANTINED', 'EMBED_FAILED', 'INDEX_FAILED')
        THEN NULL ELSE 'legacy' END,
    acl_digest = CASE WHEN cardinality(access_control) = 0 THEN NULL ELSE encode(sha256(
        convert_to((SELECT string_agg(g, E'\n' ORDER BY g)
                    FROM (SELECT DISTINCT unnest(documents.access_control) AS g) s), 'UTF8')), 'hex') END,
    embedding_version = (SELECT c.embedding_version FROM chunks c
        WHERE c.document_id = documents.document_id
          AND c.document_version = documents.document_version LIMIT 1),
    source_ingested_at = created_at;

ALTER TABLE documents ALTER COLUMN generation_id SET NOT NULL;
ALTER TABLE documents ADD CONSTRAINT documents_generation_digests
    CHECK (state IN ('QUARANTINED', 'EMBED_FAILED', 'INDEX_FAILED')
           OR (protected_digest IS NOT NULL AND acl_digest IS NOT NULL
               AND policy_digest IS NOT NULL AND source_ingested_at IS NOT NULL));

-- 2. children first: drop the old foreign keys, then the old key
ALTER TABLE chunks DROP CONSTRAINT chunks_document_id_document_version_fkey;
ALTER TABLE parent_chunks DROP CONSTRAINT parent_chunks_document_id_document_version_fkey;
ALTER TABLE documents DROP CONSTRAINT documents_pkey;

ALTER TABLE chunks ADD COLUMN generation_id text;
ALTER TABLE parent_chunks ADD COLUMN generation_id text;
UPDATE chunks c SET generation_id = d.generation_id FROM documents d
    WHERE d.tenant_id = c.tenant_id AND d.document_id = c.document_id
      AND d.document_version = c.document_version;
UPDATE parent_chunks p SET generation_id = d.generation_id FROM documents d
    WHERE d.tenant_id = p.tenant_id AND d.document_id = p.document_id
      AND d.document_version = p.document_version;
ALTER TABLE chunks ALTER COLUMN generation_id SET NOT NULL;
ALTER TABLE parent_chunks ALTER COLUMN generation_id SET NOT NULL;

-- tenant_id is part of every document and chunk key
ALTER TABLE documents ADD PRIMARY KEY (tenant_id, document_id, document_version, generation_id);
ALTER TABLE parent_chunks ADD CONSTRAINT parent_chunks_generation_fkey
    FOREIGN KEY (tenant_id, document_id, document_version, generation_id)
    REFERENCES documents (tenant_id, document_id, document_version, generation_id)
    ON DELETE CASCADE;
ALTER TABLE chunks ADD CONSTRAINT chunks_generation_fkey
    FOREIGN KEY (tenant_id, document_id, document_version, generation_id)
    REFERENCES documents (tenant_id, document_id, document_version, generation_id)
    ON DELETE CASCADE;

-- 3. invariants the code relies on, enforced by the database too
DROP INDEX documents_one_latest;
CREATE UNIQUE INDEX documents_one_latest ON documents (tenant_id, document_id) WHERE is_latest;
CREATE UNIQUE INDEX documents_one_live_generation
    ON documents (tenant_id, document_id, document_version)
    WHERE state IN ('ACTIVE', 'SUPERSEDED');
CREATE UNIQUE INDEX documents_one_staging_generation
    ON documents (tenant_id, document_id, document_version) WHERE state = 'STAGING';

DROP INDEX chunks_document_version;
DROP INDEX parent_chunks_document_version;
CREATE INDEX chunks_generation ON chunks (tenant_id, document_id, document_version, generation_id);
CREATE INDEX parent_chunks_generation
    ON parent_chunks (tenant_id, document_id, document_version, generation_id);

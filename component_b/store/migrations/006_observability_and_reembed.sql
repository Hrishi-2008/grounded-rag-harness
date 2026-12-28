-- Audit of every search (docs section 10 "Audit"). The ONLY place query text is stored.
-- b_facade may INSERT (it writes the row) but not read it back; b_auditor reads.
CREATE TABLE search_audit (
    audit_id        bigserial PRIMARY KEY,
    ts              timestamptz NOT NULL DEFAULT now(),
    request_id      text        NOT NULL,
    trace_id        text,
    tenant_id       text        NOT NULL,
    principals      text[]      NOT NULL,
    op              text        NOT NULL,
    query_text      text,
    filters         jsonb       NOT NULL DEFAULT '{}'::jsonb,
    k               int,
    returned_chunk_ids text[]   NOT NULL DEFAULT '{}',
    acl_dropped     int         NOT NULL DEFAULT 0,
    embedding_version text,
    status          text        NOT NULL,
    error_code      text
);
CREATE INDEX search_audit_request ON search_audit (request_id);
CREATE INDEX search_audit_ts ON search_audit (ts);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'b_auditor') THEN
        CREATE ROLE b_auditor NOLOGIN;
    END IF;
END
$$;
GRANT SELECT ON search_audit TO b_auditor;
GRANT INSERT ON search_audit TO b_facade;
GRANT USAGE ON SEQUENCE search_audit_audit_id_seq TO b_facade;

-- Blue-green re-embedding (docs 9.5): the next model's vectors live beside the current ones.
-- 768 matches bge-base; a model with another size needs its own migration.
ALTER TABLE chunks ADD COLUMN embedding_next vector(768);
ALTER TABLE chunks ADD COLUMN embedding_next_version text;

-- Small key/value config; `active_embedding_version` is flipped by scripts/reembed.py --apply.
CREATE TABLE index_config (
    key        text PRIMARY KEY,
    value      jsonb       NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT ON index_config TO b_facade;

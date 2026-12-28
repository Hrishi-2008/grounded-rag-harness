CREATE TABLE documents (
    document_id       text        NOT NULL,
    document_version  text        NOT NULL,
    tenant_id         text        NOT NULL,
    content_hash      text        NOT NULL,
    state             text        NOT NULL CHECK (state IN (
        'RECEIVED','ENRICHED','CHUNKED','EMBEDDED','STAGING','ACTIVE','SUPERSEDED',
        'DELETED','QUARANTINED','EMBED_FAILED','INDEX_FAILED')),
    is_latest         boolean     NOT NULL DEFAULT false,
    access_control    text[]      NOT NULL CHECK (cardinality(access_control) > 0),
    acl_version       int         NOT NULL DEFAULT 1,
    trust_level       text        NOT NULL CHECK (trust_level IN
        ('approved','draft','external','archived')),
    doc_type          text        NOT NULL,
    title             text        NOT NULL,
    effective_date    date,
    chunker_version   text        NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (document_id, document_version)
);

CREATE TABLE parent_chunks (
    parent_id         text PRIMARY KEY,
    document_id       text   NOT NULL,
    document_version  text   NOT NULL,
    tenant_id         text   NOT NULL,
    text              text   NOT NULL,
    section_path      text[] NOT NULL,
    page_start        int,
    page_end          int,
    FOREIGN KEY (document_id, document_version)
        REFERENCES documents (document_id, document_version) ON DELETE CASCADE
);

CREATE TABLE chunks (
    chunk_id          text PRIMARY KEY,
    parent_id         text        NOT NULL REFERENCES parent_chunks (parent_id) ON DELETE CASCADE,
    document_id       text        NOT NULL,
    document_version  text        NOT NULL,
    tenant_id         text        NOT NULL,
    text              text        NOT NULL,
    context_header    text        NOT NULL,
    chunk_type        text        NOT NULL CHECK (chunk_type IN ('text','table','list')),
    section_path      text[]      NOT NULL,
    page_start        int,
    page_end          int,
    locator           jsonb,
    char_start        int         NOT NULL,
    char_end          int         NOT NULL,
    ordinal           int         NOT NULL,
    token_count       int         NOT NULL,
    text_hash         text        NOT NULL,
    metadata          jsonb       NOT NULL,
    access_control    text[]      NOT NULL CHECK (cardinality(access_control) > 0),
    acl_version       int         NOT NULL DEFAULT 1,
    status            text        NOT NULL CHECK (status IN (
        'RECEIVED','ENRICHED','CHUNKED','EMBEDDED','STAGING','ACTIVE','SUPERSEDED',
        'DELETED','QUARANTINED','EMBED_FAILED','INDEX_FAILED')),
    is_latest         boolean     NOT NULL DEFAULT false,
    embedding         vector(384) NOT NULL,
    embedding_version text        NOT NULL,
    chunker_version   text        NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (document_id, document_version)
        REFERENCES documents (document_id, document_version) ON DELETE CASCADE
);

CREATE TABLE embedding_cache (
    cache_key         text PRIMARY KEY,
    embedding_version text        NOT NULL,
    embedding         vector(384) NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now()
);

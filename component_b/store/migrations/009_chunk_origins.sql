-- 009 ChunkOrigin source maps (docs/component_b.md section 25; integration risk register item 3,
-- B remediation item 2).
--
-- chunk_origins holds one component-b.chunk-origin.v1 record per chunk, written in the same
-- transaction as the chunk and removed with it (ON DELETE CASCADE).
-- Table chunks no longer carry the placeholder offsets 0,0: char_start/char_end are NULL.
--
-- EXISTING ROWS get no origin (it cannot be derived in SQL): get_origins omits them until the
-- document is ingested again. chunker-1.1.0 makes that a new generation, not a duplicate.
--
-- ROLLBACK (manual):
--   DROP TABLE chunk_origins;
--   ALTER TABLE chunks DROP CONSTRAINT chunks_offsets_together;
--   UPDATE chunks SET char_start = 0, char_end = 0 WHERE char_start IS NULL;
--   ALTER TABLE chunks ALTER COLUMN char_start SET NOT NULL, ALTER COLUMN char_end SET NOT NULL;
--   DELETE FROM schema_migrations WHERE name = '009_chunk_origins.sql';
--   (and run the previous code: it expects offsets on every chunk)

CREATE TABLE chunk_origins (
    chunk_id       text PRIMARY KEY REFERENCES chunks (chunk_id) ON DELETE CASCADE,
    schema_version text  NOT NULL,
    exact_digest   text  NOT NULL,
    origin         jsonb NOT NULL
);
GRANT SELECT ON chunk_origins TO b_facade;

ALTER TABLE chunks ALTER COLUMN char_start DROP NOT NULL, ALTER COLUMN char_end DROP NOT NULL;
UPDATE chunks SET char_start = NULL, char_end = NULL WHERE chunk_type = 'table';
ALTER TABLE chunks ADD CONSTRAINT chunks_offsets_together
    CHECK ((char_start IS NULL) = (char_end IS NULL));

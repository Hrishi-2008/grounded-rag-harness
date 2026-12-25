-- Read-only role for the search facade (docs section 10, layer 4). It can SELECT from the two
-- tables the facade reads and nothing else: no INSERT/UPDATE/DELETE, no access to documents
-- or embedding_cache. Give a login role membership, e.g.
--   CREATE ROLE b_facade_login LOGIN PASSWORD '...' IN ROLE b_facade;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'b_facade') THEN
        CREATE ROLE b_facade NOLOGIN;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO b_facade;
GRANT SELECT ON chunks, parent_chunks TO b_facade;

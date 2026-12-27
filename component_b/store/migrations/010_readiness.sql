-- The facade's readiness check (facade/readiness.py) compares the applied migrations with the
-- ones in the package, so the facade role must be able to read the list.
GRANT SELECT ON schema_migrations TO b_facade;

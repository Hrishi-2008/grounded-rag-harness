# CLAUDE.md

## Project summary

Grounded RAG Harness: "Deterministic first. Harness-controlled execution. Evidence-first verification."
This branch builds **Component B** (metadata, chunking, embeddings, indexing, search facade). It turns
clean documents from Component A into a searchable, versioned, permission-aware knowledge base in
Postgres (pgvector + BM25) that Component C queries. The full design is in `docs/component_b.md`; read it
before changing anything.

Layout: `component_b/{adapters,contracts,metadata,chunker,embedder,store,lifecycle,facade}`, `eval/`, tests in `tests/component_b/`
(fixtures in `tests/component_b/fixtures/component_a/`, copies of A's records plus manifests), exported JSON Schemas in `contracts/schemas/`, helper scripts in `scripts/`.

## Commands

Python 3.11, managed with `uv`. On Windows without `make`, use `./scripts/dev.ps1 <task>`.

- Install: `make install` (or `./scripts/dev.ps1 install`)
- Lint: `make lint` (ruff check + ruff format --check)
- Test: `make test` (pytest)
- Re-export JSON Schemas after changing a contract: `make schemas` (a test fails if they are stale)
- Regenerate fixtures: `make fixtures`
- Retrieval eval (chunk sizes 128/256/384, needs Docker): `make eval`. Model-upgrade dry run: `python scripts/reembed.py --help`. Component README: `component_b/README.md`.
- Database: `docker compose up -d --wait` then `python -m component_b.store.migrate` (DSN from `B_DATABASE_URL`, default localhost:5433). Store tests start their own container via testcontainers and skip if Docker is unavailable.

## Rules

- B's input is A's NormalizedDocument via component_b/adapters/component_a.py; never redefine A's schema. Never edit `component_a/` (it also stays out of ruff).
- **No LLM calls in Component B, ever.** The embedding model is the only ML in B. Document type, trust
  level, permissions and chunk boundaries are decided by deterministic rules.
- **Permission filters must never be optional.** Every search goes through the facade with a trusted
  `SearchContext`; tenant, ACL, status and embedding-version filters are always applied inside the SQL
  and re-checked in code. No parameter, flag or filter may turn them off or widen access. Missing ACL on
  ingestion means quarantine (deny by default).
- Same input + same config = same chunks, same IDs. Keep modules as typed, independently testable functions.
- **Git: never add `Co-Authored-By` or any Claude/AI attribution lines to commit messages.**

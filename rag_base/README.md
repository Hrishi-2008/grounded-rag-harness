# Base application composition

Run the offline demonstration from the repository root using the Python
environment for this project.

```powershell
python -m rag_base.demo
python -m pytest tests/integration -q
```

The demo runs C retrieval, D's eight-stage assessment, the D support-map
handoff and E's controller, verification and persisted response. It uses one
synthetic B record and a narrowly scoped, deterministic support verifier.
It does not connect to PostgreSQL, load an embedding model or make model calls.
The temporary response database is removed when the demo exits.

## Connecting a deployment

Use `BaseHarness.from_facade` with the real `component_b.facade` module.
Ingest A deliveries through B's existing ingestion process first. Configure B's
database and embedding model as described by B's deployment instructions.
The application supplies the following dependencies.

* A trusted E `Resolver` that resolves current B revisions and returns
  `Source` records. `component_e.b_registry.RevisionLookupAdapter` supports
  B's `lookup_by_revision` with application-provided revision and grant
  resolvers. Its chunk lookup must be unambiguous for the caller.
* A D source registry keyed by document ID and version, containing the
  applicable authority and date information.
* A query planner returning D `QueryAspect` records. Supported requirements
  need explicit entity/required terms for E's support map.
* A calibrated D support verifier and E relevance and judgment functions.
  The demo's exact-match verifier is only suitable for its single fixture.
* An E `Store` using the same source resolver and policy as the harness.

Construct `ComponentDAssessor(lookup=..., registry=..., plan=...,
verifier=...)`, then pass it with the store, facade, judge and relevance
functions to `BaseHarness.from_facade`. Invoke `harness.run(identity,
request)`. Read a verified or partial response through `store.committed`.
Supply identity and request objects from the application's trusted boundary.
For a production deployment, apply E's production runtime and policy
requirements as well. This composition does not provision external services.

The bridge requires matching chunk text, representation and source bindings.
It refuses to produce a sufficient sidecar when required metadata is missing.
Chunk-relative citation offsets come from D's context trace. Multi-span
compression and ambiguous chunk IDs may require a richer contract before
they can be published.

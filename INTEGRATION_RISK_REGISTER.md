# Integration risk register

All items are open. Rank reflects potential harm first, then likelihood at the audited tips. Confirmed means a static incompatibility or probe result, never a claim of a production incident. High and medium are qualitative forecasts. P0 gates integration, P1 gates release. The [blueprint](MASTER_INTEGRATION_BLUEPRINT.md) pins branches and defines system tests. Each owner report names the implementation and tests.

Rank | Gate | Severity | Likelihood | Affected | Accountable | Evidence and risk | Mitigation | Closure evidence
---|---|---|---|---|---|---|---|---
1 | P0 | Critical | High | A B C D E | Platform lead | c_retrieval/http_app.py and component_e/runtime.py require trusted identity and leases | strip inbound identity headers, authenticate, bind scoped snapshots | forged headers and revoked users cannot read, generate or replay
2 | P0 | Critical | High | A B C E | B | component_b/store/writer.py:55–76 can treat reprocessing as duplicate | validate tenant, generation and grants before activation | same bytes under new policy never serve old content
3 | P0 | Critical | High | B C D E | B | component_b/chunker/chunker.py:526–551 zero table offsets and grouped lineage | supply exact source maps | repeated cells, continuations and split text resolve uniquely or refuse
4 | P0 | Critical | High | A B | A | component_a/app/ingestion/version_tracker.py:77–88 version reuse | bind protected representation and policy to release | duplicate and reprocessing fixtures distinguish generations
5 | P0 | High | Confirmed | B C | C | c_retrieval/adapters/b_adapter.py:44–84 disagrees with facade signatures | implement scoped calls and embedding revision | real keyword, vector and hydration succeed with denied controls
6 | P0 | High | Confirmed | B C D | C | b_adapter.py:177–238 loses nested access and location in probe | explicit projection with missing-field checks | nested fixture and real records preserve all coordinates and scope
7 | P0 | High | Confirmed | C D E | D | component_d/integration_contract.py:13–31 rejects C and adapters.py drops fields | version strict reader and preserve origins | PDF and TXT probes round-trip and invalid pages fail
8 | P0 | High | Confirmed | D E | D | component_e/assessment.py:13–83 requires proof beyond D envelope | emit requirement map with authority and completeness | real supported case succeeds, missing or stale proof refused
9 | P0 | High | High | D E | E | component_e/sources.py and assessment.py require exact binding | validate D wire and convert offsets against registry | altered span, attempt or question fails before disclosure
10 | P0 | High | High | All | Platform lead | component_e/service.py and runtime.py require injected production stack | provide authenticated bootstrap and readiness gates | production HTTP runs across real components with no synthetic fallback
11 | P0 | High | Confirmed | All | Project lead | C unrelated root, divergent README.md, .gitignore, tests/conftest.py | approve attribution-preserving import and isolate fixtures | reviewed inventory, correct root rules, complete test collection
12 | P0 | High | High | B D E | Platform lead | component_d/pipeline.py:51–75 optional registry and verifier | provision trusted sources and calibrated verifier | withdrawn authority or missing verifier cannot establish support
13 | P0 | High | Confirmed | C E | E | c_retrieval/config.py vs E query bounds | enforce common limit at admission | 2000 and 2001 boundary tests agree
14 | P1 | High | High | All | Project lead | A Python range, B uv.lock and E optional.lock diverge | isolate images or solve validated combined lock | clean installation and production import/model probes pass
15 | P1 | High | High | B C D E | E | component_e/retrieval.py returns status alone on noncompletion | retain safe retry cause and enforce run budget | timeout, exhaustion and empty produce distinct bounded actions
16 | P1 | High | Medium | A B | B | component_b/a_schema.py modifies import path | consume A schema artifact without scanner imports | wheel imports correctly outside checkout with competing app package
17 | P1 | High | Medium | E | E | component_e/store.py and publication.py separate durable state from external delivery | test interruptions and lease renewal | restart cannot release stale or duplicate output
18 | P1 | High | Medium | All | Project lead | component-e.yml and isolated suites do not prove full execution | run integrated trace and quality suite | redacted evidence covers all 15 test categories and agreed budgets

The platform role is proposed. The project lead must appoint its owner before phase 2. Close each item against a specific build with test evidence and reviewer sign-off.

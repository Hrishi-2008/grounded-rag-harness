# Component E · Execution and publication

**Owner handoff** · E maintainer · [Component-E at a2425d6](https://github.com/epoch-nexus/grounded-rag-harness/tree/a2425d6d3df1ad1c27631f36ed4e8d88e1633d63/component_e/)  
**Scope** · Read-only review of the remote tip. No changes applied. P0 blocks integration, P1 blocks release, P2 improves maintenance.

## Current interface and neighbors

Remote Component-E is ahead of the cached local Component-E. Its tree matches the inspected feature checkout. E admits requests, persists runs in SQLite, invokes retrieval and assessment, gates generation, checks grounding and releases committed output. The HTTP production handler requires injected dependencies. Demonstration paths and the MockKB test do not establish a live deployment.

E ↔ C and E ↔ D. Platform supplies identity, registry and authorization lease. A and B supply source facts indirectly.

## Work owned by E

1. **P0 · Connect the actual request path.** Supply a documented factory interface for platform injection. Require verified identity, scoped lease, C with B backend, D assessor and registry, policy, provider, semantic judge, rails and sink. Refuse missing production dependencies. Preserve the original question, run ID and one-based attempt. Enforce C’s 2,000-character ceiling before dispatch or agree on a new common limit.
2. **P0 · Validate D support at the boundary.** Strictly decode a full envelope and proposed sidecar before MappedAssessor. Convert arrays to immutable sets only after checking duplicates. Bind run, attempt, exact question, assessment revision, authority, completeness and citation equality. Reject unknown versions, missing maps, conditional status, unresolved conflicts and stale contexts. Keep the existing fail-closed behavior.
3. **P0 · Resolve source coordinates.** Translate B split children through the authenticated registry. Verify exact protected text, digest, representation, block/row origin, expiry and grant revision. Convert page offsets into chunk-relative Unicode spans with exclusive end. Reject ambiguous rows. Recheck authorization before external disclosure, publication and replay. Require a policy snapshot.
4. **P1 · Preserve failures.** Carry redacted C error code and retryability alongside noncompleted references. Bound refinement to three retrieval attempts and one targeted repair within the run deadline. Keep transient failure distinct from absence. Trace run/attempt/assessment IDs without prompts. Test unavailable scanners, semantic model, provider and sink.
5. **P2 · Align runtime manifests** with direct ONNX and tokenizer imports. Document deployment injection and separate demo commands.

## Change surface and evidence

Paths refer to this snapshot. Proposed files are marked new. Regenerate derived artifacts only after contract approval.

- component_e/retrieval.py:10–62, assessment.py:13–101, controller.py, contracts.py and grounding.py.
- component_e/ingestion.py, sources.py:84–167, controls.py, runtime.py:76–218, service.py, publication.py and store.py.
- component_e/{rails,entailment,gateway,telemetry}.py, optional.in, optional.lock, Dockerfile.runtime, SOURCE_COMPATIBILITY.md. Proposed component_e/support_wire.py. Tests under component_e/tests/test_{retrieval,production,delivery,grounding,store,rails}.py.

## Prerequisites and compatibility

Agree on C’s limits, then adopt D’s support schema and B’s mapping. Keep v1 refusals for absent sidecars. No overlapping component_e source paths. Coordinate the scoped workflow with the lead. Keep SQLite core and Python ≥3.11 separate from optional model dependencies until a combined lock passes. The Docker 3.12 image cannot host A under A’s current constraint.

## Tests to add or extend

- Replace MockKB only in a new integration suite using real B/C/D and the platform factory. Exercise authenticated HTTP success, unauthorized access, oversized input, missing support map and provider denial.
- Test stale ACL after retrieval, replay under changed policy, simultaneous duplicate submissions, interrupted publication, and two tenants sharing source IDs. Assert no uncommitted response escapes.
- Verify split Unicode paragraphs and continued tables against original cells. Exercise dependency startup checks and export safe traces across failure paths.

## Acceptance decision

One authorized request produces a committed answer bound to exact approved spans. Negative cases refuse or return a safe error with no protected output. Replay never bypasses revocation.

**Outside this assignment** — D must establish support. C implements B calls. B owns offset generation. Platform owns mounting, authentication, grant issuance and trusted backend provisioning.

See the [master blueprint](../MASTER_INTEGRATION_BLUEPRINT.md) for the field matrix and [risk register](../INTEGRATION_RISK_REGISTER.md) for release gates. Reported checks in existing READMEs are historical. Only the probes explicitly listed in the blueprint were performed here.

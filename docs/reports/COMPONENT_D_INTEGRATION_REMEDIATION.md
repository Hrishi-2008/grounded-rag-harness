# Component D · Evidence assessment

**Owner handoff** · D maintainer and project lead (per requester) · [Component-D at 60ce350](https://github.com/epoch-nexus/grounded-rag-harness/tree/60ce350ec91869349a09cd9248ad4421a53f726c/component_d/)  
**Scope** · Read-only review of the remote tip. No changes applied. P0 blocks integration, P1 blocks release, P2 improves maintenance.

## Current interface and neighbors

The branch adds component_d to main in one commit. pipeline.assess accepts EvidenceInput with optional source_registry, support_verifier, as_of, authority policy, requirements and limits. Eight stages validate, rerank, select, establish authority, detect conflicts, evaluate coverage, assemble context and package evidence. Processing success and evidence sufficiency are independent. A proposed strict wire snapshot and a looser adapter coexist. Neither safely transports current C locations.

C supplies retrieval data through E. E ↔ D carries assessment requests, decisions and gaps. Registry and verifier providers are injected.

## Work owned by D

1. **P0 · Replace the outdated C reader.** Keep extra-field rejection. Add a versioned reader for C’s actual block_id and location, nullable physical page and validated kind-specific coordinates. Reject zero physical pages, booleans and inconsistent anchors. Carry them through CandidateChunk, selection and CitationRef or a keyed origin record. Route dictionary input through the same validation. The current strict path rejects both probes and the loose path discards anchors.
2. **P0 · Produce requirement-level support.** Attach the proposed SupportMap from the blueprint to a full AssessmentEnvelope via a trusted channel. Join original run, attempt, question, immutable assessment ID and approved registry generation. For each supported key emit exact evidence intervals, terms, dependencies, authority and completeness. Require independent support and current permission scope. Do not derive authority from rank or invent spans from citation IDs. Withhold support when proof is absent.
3. **P0 · Define decision handling.** Reject incomplete or mismatched attempts. Keep processing errors separate from insufficient and conditionally_sufficient. Return structured missing information for refinement. Reject conflicting metadata across attempts and incomplete context for high-risk claims. DecisionProjection alone cannot authorize release.
4. **P1 · Bound execution.** Limit per-stage retries to E’s remaining allowance, isolate assessment caches by identity and revision, log run/attempt/stage/reason without text. Test missing registry, stale authority, verifier failure and timeout. Declare Python ≥3.11 and Pydantic v2 dependencies with optional provider extras.
5. **P2 · Retire legacy conversions** after recording migration usage and reconciling the compatibility matrix with current fixtures.

## Change surface and evidence

Paths refer to this snapshot. Proposed files are marked new. Regenerate derived artifacts only after contract approval.

- component_d/integration_contract.py:13–81, adapters.py:123–191,255–337 and contracts.py:73–150. Update export_contract_schemas.py and schemas/ together with COMPONENT_INTEGRATION_CONTRACT.md and CONTRACT_COMPATIBILITY_MATRIX.md.
- component_d/pipeline.py:51–75, stages/stage1_validation.py near 380, config.py and optimization/runtime.py. Review stage 6–8 outputs before deriving support.
- Proposed component_d/support_map.py and component_d/pyproject.toml. Extend component_d/tests/test_integration_contract_v1.py, test_integration.py, test_stage1_validation.py and test_stage8_packaging.py.

## Prerequisites and compatibility

C freezes results first. B and the platform expose trusted origin and authority. D owns assessment and support wire formats, E adopts them next. Keep v1 envelope unchanged with a separately versioned sidecar. No direct textual overlap under component_d. The C history risk and missing dependency manifest remain before assembly.

## Tests to add or extend

- Round-trip C PDF and TXT fixtures and reject malformed locations. Preserve ordered retrieval provenance and exact versions through stage 8. Include empty, error, exhausted and repeated attempts.
- Test conflicting dates, withdrawn permissions, missing registry, partial context and unverifiable claims. Require stable results at a fixed as_of.
- Serialize a real supported decision into E. Substitute another tenant, revision, attempt, citation or requirement and verify rejection. Compare full envelope with projection-only input.

## Acceptance decision

Both C fixtures survive without loss. One genuine decision reaches E with complete proof and every negative case blocks publication. Maintain explicit support for old valid PDF snapshots while migrating.

**Outside this assignment** — C owns retrieval wire examples. B owns stored coordinates. E owns final acceptance, retries and publication. Lead-level history decisions are separate from the D implementation.

See the [master blueprint](../MASTER_INTEGRATION_BLUEPRINT.md) for the field matrix and [risk register](../INTEGRATION_RISK_REGISTER.md) for release gates. Reported checks in existing READMEs are historical. Only the probes explicitly listed in the blueprint were performed here.

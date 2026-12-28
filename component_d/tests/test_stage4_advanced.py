from dataclasses import replace
from datetime import date

import pytest
from pydantic import ValidationError

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, EvidenceStatus, ProcessingStatus
from component_d.pipeline import assess
from component_d.stages.evidence_models import RankedEvidence, SourceRecord, SupportJudgment
from component_d.stages.stage1_validation import raw_content_fingerprint
from component_d.stages.stage3_selection import reserve_authority_candidates
from component_d.stages.stage4_authority import AuthorityPolicy, assess_authority
from component_d.stages.stage5_conflicts import analyze_evidence


def ranked(text="Employees receive 10 days.", doc="d", version="v1", cid="c", **kwargs):
    c = CandidateChunk(document_id=doc, document_version=version, chunk_id=cid, text=text, **kwargs)
    return RankedEvidence(chunk=c, relevance=.9, reranker_score=.9, upstream_score=.9)


def record(version="v1", **kw):
    return SourceRecord(document_id="d", document_version=version, authority_level="primary", **kw)


def registry(*records):
    return {(r.document_id, r.document_version): r for r in records}


def supported(a, c):
    return SupportJudgment(status="supported", confidence=1, quote=c.text)


def test_registry_and_domain_policy_never_invent_authority():
    item = ranked(metadata={"authority_level": "primary"})
    unknown = SourceRecord(document_id="d", document_version="v1", authority_level="unknown", source_category="research")
    policy = AuthorityPolicy("research-v1", {"primary": 1, "secondary": 2}, domain="research",
                             category_levels={"research": "primary"})
    assert assess_authority([item])[0].level == "unknown"
    assert assess_authority([item], registry=registry(unknown))[0].level == "unknown"
    result = assess_authority([item], registry=registry(unknown), policy=policy)[0]
    assert result.level == "primary" and result.provenance_state == "registered"
    assert result.source_details["policy_domain"] == "research"
    other = AuthorityPolicy("other", {"primary": 1, "secondary": 2}, category_levels={"research": "secondary"})
    assert assess_authority([item], registry=registry(unknown), policy=other)[0].level == "secondary"
    with pytest.raises(ValueError):
        AuthorityPolicy("bad", {"primary": 1}, category_levels={"research": "invented"})


def test_missing_declared_invalid_and_registered_states():
    assert assess_authority([ranked()])[0].provenance_state == "missing"
    declared = ranked(provenance={"authority_level": "primary", "published_on": "bad"})
    result = assess_authority([declared])[0]
    assert result.provenance_state == "invalid" and result.level == "unknown"
    assert "invalid_declared_timestamp:published_on" in result.authority_warnings
    assert assess_authority([ranked(provenance={"source_reference": "fixture:source"})])[0].provenance_state == "declared"
    bad = ranked(parent_id="p", provenance={"parent_id": "other", "authority_level": 42})
    result = assess_authority([bad], registry=registry(record()))[0]
    assert result.provenance_state == "invalid" and result.identity_mismatch
    assert "invalid_authority_declaration" in result.authority_warnings


@pytest.mark.parametrize("field,value", [("published_on", "2024-02-30"), ("modified_on", 123),
    ("effective_from", "2024-1-1"), ("retrieved_at", "2024-01-01T12:00:00"),
    ("retrieved_at", "bad"), ("expires_on", "yesterday")])
def test_invalid_registry_timestamps_rejected(field, value):
    with pytest.raises(ValidationError):
        record(**{field: value})


def test_historical_current_and_supersession_are_date_specific():
    old = record(published_on="2020-01-01", effective_from="2020-01-01", superseded_by="v2",
                 superseded_on="2025-01-01", modified_on="2021-01-01", retrieved_at="2026-01-01T12:00:00Z")
    new = record("v2", effective_from="2025-01-01", published_on="2024-12-01")
    policy = AuthorityPolicy("age", {"primary": 1}, max_age_days=30)
    refs = registry(old, new)
    assert assess_authority([ranked()], registry=refs, policy=policy, as_of=date(2024, 1, 1),
                            temporal_mode="historical")[0].recency == "current"
    assert assess_authority([ranked()], registry=refs, policy=policy, as_of=date(2024, 1, 1),
                            temporal_mode="current")[0].recency == "stale"
    assert assess_authority([ranked()], registry=refs, as_of=date(2025, 1, 1),
                            temporal_mode="current")[0].recency == "superseded"
    assert assess_authority([ranked(version="v2")], registry=refs, as_of=date(2024, 1, 1),
                            temporal_mode="historical")[0].recency == "not_yet_effective"
    undated = record(effective_from="2020-01-01", superseded_by="v2")
    result = assess_authority([ranked()], registry=registry(undated), as_of=date(2024, 1, 1),
                              temporal_mode="historical")[0]
    assert result.recency == "unknown" and "supersession_date_missing" in result.authority_warnings


def test_late_publication_does_not_invent_historical_invalidity():
    r = record(effective_from="2020-01-01", published_on="2022-01-01", modified_on="2023-01-01")
    result = assess_authority([ranked()], registry=registry(r), as_of=date(2021, 1, 1),
                              temporal_mode="historical")[0]
    assert result.recency == "current"
    assert "published_after_historical_date" in result.authority_warnings
    assert "modified_after_historical_date" in result.authority_warnings


def test_content_reference_match_mismatch_and_unverified():
    item = ranked()
    digest = raw_content_fingerprint(item.chunk.text)
    r = record(chunk_fingerprints={"c": digest}, document_fingerprint="a" * 64)
    matched = assess_authority([item], registry=registry(r))[0]
    assert matched.content_verification == "matched"
    assert matched.source_details["document_fingerprint"] == "a" * 64
    changed = ranked(text="Employees receive 12 days.")
    assert assess_authority([changed], registry=registry(r))[0].content_verification == "mismatch"
    declared = ranked(provenance={"raw_content_fingerprint": digest})
    assert assess_authority([declared])[0].content_verification == "unverified"
    assert assess_authority([ranked(version="v2")], registry=registry(r))[0].content_verification == "not_provided"
    with pytest.raises(ValidationError):
        record(chunk_fingerprints={"c": "not-a-hash"})


def test_mismatched_content_blocks_sufficiency_and_preserves_trace():
    item = ranked(text="Employees receive 12 days.", provenance={"source_reference": "fixture:policy"})
    r = record(chunk_fingerprints={"c": raw_content_fingerprint("Employees receive 10 days.")},
               source_reference="fixture:policy", effective_from="2020-01-01")
    result = assess(
        EvidenceInput(request_id="r", original_query="days", candidates=(item.chunk,)),
        source_registry=registry(r), support_verifier=supported, relevance_scorer=lambda *_: 1)
    assert result.processing_status is ProcessingStatus.OK
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert "provenance_integrity_failure" in result.decision_details["hard_gate_failures"]
    trace = result.provenance_summary["sources"][0]
    assert trace["content_verification"] == "mismatch"
    assert trace["source_provenance"]["source_reference"] == "fixture:policy"
    assert trace["source_details"]["source_reference"] == "fixture:policy"
    assert result.citations[0].document_version == "v1"


def test_invalid_parent_or_timestamp_declaration_is_not_verified_by_registration():
    item = ranked(parent_id="p", provenance={"parent_id": "other", "retrieved_at": "yesterday"})
    result = assess(EvidenceInput(request_id="r", original_query="days", candidates=(item.chunk,)),
        source_registry=registry(record()), authority_policy=AuthorityPolicy("fixture", {"primary": 1}),
        support_verifier=supported, relevance_scorer=lambda *_: 1)
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert "provenance_integrity_failure" in result.decision_details["hard_gate_failures"]
    source = result.provenance_summary["sources"][0]
    assert source["provenance_state"] == "invalid"
    assert "invalid_declared_timestamp:retrieved_at" in source["warnings"]


def test_current_requires_reference_date_and_known_validity():
    item = ranked()
    request = EvidenceInput(request_id="r", original_query="days", candidates=(item.chunk,))
    refs = registry(record(effective_from="2020-01-01"))
    options = dict(source_registry=refs, support_verifier=supported, relevance_scorer=lambda *_: 1,
                   authority_policy=AuthorityPolicy("fixture", {"primary": 1}))
    missing = assess(request, temporal_mode="current", **options)
    assert missing.evidence_status is EvidenceStatus.INSUFFICIENT
    assert "temporal_reference_missing" in missing.decision_details["incomplete_reasons"]
    valid = assess(request, temporal_mode="current", as_of=date(2024, 1, 1), **options)
    assert valid.evidence_status is EvidenceStatus.SUFFICIENT
    unknown = assess(request, temporal_mode="current", as_of=date(2024, 1, 1),
        **{**options, "source_registry": registry(record(published_on="2023-01-01"))})
    assert unknown.evidence_status is EvidenceStatus.INSUFFICIENT


def test_superseded_versions_remain_traceable_and_temporally_separate():
    old, new = ranked(), ranked(text="Employees receive 12 days.", version="v2")
    refs = registry(record(effective_from="2020-01-01", superseded_by="v2", superseded_on="2025-01-01"),
                    record("v2", effective_from="2025-01-01"))
    report = analyze_evidence([old, new], registry=refs)
    assert len(report.conflicts) == 1
    assert report.conflicts[0].temporal_status == "different_periods" and not report.conflicts[0].material
    request = EvidenceInput(request_id="r", original_query="days", candidates=(old.chunk, new.chunk))
    result = assess(request, source_registry=refs, as_of=date(2024, 1, 1), temporal_mode="historical",
                    support_verifier=supported, relevance_scorer=lambda *_: 1,
                    authority_policy=AuthorityPolicy("fixture", {"primary": 1}))
    assert result.evidence_status is EvidenceStatus.SUFFICIENT
    assert {s["document_version"] for s in result.provenance_summary["sources"]} == {"v1", "v2"}


def test_required_content_match_and_policy_determinism():
    item = ranked()
    request = EvidenceInput(request_id="r", original_query="days", candidates=(item.chunk,))
    cfg = replace(ComponentDConfig(), require_content_match=True)
    options = dict(support_verifier=supported, relevance_scorer=lambda *_: 1,
                   authority_policy=AuthorityPolicy("fixture", {"primary": 1}))
    assert assess(request, cfg, source_registry=registry(record()), **options).evidence_status is EvidenceStatus.INSUFFICIENT
    refs = registry(record(chunk_fingerprints={"c": raw_content_fingerprint(item.chunk.text)}))
    a, b = assess(request, cfg, source_registry=refs, **options), assess(request, cfg, source_registry=refs, **options)
    assert a.evidence_status is EvidenceStatus.SUFFICIENT
    assert a.provenance_summary == b.provenance_summary


def test_stage3_reserve_uses_same_category_policy():
    base, extra = ranked(doc="base"), ranked(doc="d")
    r = SourceRecord(document_id="d", document_version="v1", authority_level="unknown", source_category="standard")
    policy = AuthorityPolicy("standards", {"primary": 1}, category_levels={"standard": "primary"})
    selected = reserve_authority_candidates([base], [base, extra], registry(r), policy.ranking,
                                          ComponentDConfig(), policy.category_levels)
    assert selected == (base, extra)
    assert assess_authority([extra], registry=registry(r), policy=policy)[0].level == "primary"

import json

import pytest
from pydantic import ValidationError

from component_d.adapters import accumulate_evidence, to_component_e_assessment_dict
from component_d.contracts import CitationRef, EvidencePackage, EvidenceStatus as S, ProcessingError, ProcessingStatus as P
from component_d.integration_contract import (
    AssessmentEnvelope, CRetrievalResult, EvidenceMapSidecar, EvidenceRequirementBinding,
    RetrievalSnapshot, SupportAnchor, SupportCitation, SupportMapSidecar, SupportRequirement,
    deserialize_assessment, deserialize_decision, deserialize_evidence_map,
    deserialize_snapshot, deserialize_support_map, project_decision, serialize_assessment,
    serialize_decision, serialize_evidence_map, serialize_snapshot, serialize_support_map,
)
from component_d.pipeline import assess
from component_d.export_contract_schemas import wire_schema
from component_d.stages.evidence_models import SupportJudgment


def item(id="c1", version="v1", text="Employees receive 10 days.", **updates):
    return {"chunk_id": id, "document_id": "policy", "document_version": version, "text": text,
            "page_number": 2, "parent_id": None, "section_path": ["Leave"], "sub_query_ids": ["q1"],
            "vector_score": .8, "keyword_score": 4.2, "fused_rank": 1,
            "provenance": {"source": "policy"}, "metadata": {}, **updates}


def result(status="completed", results=None, error=None):
    return {"query_id": "query-1", "original_query": "days", "retrieval_strategy": "hybrid",
            "status": status, "status_reason": None, "warnings": [], "results": results or [], "error": error}


def snapshot(payload, attempt=1):
    return RetrievalSnapshot(attempt=attempt, result=CRetrievalResult.model_validate(payload))


@pytest.mark.parametrize("payload", [
    result(results=[item()]), result("empty"), result("exhausted"),
    result("error", error={"code": "backend_failure", "message": "Unavailable", "retryable": True}),
])
def test_c_snapshot_roundtrip_and_status(payload):
    snap = snapshot(payload, 2)
    wire = serialize_snapshot(snap)
    assert serialize_snapshot(deserialize_snapshot(wire)) == wire
    request = deserialize_snapshot(wire).to_evidence_input()
    assert request.upstream_status == payload["status"] and request.attempt == 2
    if payload["error"]:
        assert request.upstream_error.retryable
        assert assess(request).processing_status is P.ERROR


def test_attempt_accumulation_retains_versions_signals_and_empty_outcome():
    first = snapshot(result(results=[item()]), 1).to_evidence_input()
    second = snapshot(result(results=[item(sub_query_ids=["q2"], vector_score=.4),
                                      item(version="v2", text="Employees receive 12 days.")]), 2).to_evidence_input()
    merged = accumulate_evidence(first, second)
    assert len(merged.candidates) == 2
    assert merged.candidates[0].signals.sub_query_ids == ("q1", "q2")
    assert [(o.attempt, o.signals.vector_score) for o in merged.candidates[0].retrieval_observations] == [(1, .8), (2, .4)]
    final = accumulate_evidence(merged, snapshot(result("exhausted"), 3).to_evidence_input())
    assert final.upstream_status == "completed" and final.latest_retrieval_status == "exhausted"
    assert len(final.candidates) == 2


def test_same_reference_with_conflicting_text_or_metadata_is_rejected():
    first = snapshot(result(results=[item()])).to_evidence_input()
    for changed in (item(text="Changed."), item(metadata={"edition": "other"})):
        second = snapshot(result(results=[changed]), 2).to_evidence_input()
        with pytest.raises(ValueError, match="Conflicting content"):
            accumulate_evidence(first, second)


def test_full_assessment_and_projection_preserve_rich_fields():
    package = EvidencePackage(request_id="query-1", processing_status=P.OK,
        evidence_status=S.CONDITIONALLY_SUFFICIENT, packed_context="context",
        citations=(CitationRef(chunk_id="c1", document_id="d", document_version="v1"),
                   CitationRef(chunk_id="c1", document_id="d", document_version="v2")),
        missing_information=("q2",), conflicts=({"left_version": "v1", "right_version": "v2"},),
        coverage_summary={"covered": ["q1"]}, provenance_summary={"sources": [{"document_id": "d"}]},
        token_usage={"context": 12}, warnings=("limited",), overall_score=.7,
        assessment_reason="qualified", decision_details={"analysis_incomplete": True})
    envelope = AssessmentEnvelope(assessment_id="query-1/attempt-2", package=package)
    wire = serialize_assessment(envelope)
    decoded = deserialize_assessment(wire)
    assert decoded.package == package
    assert serialize_assessment(decoded) == wire
    decision = project_decision(decoded)
    assert decision.evidence_status is S.CONDITIONALLY_SUFFICIENT
    assert len(decision.citations) == 2 and decision.analysis_incomplete is True
    assert deserialize_decision(serialize_decision(decision)) == decision
    with pytest.raises(ValueError, match="full package"):
        to_component_e_assessment_dict(package)


def test_processing_error_roundtrip_is_not_insufficiency():
    package = EvidencePackage(request_id="q", processing_status=P.ERROR,
                              error=ProcessingError(code="timeout", message="Timed out", stage="reranking",
                                                    retryable=True))
    decoded = deserialize_assessment(serialize_assessment(AssessmentEnvelope(assessment_id="a", package=package)))
    decision = deserialize_decision(serialize_decision(project_decision(decoded)))
    assert decision.processing_status is P.ERROR and decision.evidence_status is None
    assert decision.error.retryable


def test_versions_unknown_fields_duplicate_keys_and_non_json_values_fail():
    envelope = AssessmentEnvelope(assessment_id="a", package=EvidencePackage(
        request_id="q", processing_status=P.OK, evidence_status=S.INSUFFICIENT))
    wire = serialize_assessment(envelope)
    data = json.loads(wire)
    with pytest.raises(ValueError, match="Unsupported"):
        deserialize_assessment(json.dumps({**data, "schema_version": "future.v2"}))
    data["package"]["unexpected"] = "must not be lost"
    with pytest.raises(ValueError):
        deserialize_assessment(json.dumps(data))
    with pytest.raises(ValueError, match="Duplicate"):
        deserialize_assessment('{"schema_version":"x","schema_version":"y"}')
    with pytest.raises(ValueError, match="Non-finite"):
        deserialize_assessment('{"schema_version":"component-d.assessment.v1","x":NaN}')
    invalid = envelope.model_copy(update={"package": envelope.package.model_copy(
        update={"decision_details": {"bad": {1, 2}}})})
    with pytest.raises(ValueError, match="Unsupported wire"):
        serialize_assessment(invalid)
    with pytest.raises(ValidationError):
        snapshot(result(results=[{**item(), "new_field": "not silently dropped"}]))


def test_contradictions_and_missing_requirements_survive_full_contract():
    first = snapshot(result(results=[item(), item(id="c2", version="v2", text="Employees receive 12 days.")]))
    package = assess(first.to_evidence_input(), support_verifier=lambda a, c:
        SupportJudgment(status="supported", confidence=1, quote=c.text))
    decoded = deserialize_assessment(serialize_assessment(AssessmentEnvelope(assessment_id="a", package=package)))
    assert decoded.package.evidence_status is S.INSUFFICIENT
    assert decoded.package.conflicts
    assert decoded.package.coverage_summary == json.loads(json.dumps(package.coverage_summary))
    assert serialize_assessment(decoded) == serialize_assessment(AssessmentEnvelope(assessment_id="a", package=package))


def test_attempt_order_and_terminal_error_are_explicit():
    first = snapshot(result(results=[item()]), 2).to_evidence_input()
    with pytest.raises(ValueError, match="out of order"):
        accumulate_evidence(first, snapshot(result("empty"), 1).to_evidence_input())
    failed = snapshot(result("error", error={"code": "timeout", "message": "Timed out", "retryable": True}),
                      3).to_evidence_input()
    merged = accumulate_evidence(first, failed)
    assert merged.candidates and merged.upstream_status == "error"
    assert assess(merged).processing_status is P.ERROR


def test_wire_schemas_require_version_and_reject_extra_fields():
    for model in (AssessmentEnvelope, RetrievalSnapshot, type(project_decision(AssessmentEnvelope(
            assessment_id="a", package=EvidencePackage(request_id="q", processing_status=P.OK,
                                                       evidence_status=S.INSUFFICIENT))))):
        schema = wire_schema(model)
        assert "schema_version" in schema["required"]
        assert schema["additionalProperties"] is False


def test_c_snapshot_accepts_nullable_page_block_location_and_attempt_zero():
    payload = result(results=[item(
        page_number=None,
        block_id="s1-b2",
        location={"kind": "lines", "start": 3, "end": 4, "ref": None},
        generation_id="gen-1",
        exact_digest="sha256:" + "a" * 64,
        page_start=None,
        page_end=None,
    )])
    payload["trace_id"] = "trace-123"
    payload["permission_scope_hash"] = "57245458"
    snap = snapshot(payload, attempt=0)
    wire = serialize_snapshot(snap)
    decoded = deserialize_snapshot(wire)
    assert decoded.attempt == 0
    assert decoded.result.trace_id == "trace-123"
    assert decoded.result.permission_scope_hash == "57245458"
    decoded_item = decoded.result.results[0]
    assert decoded_item.page_number is None
    assert decoded_item.block_id == "s1-b2"
    assert decoded_item.location == {"kind": "lines", "start": 3, "end": 4, "ref": None}
    assert decoded_item.generation_id == "gen-1"


def test_sc05_citation_ref_and_provisional_evidence_map_roundtrip():
    import hashlib

    text = "Staff receive 12 days."
    digest = hashlib.sha256(text.encode()).hexdigest()
    citation = SupportCitation(
        chunk_id="c1",
        document_id="doc1",
        document_version="v1",
        page_number=None,
        start=0,
        end=len(text),
        digest=digest,
        representation_id="rep-1",
        binding="bind-1",
        anchors=(
            SupportAnchor(
                block_id="b1",
                kind="lines",
                start=1,
                end=1,
                heading_path=("Leave",),
            ),
        ),
    )
    sidecar = SupportMapSidecar(
        request_id="r1",
        attempt=1,
        question="How many days?",
        assessment_id="a1",
        authoritative=("leave",),
        complete=("leave",),
        requirements=(
            SupportRequirement(
                key="leave",
                status="supported",
                citations=(citation,),
                required_terms=("12 days",),
            ),
        ),
    )
    wire = serialize_support_map(sidecar)
    decoded = deserialize_support_map(wire)
    assert decoded == sidecar
    assert decoded.schema_version == "component-d.support-map.v1"
    # Backward-compatible aliases emit the exact same wire format.
    assert EvidenceMapSidecar is SupportMapSidecar
    assert EvidenceRequirementBinding is SupportRequirement
    assert serialize_evidence_map(sidecar) == wire
    assert deserialize_evidence_map(wire) == sidecar


def test_support_map_rejects_invalid_payloads():
    def valid_req(key="leave", deps=()):
        return SupportRequirement(
            key=key,
            status="supported",
            required_terms=("12 days",),
            depends_on=deps,
            citations=(
                SupportCitation(
                    chunk_id="c1",
                    document_id="doc1",
                    document_version="v1",
                    page_number=None,
                    start=0,
                    end=10,
                    digest="a" * 64,
                    representation_id="rep-1",
                    binding="bind-1",
                ),
            ),
        )

    # attempt must be >= 1 per E's support_wire.py
    with pytest.raises(ValidationError):
        SupportMapSidecar(
            request_id="r1",
            attempt=0,
            question="How many?",
            assessment_id="a1",
            authoritative=("leave",),
            complete=("leave",),
            requirements=(valid_req(),),
        )

    # end must be > start
    with pytest.raises(ValidationError, match="end must be greater than start"):
        SupportCitation(
            chunk_id="c1",
            document_id="doc1",
            document_version="v1",
            start=5,
            end=5,
            digest="a" * 64,
            representation_id="rep-1",
            binding="bind-1",
        )

    # supported requirement requires citations and required_terms
    with pytest.raises(ValidationError, match="required_terms"):
        SupportRequirement(key="leave", status="supported")

    # dependency cycle rejected
    with pytest.raises(ValidationError, match="cycle"):
        SupportMapSidecar(
            request_id="r1",
            attempt=1,
            question="How many?",
            assessment_id="a1",
            authoritative=("a",),
            complete=("a",),
            requirements=(valid_req("a", ("b",)), valid_req("b", ("a",))),
        )


def test_support_map_matches_component_e_fixture_shape():
    import hashlib

    text = "Staff receive 12 days."
    e_payload = {
        "schema_version": "component-d.support-map.v1",
        "request_id": "r1",
        "attempt": 1,
        "question": "How many days?",
        "assessment_id": "a1",
        "authoritative": ["leave"],
        "complete": ["leave"],
        "requirements": [
            {
                "key": "leave",
                "status": "supported",
                "required_terms": ["12 days"],
                "depends_on": [],
                "synthesize": False,
                "high_risk": False,
                "descriptive_ocr": False,
                "citations": [
                    {
                        "chunk_id": "c1",
                        "document_id": "doc1",
                        "document_version": "v1",
                        "page_number": None,
                        "digest": hashlib.sha256(text.encode()).hexdigest(),
                        "start": 0,
                        "end": len(text),
                        "representation_id": "rep-1",
                        "binding": "bind-1",
                        "cell": None,
                        "source_type": "pdf",
                        "anchors": [],
                        "page_label": None,
                        "span_digest": None,
                        "authorization_revision": None,
                        "policy_version": None,
                    }
                ],
            }
        ],
    }
    decoded = deserialize_support_map(json.dumps(e_payload))
    assert decoded.assessment_id == "a1"
    assert decoded.requirements[0].citations[0].representation_id == "rep-1"
    assert json.loads(serialize_support_map(decoded)) == e_payload


def test_from_component_c_dict_rejects_missing_or_blank_document_version():
    from component_d.adapters import from_component_c_dict

    for bad_version in (None, "", "   "):
        bad_item = item(document_version=bad_version)
        with pytest.raises(ValueError, match="document_version"):
            from_component_c_dict(result(results=[bad_item]))


def test_sc05_metadata_propagates_end_to_end_to_citation_ref():
    from component_d.adapters import from_component_c_dict
    from component_d.pipeline import assess_component_c

    full_item = item(
        page_number=None,
        generation_id="gen-42",
        representation_id="rep-" + "1" * 32,
        page_start=3,
        page_end=4,
        location={"kind": "lines", "start": 10, "end": 18, "ref": None},
        source_block_ids=["s1-b2", "s1-b3"],
        exact_digest="sha256:" + "c" * 64,
        char_start=5,
        char_end=31,
        cell="B4",
    )
    payload = result(results=[full_item])

    # Path 1: assess_component_c (raw dict -> Stage 1 -> ... -> Stage 7 -> Stage 8 -> CitationRef)
    pkg = assess_component_c(
        payload,
        support_verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote=c.text),
    )
    assert len(pkg.citations) == 1
    cit = pkg.citations[0]
    assert cit.page_number is None
    assert cit.generation_id == "gen-42"
    assert cit.representation_id == "rep-" + "1" * 32
    assert cit.page_start == 3
    assert cit.page_end == 4
    assert cit.location == {"kind": "lines", "start": 10, "end": 18, "ref": None}
    assert cit.source_block_ids == ("s1-b2", "s1-b3")
    assert cit.exact_digest == "sha256:" + "c" * 64
    assert cit.char_start == 5
    assert cit.char_end == 31
    assert cit.cell == "B4"

    # Path 2: from_component_c_dict -> assess
    ev_in = from_component_c_dict(payload)
    pkg2 = assess(
        ev_in,
        support_verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote=c.text),
    )
    assert pkg2.citations[0] == cit


def test_sc05_block_id_fallback_and_missing_fields_stay_null():
    from component_d.pipeline import assess_component_c

    minimal_item = item(page_number=None, block_id="s2-b9")
    pkg = assess_component_c(
        result(results=[minimal_item]),
        support_verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote=c.text),
    )
    cit = pkg.citations[0]
    assert cit.source_block_ids == ("s2-b9",)
    # Unavailable metadata remains None — never invented.
    assert cit.generation_id is None
    assert cit.representation_id is None
    assert cit.page_start is None
    assert cit.page_end is None
    assert cit.location is None
    assert cit.exact_digest is None
    assert cit.char_start is None
    assert cit.char_end is None
    assert cit.cell is None


def test_assess_with_support_map_builds_valid_sidecar_and_handles_missing_metadata():
    import hashlib
    from datetime import date
    from component_d.config import ComponentDConfig
    from component_d.pipeline import assess_with_support_map
    from component_d.stages.evidence_models import QueryAspect, SourceRecord

    text = "Staff receive 12 sick days per year."
    raw_digest = hashlib.sha256(text.encode()).hexdigest()
    req_item = item(
        page_number=None,
        text=text,
        generation_id="gen-1",
        representation_id="rep-1",
        location={"kind": "lines", "start": 1, "end": 1, "ref": None},
        source_block_ids=["b1"],
        exact_digest=f"sha256:{raw_digest}",
        char_start=0,
        char_end=len(text),
        provenance={"source_type": "txt"},
        metadata={"trust_level": "approved"},
    )
    from component_d.adapters import from_component_c_dict
    ev_in = from_component_c_dict(result(results=[req_item]), attempt=0)
    cfg = ComponentDConfig(require_registered_sources=True)
    registry = {
        ("policy", "v1"): SourceRecord(
            document_id="policy",
            document_version="v1",
            authority_level="approved",
            effective_from=date(2025, 1, 1),
        )
    }
    aspects = (QueryAspect(id="leave", text="sick days", mandatory=True, entities=("12 sick days",)),)
    key = ("policy", "v1", "c1")

    env, sidecar = assess_with_support_map(
        ev_in,
        cfg,
        assessment_id="a1",
        support_attempt=1,
        bindings={key: "bind-1"},
        source_registry=registry,
        as_of=date(2026, 6, 1),
        query_requirements=aspects,
        support_verifier=lambda _a, c: SupportJudgment(status="supported", confidence=1, quote=c.text),
    )
    assert env.package.evidence_status is S.SUFFICIENT
    assert sidecar is not None
    assert sidecar.schema_version == "component-d.support-map.v1"
    assert sidecar.attempt == 1
    assert sidecar.assessment_id == "a1"
    assert sidecar.authoritative == ("leave",)
    assert sidecar.complete == ("leave",)
    built_cit = sidecar.requirements[0].citations[0]
    assert built_cit.digest == raw_digest  # 'sha256:' prefix stripped for E
    assert built_cit.representation_id == "rep-1"
    assert built_cit.binding == "bind-1"
    assert built_cit.start == 0 and built_cit.end == len(text)
    assert built_cit.anchors[0].block_id == "b1"
    # Round-trips through strict wire codec
    assert deserialize_support_map(serialize_support_map(sidecar)) == sidecar

    # Missing binding fails closed instead of fabricating a value
    with pytest.raises(ValueError, match="missing binding"):
        assess_with_support_map(
            ev_in,
            cfg,
            assessment_id="a1",
            support_attempt=1,
            bindings=None,
            source_registry=registry,
            as_of=date(2026, 6, 1),
            query_requirements=aspects,
            support_verifier=lambda _a, c: SupportJudgment(status="supported", confidence=1, quote=c.text),
        )

    # Insufficient and processing-error assessments return (envelope, None)
    empty_in = snapshot(result("empty"), attempt=0).to_evidence_input()
    insuff_env, insuff_map = assess_with_support_map(empty_in, assessment_id="a2", support_attempt=1)
    assert insuff_env.package.evidence_status is S.INSUFFICIENT
    assert insuff_map is None

    err_in = snapshot(
        result("error", error={"code": "backend_timeout", "message": "Timed out", "retryable": True}),
        attempt=0,
    ).to_evidence_input()
    err_env, err_map = assess_with_support_map(err_in, assessment_id="a3", support_attempt=1)
    assert err_env.package.processing_status is P.ERROR
    assert err_map is None


def test_support_requirement_citation_uniqueness_uses_composite_key():
    def cit(doc_id: str, doc_ver: str, chunk_id: str = "c1") -> SupportCitation:
        return SupportCitation(
            chunk_id=chunk_id,
            document_id=doc_id,
            document_version=doc_ver,
            start=0,
            end=5,
            digest="a" * 64,
            representation_id=f"rep-{doc_id}-{doc_ver}",
            binding=f"bind-{doc_id}-{doc_ver}",
        )

    # 1. Same chunk_id, same document, same version -> reject
    with pytest.raises(ValidationError, match="document_id, document_version, chunk_id"):
        SupportRequirement(
            key="leave",
            status="supported",
            required_terms=("12 days",),
            citations=(cit("doc1", "v1", "c1"), cit("doc1", "v1", "c1")),
        )

    # 2. Same chunk_id, same document, different versions -> accept
    req_versions = SupportRequirement(
        key="leave",
        status="supported",
        required_terms=("12 days",),
        citations=(cit("doc1", "v1", "c1"), cit("doc1", "v2", "c1")),
    )
    assert len(req_versions.citations) == 2

    # 3. Same chunk_id, different documents -> accept
    req_docs = SupportRequirement(
        key="leave",
        status="supported",
        required_terms=("12 days",),
        citations=(cit("doc1", "v1", "c1"), cit("doc2", "v1", "c1")),
    )
    assert len(req_docs.citations) == 2


def test_digest_normalization_and_support_attempt_validation():
    from component_d.integration_contract import _normalize_raw_digest, build_support_map

    valid_hex = "a" * 64
    assert _normalize_raw_digest(valid_hex) == valid_hex
    assert _normalize_raw_digest(f"sha256:{valid_hex}") == valid_hex
    for bad in (None, "", "   ", "sha256:", "sha256:not-hex", f"sha256:sha256:{valid_hex}", "md5:" + "a" * 32, valid_hex.upper()):
        assert _normalize_raw_digest(bad) is None

    empty_env = AssessmentEnvelope(
        assessment_id="a1",
        package=EvidencePackage(
            request_id="r1",
            processing_status=P.OK,
            evidence_status=S.INSUFFICIENT,
        ),
    )
    for bad_attempt in (0, -1, True, False):
        with pytest.raises(ValueError, match="attempt must be an integer >= 1"):
            build_support_map(empty_env, attempt=bad_attempt)  # type: ignore[arg-type]


def test_build_support_map_uses_chunk_relative_offsets_never_page_relative():
    from component_d.integration_contract import build_support_map
    from component_d.contracts import CitationRef
    from component_e.support_wire import decode_support_map

    text = "Paid leave is 20 days per year."
    assert len(text) == 31
    cit1 = CitationRef(
        chunk_id="c1",
        document_id="doc1",
        document_version="v1",
        page_number=2,
        char_start=120,
        char_end=151,
        exact_digest="a" * 64,
        representation_id="rep-1",
    )
    cit2 = CitationRef(
        chunk_id="c2",
        document_id="doc1",
        document_version="v1",
        page_number=2,
        char_start=200,
        char_end=240,
        exact_digest="b" * 64,
        representation_id="rep-1",
    )
    env = AssessmentEnvelope(
        assessment_id="assess-offsets",
        package=EvidencePackage(
            request_id="req-offsets",
            processing_status=P.OK,
            evidence_status=S.SUFFICIENT,
            citations=(cit1, cit2),
            coverage_summary={
                "requirements": [{"id": "leave", "entities": ["paid leave"]}],
                "covered": ["leave"],
                "partial": [],
                "contradicted": [],
                "matrix": [
                    {"requirement_id": "leave", "document_id": "doc1", "document_version": "v1", "chunk_id": "c1", "status": "supported"},
                    {"requirement_id": "leave", "document_id": "doc1", "document_version": "v1", "chunk_id": "c2", "status": "supported"},
                ],
            },
            decision_details={
                "original_query": "How many paid leave days per year?",
                "context_trace": [
                    {"citation": {"document_id": "doc1", "document_version": "v1", "chunk_id": "c1"}, "source_offsets": [(0, 31)]},
                    {"citation": {"document_id": "doc1", "document_version": "v1", "chunk_id": "c2"}, "source_offsets": [(5, 19)]},
                ],
            },
        ),
    )
    bindings = {
        ("doc1", "v1", "c1"): "bind-1",
        ("doc1", "v1", "c2"): "bind-2",
    }
    sidecar = build_support_map(env, attempt=1, bindings=bindings)
    assert sidecar is not None
    cits = {c.chunk_id: c for c in sidecar.requirements[0].citations}
    assert (cits["c1"].start, cits["c1"].end) == (0, 31)
    assert (cits["c2"].start, cits["c2"].end) == (5, 19)

    # E decodes the sidecar cleanly via EvidenceMap.from_wire
    from component_e.assessment import EvidenceMap
    evidence_map = EvidenceMap.from_wire(sidecar.model_dump(mode="json"))
    assert len(evidence_map.package.requirements[0].citations) == 2
    assert evidence_map.attempt == 1

    # Missing chunk-relative offsets must fail closed rather than falling back to page offsets 120..151
    env_missing = env.model_copy(
        update={
            "package": env.package.model_copy(
                update={"decision_details": {"original_query": "How many paid leave days per year?", "context_trace": []}}
            )
        }
    )
    with pytest.raises(ValueError, match="missing chunk-relative offsets"):
        build_support_map(env_missing, attempt=1, bindings=bindings)

    # Invalid offsets (end <= start or negative) are rejected by SupportCitation
    with pytest.raises(ValidationError):
        SupportCitation(
            chunk_id="c1",
            document_id="doc1",
            document_version="v1",
            start=10,
            end=10,
            digest="a" * 64,
            representation_id="rep-1",
            binding="bind-1",
        )
    with pytest.raises(ValidationError):
        SupportCitation(
            chunk_id="c1",
            document_id="doc1",
            document_version="v1",
            start=-1,
            end=5,
            digest="a" * 64,
            representation_id="rep-1",
            binding="bind-1",
        )

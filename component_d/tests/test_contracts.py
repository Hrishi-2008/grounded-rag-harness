"""Initial contract and adapter tests for Component D (Step 0)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from component_d.adapters import (
    accumulate_evidence,
    extract_component_c_envelope,
    from_component_c_dict,
    from_component_c_result,
    to_component_e_assessment_dict,
)
from component_d.config import ComponentDConfig
from component_d.contracts import (
    CitationRef,
    EvidenceInput,
    EvidencePackage,
    EvidenceStatus,
    PermissionScope,
    ProcessingError,
    ProcessingStatus,
    RetrievalSignals,
)


def _sample_c_payload() -> dict:
    return {
        "query_id": "req-1",
        "original_query": "How many sick days do I get?",
        "retrieval_strategy": "hybrid",
        "status": "completed",
        "status_reason": None,
        "warnings": ["degraded:partial"],
        "results": [
            {
                "chunk_id": "L2-SICK",
                "document_id": "DOC001",
                "document_version": "v2",
                "text": "Sick leave: Employees may take up to 10 days per year.",
                "page_number": 5,
                "parent_id": "L2-P1",
                "section_path": ["Leave Policy", "Leave types", "Sick leave"],
                "sub_query_ids": ["q1"],
                "vector_score": 0.6164,
                "keyword_score": 4.4252,
                "fused_rank": 1,
                "provenance": {"source_type": "pdf"},
                "metadata": {"document_type": "policy", "trust_level": "approved"},
            }
        ],
        "error": None,
    }


def test_config_defaults_and_validation() -> None:
    cfg = ComponentDConfig()
    assert cfg.selection_top_k > 0
    assert cfg.max_context_tokens > (
        cfg.reserved_tokens_for_instructions + cfg.reserved_tokens_for_generation
    )

    with pytest.raises(ValueError, match="max_context_tokens"):
        ComponentDConfig(
            max_context_tokens=500,
            reserved_tokens_for_instructions=300,
            reserved_tokens_for_generation=300,
        )

    with pytest.raises(ValueError, match="Score thresholds"):
        ComponentDConfig(conditional_score_threshold=0.9, sufficient_score_threshold=0.5)


def test_from_component_c_dict_preserves_rich_payload() -> None:
    scope = PermissionScope(tenant_id="acme", subjects=frozenset({"staff"}))
    payload = _sample_c_payload()

    evidence_in = from_component_c_dict(payload, permission_scope=scope, attempt=1)

    assert evidence_in.request_id == "req-1"
    assert evidence_in.original_query == "How many sick days do I get?"
    assert evidence_in.upstream_status == "completed"
    assert evidence_in.upstream_warnings == ("degraded:partial",)
    assert evidence_in.permission_scope == scope
    assert evidence_in.attempt == 1
    assert evidence_in.seen_chunk_ids == frozenset({"L2-SICK"})

    assert len(evidence_in.candidates) == 1
    chunk = evidence_in.candidates[0]
    assert chunk.chunk_id == "L2-SICK"
    assert chunk.document_id == "DOC001"
    assert chunk.document_version == "v2"
    assert chunk.text.startswith("Sick leave:")
    assert chunk.page_number == 5
    assert chunk.parent_id == "L2-P1"
    assert chunk.section_path == ("Leave Policy", "Leave types", "Sick leave")
    assert chunk.provenance == {"source_type": "pdf"}
    assert chunk.metadata == {"document_type": "policy", "trust_level": "approved"}
    assert chunk.signals.vector_score == pytest.approx(0.6164)
    assert chunk.signals.keyword_score == pytest.approx(4.4252)
    assert chunk.signals.fused_rank == 1
    assert chunk.signals.retrieval_strategy == "hybrid"
    assert chunk.signals.sub_query_ids == ("q1",)
    assert chunk.retrieval_attempt == 1


def test_from_component_c_result_accepts_duck_typed_object() -> None:
    class FakeCResult:
        def to_dict(self) -> dict:
            return _sample_c_payload()

    evidence_in = from_component_c_result(FakeCResult())
    assert evidence_in.candidates[0].chunk_id == "L2-SICK"


def test_from_component_c_dict_preserves_upstream_error() -> None:
    payload = _sample_c_payload()
    payload["status"] = "error"
    payload["results"] = []
    payload["error"] = {
        "code": "backend_timeout",
        "message": "Search timed out",
        "retryable": True,
    }

    evidence_in = from_component_c_dict(payload)
    assert evidence_in.upstream_status == "error"
    assert evidence_in.upstream_error is not None
    assert evidence_in.upstream_error.code == "backend_timeout"
    assert evidence_in.upstream_error.retryable is True
    assert evidence_in.upstream_error.stage == "component_c"


def test_accumulate_evidence_preserves_distinct_versions() -> None:
    first_payload = _sample_c_payload()
    first = from_component_c_dict(first_payload, attempt=0)

    second_payload = _sample_c_payload()
    second_payload["warnings"] = ["degraded:vector_only"]
    second_payload["results"].append(
        {
            **second_payload["results"][0],
            "document_version": "v1",  # same chunk_id, different version -> keep both
            "text": "Sick leave: Employees may take up to 5 days per year.",
        }
    )
    second = from_component_c_dict(second_payload, attempt=1)

    merged = accumulate_evidence(first, second)
    assert merged.attempt == 1
    assert len(merged.candidates) == 2
    versions = {(c.chunk_id, c.document_version) for c in merged.candidates}
    assert versions == {("L2-SICK", "v2"), ("L2-SICK", "v1")}
    assert merged.upstream_warnings == ("degraded:partial", "degraded:vector_only")


def test_accumulate_evidence_rejects_mismatched_request_id() -> None:
    first = from_component_c_dict(_sample_c_payload())
    other_payload = _sample_c_payload()
    other_payload["query_id"] = "req-2"
    other = from_component_c_dict(other_payload)

    with pytest.raises(ValueError, match="request_id"):
        accumulate_evidence(first, other)


def test_evidence_package_enforces_status_separation() -> None:
    ok_pkg = EvidencePackage(
        request_id="req-1",
        processing_status=ProcessingStatus.OK,
        evidence_status=EvidenceStatus.SUFFICIENT,
        packed_context="Up to 10 sick days per year.",
        citations=(CitationRef(chunk_id="L2-SICK", document_id="DOC001", document_version="v2"),),
    )
    assert ok_pkg.error is None

    err_pkg = EvidencePackage(
        request_id="req-1",
        processing_status=ProcessingStatus.ERROR,
        error=ProcessingError(
            code="reranker_timeout",
            message="Reranker timed out",
            stage="stage2_reranking",
            retryable=True,
        ),
    )
    assert err_pkg.evidence_status is None

    with pytest.raises(ValidationError):
        EvidencePackage(
            request_id="req-1",
            processing_status=ProcessingStatus.OK,
            evidence_status=None,
        )

    with pytest.raises(ValidationError):
        EvidencePackage(
            request_id="req-1",
            processing_status=ProcessingStatus.ERROR,
            evidence_status=EvidenceStatus.INSUFFICIENT,
            error=ProcessingError(
                code="reranker_timeout",
                message="Reranker timed out",
                stage="stage2_reranking",
            ),
        )


def test_to_component_e_assessment_dict_mappings() -> None:
    sufficient = EvidencePackage(
        request_id="req-1",
        processing_status=ProcessingStatus.OK,
        evidence_status=EvidenceStatus.SUFFICIENT,
        packed_context="10 days",
        citations=(CitationRef(chunk_id="L2-SICK", document_id="DOC001"),),
    )
    assert to_component_e_assessment_dict(sufficient) == {
        "status": "sufficient",
        "reference": "L2-SICK",
        "value": "10 days",
        "missing": (),
    }

    conditional = EvidencePackage(
        request_id="req-1",
        processing_status=ProcessingStatus.OK,
        evidence_status=EvidenceStatus.CONDITIONALLY_SUFFICIENT,
        packed_context="10 days (v2 vs v1 conflict noted)",
        missing_information=("confirm active version",),
    )
    with pytest.raises(ValueError, match="full package"):
        to_component_e_assessment_dict(conditional)
    cond_dict = to_component_e_assessment_dict(conditional, allow_lossy=True)
    assert cond_dict["status"] == "insufficient"
    assert cond_dict["missing"] == ("confirm active version",)

    failed = EvidencePackage(
        request_id="req-1",
        processing_status=ProcessingStatus.ERROR,
        error=ProcessingError(
            code="schema_invalid",
            message="Bad input payload",
            stage="stage1_validation",
            retryable=False,
        ),
    )
    with pytest.raises(ValueError, match="full package"):
        to_component_e_assessment_dict(failed)
    failed_dict = to_component_e_assessment_dict(failed, allow_lossy=True)
    assert failed_dict["status"] == "error"
    assert set(failed_dict) == {"status", "reference", "value", "missing"}
    assert failed.error.code == "schema_invalid"


@pytest.mark.parametrize(
    "field_name",
    [
        "semantic_flag_threshold",
        "score_fusion_alpha",
        "min_relevance_threshold",
        "mmr_lambda",
        "nli_confidence_threshold",
        "mandatory_coverage_threshold",
    ],
)
@pytest.mark.parametrize("bad_value", [-0.01, 1.01])
def test_config_rejects_out_of_range_unit_fields(field_name: str, bad_value: float) -> None:
    with pytest.raises(ValueError, match=field_name):
        ComponentDConfig(**{field_name: bad_value})


def test_config_rejects_invalid_optimization_and_reserve_values() -> None:
    with pytest.raises(ValueError, match="cache_ttl_seconds"):
        ComponentDConfig(cache_ttl_seconds=-1)
    with pytest.raises(ValueError, match="max_retries"):
        ComponentDConfig(max_retries=-1)
    with pytest.raises(ValueError, match="max_parallel_workers"):
        ComponentDConfig(max_parallel_workers=0)
    with pytest.raises(ValueError, match="reserved_tokens_for_instructions"):
        ComponentDConfig(reserved_tokens_for_instructions=-10)
    with pytest.raises(ValueError, match="reserved_tokens_for_generation"):
        ComponentDConfig(reserved_tokens_for_generation=-10)


def test_config_authority_ranking_is_immutable() -> None:
    cfg = ComponentDConfig()
    assert cfg.authority_ranking["approved"] == 1
    with pytest.raises(TypeError):
        cfg.authority_ranking["draft"] = 0  # type: ignore[index]


def test_retrieval_signals_validation() -> None:
    valid = RetrievalSignals(vector_score=-0.25, keyword_score=12.5, fused_rank=1)
    assert valid.vector_score == -0.25
    assert valid.fused_rank == 1

    with pytest.raises(ValidationError):
        RetrievalSignals(vector_score=float("nan"))
    with pytest.raises(ValidationError):
        RetrievalSignals(keyword_score=float("inf"))
    with pytest.raises(ValidationError):
        RetrievalSignals(fused_rank=0)


def test_evidence_input_upstream_status_validation() -> None:
    accepted = EvidenceInput(
        request_id="req-1",
        original_query="q",
        upstream_status="  custom_pending  ",
    )
    assert accepted.upstream_status == "custom_pending"

    with pytest.raises(ValidationError):
        EvidenceInput(request_id="req-1", original_query="q", upstream_status="   ")


def test_evidence_package_rejects_negative_token_usage() -> None:
    with pytest.raises(ValidationError, match="token_usage"):
        EvidencePackage(
            request_id="req-1",
            processing_status=ProcessingStatus.OK,
            evidence_status=EvidenceStatus.SUFFICIENT,
            token_usage={"context": -5},
        )


def test_accumulate_evidence_merges_sub_query_ids() -> None:
    first = from_component_c_dict(_sample_c_payload(), attempt=0)

    second_payload = _sample_c_payload()
    second_payload["results"][0]["sub_query_ids"] = ["q1", "q2"]
    second = from_component_c_dict(second_payload, attempt=1)

    merged = accumulate_evidence(first, second)
    assert len(merged.candidates) == 1
    assert merged.candidates[0].signals.sub_query_ids == ("q1", "q2")


def test_accumulate_evidence_rejects_mismatched_permission_scopes() -> None:
    scope_a = PermissionScope(tenant_id="acme", subjects=frozenset({"staff"}))
    scope_b = PermissionScope(tenant_id="acme", subjects=frozenset({"hr"}))

    first = from_component_c_dict(_sample_c_payload(), permission_scope=scope_a)
    second = from_component_c_dict(_sample_c_payload(), permission_scope=scope_b)
    unscoped = from_component_c_dict(_sample_c_payload(), permission_scope=None)

    with pytest.raises(ValueError, match="permission scopes"):
        accumulate_evidence(first, second)
    with pytest.raises(ValueError, match="permission scopes"):
        accumulate_evidence(first, unscoped)


def test_malformed_candidates_rejected_strictly_but_envelope_separated() -> None:
    payload = _sample_c_payload()
    payload["results"][0]["document_id"] = ""

    with pytest.raises(ValueError, match="document_id"):
        from_component_c_dict(payload)

    # Envelope extraction succeeds so Stage 1 can inspect & reject per record.
    envelope, raw_results = extract_component_c_envelope(payload)
    assert envelope["request_id"] == "req-1"
    assert len(raw_results) == 1

    bad_text_payload = _sample_c_payload()
    bad_text_payload["results"][0]["text"] = None
    with pytest.raises(ValueError, match="text"):
        from_component_c_dict(bad_text_payload)

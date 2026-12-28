from dataclasses import dataclass, field

import pytest

from component_d.adapters import (
    accumulate_evidence, from_component_c_dict, to_component_e_assessment_dict,
)
from component_d.contracts import EvidenceStatus, ProcessingStatus
from component_d.pipeline import assess, assess_component_c
from component_d.stages.evidence_models import SourceRecord, SupportJudgment


@dataclass
class CResult:
    query_id: str = "q"
    original_query: str = "sick days"
    retrieval_strategy: str = "hybrid"
    status: str = "completed"
    status_reason: str | None = None
    warnings: list = field(default_factory=list)
    results: list = field(default_factory=list)
    error: dict | None = None

    def to_dict(self):
        from dataclasses import asdict
        return asdict(self)


@dataclass
class EAssessment:
    status: str
    reference: str = ""
    value: str = ""
    missing: tuple[str, ...] = ()


def item(id, text):
    return {"chunk_id": id, "document_id": "policy", "document_version": "v1", "text": text,
            "page_number": 2, "section_path": ["Leave"], "parent_id": None,
            "sub_query_ids": ["q1"], "vector_score": 0.8, "keyword_score": 4.2, "fused_rank": 1,
            "provenance": {"source": "policy"}, "metadata": {}}


def test_c_to_d_to_e_with_representative_contracts():
    result = CResult(results=[item("c1", "Employees receive 10 sick days.")])
    registry = {("policy", "v1"): SourceRecord(document_id="policy", document_version="v1",
                                               authority_level="approved")}

    def verify(aspect, chunk):
        return SupportJudgment(status="supported", confidence=1, quote="10 sick days")

    package = assess_component_c(result, support_verifier=verify, source_registry=registry)
    assert package.processing_status is ProcessingStatus.OK
    assert package.evidence_status is EvidenceStatus.SUFFICIENT
    mapped = EAssessment(**to_component_e_assessment_dict(package))
    assert mapped.reference == "c1"
    assert "10 sick days" in mapped.value


def test_refinement_accumulation_retains_versions_and_associations():
    first = CResult(results=[item("c1", "Employees receive 10 sick days.")]).to_dict()
    second = CResult(results=[{**item("c1", "Employees receive 10 sick days."), "sub_query_ids": ["q2"]},
                              {**item("c1", "Employees receive 12 sick days."), "document_version": "v2"}]).to_dict()
    accumulated = accumulate_evidence(from_component_c_dict(first, attempt=0),
                                      from_component_c_dict(second, attempt=1))
    assert len(accumulated.candidates) == 2
    assert accumulated.candidates[0].signals.sub_query_ids == ("q1", "q2")
    package = assess(accumulated)
    assert package.processing_status is ProcessingStatus.OK


def test_upstream_error_and_missing_query_are_distinct_failures():
    error = assess_component_c(CResult(status="error"))
    assert error.error.code == "upstream_error"
    missing = assess_component_c({"query_id": "q", "status": "completed", "results": []})
    assert missing.error.stage == "input"
    with pytest.raises(ValueError, match="query_id"):
        assess_component_c({"results": []})

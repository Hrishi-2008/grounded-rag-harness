from datetime import date

import pytest
from pydantic import ValidationError

from component_d.contracts import CandidateChunk
from component_d.stages.evidence_models import RankedEvidence, SourceRecord
from component_d.stages.stage4_authority import assess_authority


def evidence(version="v1", declared="approved"):
    chunk = CandidateChunk(chunk_id="c", document_id="d", document_version=version,
                           text="policy", metadata={"authority_level": declared})
    return RankedEvidence(chunk=chunk, relevance=0.9, reranker_score=0.9, upstream_score=1)


def test_unregistered_declaration_does_not_establish_authority():
    result = assess_authority([evidence()])[0]
    assert result.level == "unknown"
    assert result.declared_level == "approved"
    assert result.registry_status == "unregistered"


@pytest.mark.parametrize(("as_of", "expected"), [
    (date(2023, 12, 31), "not_yet_effective"),
    (date(2024, 6, 1), "current"),
    (date(2025, 1, 1), "expired"),
    (None, "unknown"),
])
def test_version_specific_registry_and_dates(as_of, expected):
    record = SourceRecord(document_id="d", document_version="v1", authority_level="verified",
                          effective_from=date(2024, 1, 1), expires_on=date(2024, 12, 31))
    result = assess_authority([evidence()], registry={("d", "v1"): record}, as_of=as_of)[0]
    assert result.level == "verified"
    assert result.recency == expected
    assert assess_authority([evidence("v2")], registry={("d", "v1"): record})[0].level == "unknown"


def test_registry_mismatch_and_invalid_dates():
    record = SourceRecord(document_id="other", document_version="v1", authority_level="approved")
    with pytest.raises(ValueError, match="does not match"):
        assess_authority([evidence()], registry={("d", "v1"): record})
    with pytest.raises(ValidationError):
        SourceRecord(document_id="d", document_version="v1", authority_level="approved",
                     effective_from=date(2025, 1, 1), expires_on=date(2024, 1, 1))

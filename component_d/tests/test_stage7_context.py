from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk
from component_d.stages.evidence_models import RankedEvidence
from component_d.stages.stage4_authority import assess_authority
from component_d.stages.stage7_context import count_tokens, pack_context


def evidence(texts):
    return assess_authority([
        RankedEvidence(chunk=CandidateChunk(chunk_id=f"c{i}", document_id="d", document_version="v1",
                                            page_number=1, text=text),
                       relevance=1, reranker_score=1, upstream_score=1)
        for i, text in enumerate(texts)
    ])


def budget(n, **kwargs):
    return replace(ComponentDConfig(), max_context_tokens=n, reserved_tokens_for_instructions=0,
                   reserved_tokens_for_generation=0, **kwargs)


def test_query_reserves_and_final_budget():
    result = pack_context(evidence(["Sick days are ten. Other policy applies."]), budget(13), query="sick days")
    assert result.token_usage["query"] == 2
    assert count_tokens(result.text) + 2 <= 13


def test_extractive_selection_preserves_relevant_sentence():
    result = pack_context(evidence(["A long unrelated introductory sentence. Sick days: 10."]),
                          budget(14), query="sick days")
    assert "Sick days: 10." in result.text
    assert result.items[0].compression == "extractive"
    assert result.items[0].source_spans == ("Sick days: 10.",)


def test_abstraction_requires_validation_and_falls_back():
    config = budget(11, enable_abstractive_compression=True)
    result = pack_context(evidence(["A long unrelated introductory sentence. Sick days: 10."]), config,
                          query="sick days", compressor=lambda *_: "Invented answer",
                          compression_validator=lambda *_: False)
    assert "Invented answer" not in result.text
    assert "context:abstractive_rejected" in result.warnings


def test_exact_boundary_overlap_preserves_citations():
    result = pack_context(evidence(["Employees receive ten sick days.", "ten sick days. Each year."]),
                          budget(100), query="sick days")
    assert len(result.items) == 2
    assert result.text.count("ten sick days.") == 1
    assert result.items[1].citation.chunk_id == "c1"


def test_invalid_counter_and_excessive_query_fail():
    with pytest.raises(ValueError, match="Token counter"):
        pack_context(evidence(["text"]), token_counter=lambda _: -1)
    with pytest.raises(ValueError, match="Query and reserved"):
        pack_context([], budget(1), query="too many words")

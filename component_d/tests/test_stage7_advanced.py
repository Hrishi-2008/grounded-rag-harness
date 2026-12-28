from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk
from component_d.stages.evidence_models import RankedEvidence
from component_d.stages.stage4_authority import assess_authority
from component_d.stages.stage7_context import count_tokens, pack_context


def entries(texts):
    return assess_authority([RankedEvidence(chunk=CandidateChunk(chunk_id=str(i), document_id=str(i),
        document_version="v1", text=text), relevance=1, reranker_score=1, upstream_score=1)
        for i, text in enumerate(texts)])


def cfg(n, **kw):
    return replace(ComponentDConfig(), max_context_tokens=n, reserved_tokens_for_instructions=0,
                   reserved_tokens_for_generation=0, **kw)


def test_budget_and_metadata_reserve():
    result = pack_context(entries(["Short evidence."]), cfg(20, reserved_tokens_for_metadata=5), query="query")
    assert result.token_usage["budget"] == 14
    assert count_tokens(result.text) <= 14
    assert result.token_usage["metadata"] == 5


def test_tokenizer_mismatch_fails_closed():
    with pytest.raises(ValueError, match="Tokenizer mismatch"):
        pack_context(entries(["Text."]), cfg(20), verification_token_counter=lambda _: 999)


def test_oversized_protected_claim_is_excluded_with_reason():
    text = "Employees do not receive more than 10 days unless approved."
    result = pack_context(entries([text]), cfg(8))
    assert not result.items
    assert result.exclusions[0]["reason"] == "budget"


def test_extractive_offsets_and_version_identity():
    text = "An unrelated introduction with many words. Sick days: 10."
    result = pack_context(entries([text]), cfg(14), query="sick days")
    item, = result.items
    assert item.compression == "extractive"
    assert all(text[a:b] == span for (a, b), span in zip(item.source_offsets, item.source_spans))
    assert item.citation.document_version == "v1"


def test_abstract_rewrite_cannot_drop_numeric_protection():
    result = pack_context(entries(["Employees receive 10 days unless approved."]), cfg(9,
        enable_abstractive_compression=True), compressor=lambda *_: "Employees receive leave.",
        compression_validator=lambda *_: True)
    assert "Employees receive leave." not in result.text
    assert "context:abstractive_rejected" in result.warnings


def test_candidate_cap_and_deterministic_order():
    evidence = entries(["Alpha.", "Beta.", "Gamma."])
    config = cfg(100, max_context_candidates=2)
    a, b = pack_context(evidence, config), pack_context(evidence, config)
    assert a == b and len(a.items) == 2
    assert a.exclusions[0]["reason"] == "candidate_limit"

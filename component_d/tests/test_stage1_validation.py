"""Unit tests for Stage 1 — Input Validation."""

from __future__ import annotations

import pytest

from component_d.config import ComponentDConfig
from component_d.stages.stage1_validation import (
    lexical_jaccard_similarity,
    normalize_text,
    validate_candidates,
)


def _valid_item(**overrides: object) -> dict:
    item = {
        "chunk_id": "C1",
        "document_id": "DOC001",
        "document_version": "v2",
        "text": "Employees receive 10 sick days per year.",
        "page_number": 5,
        "parent_id": "P1",
        "section_path": ["Leave Policy", "Sick Leave"],
        "sub_query_ids": ["q1"],
        "vector_score": 0.72,
        "keyword_score": 4.1,
        "fused_rank": 1,
        "provenance": {"source_type": "pdf"},
        "metadata": {"document_type": "policy", "trust_level": "approved"},
    }
    item.update(overrides)
    return item


def test_valid_candidate_acceptance_preserves_fields() -> None:
    result = validate_candidates([_valid_item()], retrieval_strategy="hybrid")

    assert result.metrics.input_count == 1
    assert result.metrics.accepted_count == 1
    assert result.metrics.rejected_count == 0
    assert result.rejected == ()
    assert result.warnings == ()

    accepted = result.accepted[0]
    assert accepted.chunk.chunk_id == "C1"
    assert accepted.chunk.document_id == "DOC001"
    assert accepted.chunk.document_version == "v2"
    assert accepted.chunk.text == "Employees receive 10 sick days per year."
    assert accepted.chunk.provenance == {"source_type": "pdf"}
    assert accepted.chunk.metadata == {"document_type": "policy", "trust_level": "approved"}
    assert accepted.chunk.signals.retrieval_strategy == "hybrid"
    assert accepted.chunk.signals.fused_rank == 1


def test_invalid_chunk_id_and_document_id_rejected_without_dropping_valid() -> None:
    items = [
        _valid_item(chunk_id="  "),
        _valid_item(chunk_id="C2", document_id=""),
        "not-a-dict",
        _valid_item(chunk_id="C3"),
    ]
    result = validate_candidates(items)

    assert result.metrics.input_count == 4
    assert result.metrics.accepted_count == 1
    assert result.accepted[0].chunk.chunk_id == "C3"
    assert [r.reason for r in result.rejected] == [
        "invalid_chunk_id",
        "invalid_document_id",
        "invalid_record_type",
    ]


def test_empty_or_whitespace_text_rejected() -> None:
    items = [
        _valid_item(chunk_id="C1", text=""),
        _valid_item(chunk_id="C2", text="   \t\n\x00  "),
        _valid_item(chunk_id="C3", text=None),
    ]
    result = validate_candidates(items)

    assert result.metrics.accepted_count == 0
    assert [r.reason for r in result.rejected] == [
        "empty_text",
        "empty_text",
        "invalid_text",
    ]


def test_text_normalization_preserves_original_text() -> None:
    raw_text = "  Sick\t\tleave:\x07  \uff11\uff10  days.  "
    assert normalize_text(raw_text) == "Sick leave: 10 days."

    result = validate_candidates([_valid_item(text=raw_text)])
    accepted = result.accepted[0]
    assert accepted.chunk.text == raw_text
    assert accepted.normalized_text == "Sick leave: 10 days."


def test_exact_duplicate_removal_records_trace_and_merges_sub_queries() -> None:
    items = [
        _valid_item(chunk_id="C1", sub_query_ids=["q1"], text="Sick leave: 10 days."),
        _valid_item(chunk_id="C2", sub_query_ids=["q1", "q2"], text="  Sick   leave: 10 days. "),
    ]
    result = validate_candidates(items)

    assert result.metrics.accepted_count == 1
    assert result.metrics.exact_duplicate_count == 1
    assert result.accepted[0].chunk.chunk_id == "C1"
    assert result.accepted[0].chunk.signals.sub_query_ids == ("q1", "q2")

    dup = result.exact_duplicates[0]
    assert dup.duplicate_chunk_id == "C2"
    assert dup.kept_chunk_id == "C1"
    assert dup.index == 1


def test_same_chunk_id_with_different_versions_both_preserved() -> None:
    items = [
        _valid_item(chunk_id="L2-SICK", document_version="v2", text="Sick leave: 10 days."),
        _valid_item(chunk_id="L2-SICK", document_version="v1", text="Sick leave: 10 days."),
    ]
    cfg = ComponentDConfig(semantic_flag_threshold=0.85)
    result = validate_candidates(items, config=cfg)

    assert result.metrics.accepted_count == 2
    assert result.metrics.exact_duplicate_count == 0
    versions = {(v.chunk.chunk_id, v.chunk.document_version) for v in result.accepted}
    assert versions == {("L2-SICK", "v2"), ("L2-SICK", "v1")}
    # Identical text across versions is flagged (not deleted).
    assert result.metrics.similarity_flag_count == 1


def test_similar_chunks_flagged_not_deleted_with_default_placeholder() -> None:
    items = [
        _valid_item(
            chunk_id="C1",
            document_id="DOC001",
            text="Employees may take up to ten sick days every year.",
        ),
        _valid_item(
            chunk_id="C2",
            document_id="DOC002",
            text="Employees may take up to ten sick days each year.",
        ),
    ]
    cfg = ComponentDConfig(semantic_flag_threshold=0.7)
    result = validate_candidates(items, config=cfg)

    assert result.metrics.accepted_count == 2
    assert result.metrics.exact_duplicate_count == 0
    assert result.metrics.similarity_flag_count == 1
    flag = result.similarity_flags[0]
    assert flag.method == "lexical_jaccard_placeholder"
    assert flag.score >= 0.7
    assert "similarity:flagged_pairs:1" in result.warnings


def test_injectable_similarity_fn_is_used_and_bounds_checked() -> None:
    items = [
        _valid_item(chunk_id="C1", text="Alpha policy."),
        _valid_item(chunk_id="C2", text="Beta guideline."),
    ]
    result = validate_candidates(
        items,
        config=ComponentDConfig(semantic_flag_threshold=0.8),
        similarity_fn=lambda _a, _b: 0.92,
    )
    assert result.metrics.accepted_count == 2
    assert result.metrics.similarity_flag_count == 1
    assert result.similarity_flags[0].method == "injected_similarity"
    assert result.similarity_flags[0].score == pytest.approx(0.92)

    with pytest.raises(ValueError, match="out-of-range"):
        validate_candidates(items, similarity_fn=lambda _a, _b: 1.5)


def test_integrity_warnings_preserve_valid_candidates() -> None:
    item = _valid_item(
        chunk_id="C1",
        parent_id="C1",
        page_number=-2,
        provenance={},
        metadata={},
    )
    result = validate_candidates([item])

    assert result.metrics.accepted_count == 1
    assert "integrity:self_parent:C1" in result.warnings
    assert "integrity:negative_page_number:C1" in result.warnings
    assert "metadata:missing_provenance:C1" in result.warnings
    assert "metadata:missing_metadata:C1" in result.warnings


def test_empty_input_handling() -> None:
    result = validate_candidates([])

    assert result.accepted == ()
    assert result.rejected == ()
    assert result.exact_duplicates == ()
    assert result.similarity_flags == ()
    assert result.warnings == ()
    assert result.metrics.input_count == 0
    assert result.metrics.accepted_count == 0
    assert result.metrics.validation_time_ms >= 0.0


def test_identical_text_at_different_locations_is_preserved() -> None:
    result = validate_candidates([
        _valid_item(chunk_id="C1", page_number=2),
        _valid_item(chunk_id="C2", page_number=14),
        _valid_item(chunk_id="C3", page_number=2, vector_score=0.9),
    ])
    assert [item.chunk.chunk_id for item in result.accepted] == ["C1", "C2"]
    assert result.exact_duplicates[0].duplicate_chunk.signals.vector_score == 0.9


@pytest.mark.parametrize(("limit", "expected"), [(0, 0), (1, 1), (3, 3), (99, 6)])
def test_similarity_budget_is_enforced(limit: int, expected: int) -> None:
    calls = []
    items = [_valid_item(chunk_id=f"C{i}", text=f"Distinct text {i}") for i in range(4)]
    result = validate_candidates(
        items, ComponentDConfig(max_similarity_pairs=limit),
        similarity_fn=lambda a, b: calls.append((a, b)) or 0.5,
    )
    assert len(calls) == result.metrics.similarity_comparisons == expected
    assert result.metrics.similarity_pairs_skipped == 6 - expected
    assert result.metrics.accepted_count == 4
    assert bool(result.warnings) == (expected < 6)


@pytest.mark.parametrize("score", [float("nan"), float("inf"), -0.1, 1.1, None, "0.5", True])
def test_invalid_similarity_scores_are_rejected(score: object) -> None:
    items = [_valid_item(text="First"), _valid_item(chunk_id="C2", text="Second")]
    with pytest.raises(ValueError, match="out-of-range"):
        validate_candidates(items, similarity_fn=lambda *_: score)


def test_unicode_similarity_and_empty_tokens() -> None:
    assert lexical_jaccard_similarity("東京 規則", "東京 規則") == 1
    assert lexical_jaccard_similarity("東京", "京都") == 0
    assert lexical_jaccard_similarity("!!!", "???") == 0
    assert lexical_jaccard_similarity("CAFÉ", "café") == 1


def test_compatibility_normalization_does_not_remove_distinct_notation() -> None:
    result = validate_candidates([
        _valid_item(chunk_id="C1", text="Area is m²"),
        _valid_item(chunk_id="C2", text="Area is m2"),
    ])
    assert len(result.accepted) == 2
    assert result.accepted[0].normalized_text == result.accepted[1].normalized_text
    assert result.accepted[0].chunk.text == "Area is m²"
    assert not result.exact_duplicates


def test_schema_errors_do_not_discard_valid_neighbors() -> None:
    result = validate_candidates([
        _valid_item(chunk_id="bad-rank", fused_rank=0),
        _valid_item(chunk_id="bad-score", vector_score=float("nan")),
        _valid_item(chunk_id="bad-path", section_path="section"),
        _valid_item(chunk_id="bad-metadata", metadata=[]),
        _valid_item(chunk_id="bad-version", document_version=" "),
        _valid_item(chunk_id="good"),
    ])
    assert [c.chunk.chunk_id for c in result.accepted] == ["good"]
    assert len(result.rejected) == 5


def test_duplicate_trace_retains_original_signals_and_text() -> None:
    result = validate_candidates([
        _valid_item(chunk_id="C1", text="Sick leave"),
        _valid_item(chunk_id="C2", text=" Sick  leave ", vector_score=0.95),
    ])
    duplicate = result.exact_duplicates[0].duplicate_chunk
    assert duplicate is not None
    assert duplicate.text == " Sick  leave "
    assert duplicate.signals.vector_score == 0.95


@pytest.mark.parametrize("limit", [-1, 0.5, True])
def test_invalid_comparison_budget_is_rejected(limit: object) -> None:
    with pytest.raises(ValueError, match="max_similarity_pairs"):
        ComponentDConfig(max_similarity_pairs=limit)

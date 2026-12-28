"""Deterministic integrity and resource-bound regression properties."""
import random
from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import EvidenceStatus, ProcessingStatus
from component_d.pipeline import assess_component_c
from component_d.stages.stage1_validation import ValidationCompleteness, normalize_text, validate_candidates


def row(**overrides):
    return {"chunk_id": "c", "document_id": "d", "document_version": "v1",
            "text": "Employees receive 20 days.", "page_number": 2, "parent_id": "p",
            "section_path": ["Benefits"], "metadata": {}, "provenance": {}, **overrides}


def fingerprint(**overrides):
    return validate_candidates([row(**overrides)], ComponentDConfig(max_similarity_pairs=0)).accepted[0].fingerprints


def test_hash_domains_and_normalization_are_distinct():
    a = fingerprint(text="Café  policy\r\nArea m²")
    b = fingerprint(text="Cafe\u0301\tpolicy\nArea m²")
    assert a.raw_content != b.raw_content
    assert a.normalized_content == b.normalized_content
    assert a.chunk_identity == b.chunk_identity
    assert len({a.raw_content, a.normalized_content, a.document_identity, a.version_identity, a.chunk_identity}) == 5
    assert a == fingerprint(text="Café  policy\r\nArea m²")


@pytest.mark.parametrize("text", ["Employees receive 21 days.", "Employees do not receive 20 days.",
                                 "Employees receive 20 days", "Area m²", "Area m2"])
def test_logical_and_technical_differences_never_hash_as_equal(text):
    base = fingerprint(text="Employees receive 20 days.")
    changed = fingerprint(text=text)
    assert base.raw_content != changed.raw_content
    assert base.normalized_content != changed.normalized_content


def test_identity_hashes_scope_document_version_and_chunk():
    a, b, c, d = (fingerprint(), fingerprint(document_version="v2"),
                   fingerprint(chunk_id="c2"), fingerprint(document_id="d2"))
    assert a.raw_content == b.raw_content == c.raw_content == d.raw_content
    assert a.document_identity == b.document_identity == c.document_identity != d.document_identity
    assert a.version_identity == c.version_identity != b.version_identity
    assert len({x.chunk_identity for x in (a, b, c, d)}) == 4
    assert fingerprint(document_id="ab", document_version="c").version_identity != fingerprint(
        document_id="a", document_version="bc").version_identity


def test_distinct_locations_and_parent_links_survive_similarity():
    rows = [row(), row(chunk_id="c2", page_number=3, parent_id="p2"),
            row(document_version="v2"), row(document_id="other"),
            row(chunk_id="c3", text="Employees do not receive 20 days.")]
    result = validate_candidates(rows, ComponentDConfig(semantic_flag_threshold=0.3))
    assert len(result.accepted) == len(rows) and not result.exact_duplicates
    assert result.similarity_flags
    assert [x.chunk.text for x in result.accepted] == [r["text"] for r in rows]
    assert result.accepted[1].chunk.parent_id == "p2"


@pytest.mark.parametrize("overrides,reason", [
    ({"text": "\r\n \t"}, "empty_text"), ({"document_id": ""}, "invalid_document_id"),
    ({"chunk_id": None}, "invalid_chunk_id"), ({"document_version": " "}, "invalid_document_version"),
    ({"vector_score": float("inf")}, "invalid_retrieval_signal"),
    ({"keyword_score": float("nan")}, "invalid_retrieval_signal"),
    ({"vector_score": True}, "invalid_retrieval_signal"), ({"fused_rank": "1"}, "invalid_retrieval_signal"),
    ({"page_number": True}, "invalid_page_number"), ({"parent_id": "  "}, "invalid_parent_identity"),
    ({"section_path": ["\ud800"]}, "invalid_unicode"),
    ({"provenance": {"document_version": "v2"}}, "identity_metadata_mismatch"),
])
def test_malformed_records_propagate_incompleteness(overrides, reason):
    result = validate_candidates([row(**overrides), row(chunk_id="good")])
    assert result.completeness is ValidationCompleteness.INCOMPLETE
    assert result.rejected[0].reason == reason
    assert result.accepted[0].chunk.chunk_id == "good"


def test_optional_metadata_degrades_and_omission_is_harmless():
    assert validate_candidates([row(metadata=None)]).completeness is ValidationCompleteness.COMPLETE
    result = validate_candidates([row(metadata={"bad": float("nan")})])
    assert result.completeness is ValidationCompleteness.DEGRADED
    assert result.accepted[0].chunk.text == row()["text"]
    assert not result.rejected


def test_input_limits_and_metadata_bounds():
    cfg = replace(ComponentDConfig(), max_candidate_count=2, max_chunk_chars=30,
                  max_total_text_chars=100, max_metadata_nodes=5, max_metadata_chars=12)
    with pytest.raises(ValueError, match="max_candidate_count"):
        validate_candidates([row()] * 3, cfg)
    with pytest.raises(ValueError, match="max_total_text_chars"):
        validate_candidates([row(text="x" * 101)], cfg)
    result = validate_candidates([row(text="x" * 31), row(chunk_id="ok", metadata={"a": list(range(1000))})], cfg)
    assert result.rejected[0].reason == "oversized_text"
    assert result.completeness is ValidationCompleteness.INCOMPLETE
    assert result.accepted[0].chunk.metadata == {}
    assert validate_candidates([row(provenance={"a": "x" * 20})], cfg).rejected[0].reason == "invalid_metadata"


def test_parent_cycles_are_reported_within_version_only():
    result = validate_candidates([row(chunk_id="a", parent_id="b"), row(chunk_id="b", parent_id="a"),
                                  row(chunk_id="a", document_version="v2", parent_id="b")])
    assert sum(w.startswith("integrity:parent_cycle:") for w in result.warnings) == 1
    assert len(result.accepted) == 3


def test_seeded_properties_and_comparison_budget():
    rng = random.Random(941)
    alphabet = "ab é東京²\u0301\t\r\n🙂012 not"
    for _ in range(80):
        text = "X" + "".join(rng.choice(alphabet) for _ in range(rng.randrange(1, 50)))
        assert normalize_text(normalize_text(text)) == normalize_text(text)
        assert fingerprint(text=text) == fingerprint(text=text)
    cfg = replace(ComponentDConfig(), max_similarity_pairs=3)
    rows = [row(chunk_id=f"c{i}", text=f"Policy number {i}.") for i in range(50)]
    a, b = validate_candidates(rows, cfg), validate_candidates(rows, cfg)
    assert a.similarity_flags == b.similarity_flags
    assert [x.fingerprints for x in a.accepted] == [x.fingerprints for x in b.accepted]
    assert a.metrics.similarity_comparisons == 3
    assert a.metrics.similarity_pairs_skipped == 50 * 49 // 2 - 3


def test_oversized_evidence_reaches_p0_completeness_gate():
    cfg = replace(ComponentDConfig(), max_chunk_chars=30)
    result = assess_component_c(dict(query_id="r", original_query="days", results=[row(text="x" * 31)]), cfg)
    assert result.processing_status is ProcessingStatus.OK
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert result.decision_details["validation_rejections"] == {"oversized_text": 1}
    assert result.decision_details["analysis_incomplete"] is True

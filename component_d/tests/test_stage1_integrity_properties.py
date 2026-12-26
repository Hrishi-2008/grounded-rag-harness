"""Stage 1 integrity regressions and seeded generative properties (stdlib only)."""
from __future__ import annotations

import random
import unicodedata

import pytest

from component_d.config import ComponentDConfig
from component_d.stages.stage1_validation import normalize_text, validate_candidates


def item(**changes):
    value = dict(chunk_id="c", document_id="d", document_version="v1",
                 text="Paid leave is 20 days.\nSecond line.", page_number=2,
                 parent_id="p", section_path=["Benefits"],
                 metadata={"type": "policy"}, provenance={"source": "handbook"})
    value.update(changes)
    return value


def test_distinct_citation_and_parent_references_are_never_collapsed():
    result = validate_candidates([item(), item(chunk_id="c2", parent_id="p2"),
                                  item(document_version="v2"), item(document_id="d2")])
    assert len(result.accepted) == 4
    assert not result.exact_duplicates
    assert {(x.chunk.document_id, x.chunk.document_version, x.chunk.chunk_id)
            for x in result.accepted} == {("d", "v1", "c"), ("d", "v1", "c2"),
                                           ("d", "v2", "c"), ("d2", "v1", "c")}


@pytest.mark.parametrize("change", [dict(text="Different text"), dict(parent_id="p2"),
    dict(page_number=3), dict(provenance={"source": "other"}), dict(metadata={"type": "draft"})])
def test_conflicting_same_identity_rejects_all_observations(change):
    result = validate_candidates([item(), item(**change), item(), item(chunk_id="other")])
    assert [x.chunk.chunk_id for x in result.accepted] == ["other"]
    assert [(r.index, r.reason) for r in result.rejected] == [
        (0, "conflicting_identity"), (1, "conflicting_identity"), (2, "conflicting_identity")]


@pytest.mark.parametrize("changes,reason", [
    ({"text": "a\x00b"}, "corrupt_text"), ({"text": "a\ud800b"}, "invalid_unicode"),
    ({"chunk_id": " c"}, "invalid_identity"),
    ({"provenance": {"document_version": "v2"}}, "identity_metadata_mismatch"),
    ({"metadata": {"chunk_id": "other"}}, "identity_metadata_mismatch"),
    ({"provenance": {"score": float("nan")}}, "invalid_metadata"),
    ({"provenance": {"nested": {1: "bad key"}}}, "invalid_metadata"),
    ({"provenance": {"bad": object()}}, "invalid_metadata"),
    ({"provenance": {"bad": "\ud800"}}, "invalid_metadata"),
])
def test_malformed_records_are_isolated(changes, reason):
    result = validate_candidates([item(**changes), item(chunk_id="valid")])
    assert [r.reason for r in result.rejected] == [reason]
    assert [a.chunk.chunk_id for a in result.accepted] == ["valid"]


def test_cyclic_metadata_is_rejected_and_suspicious_text_is_preserved():
    cyclic = {}
    cyclic["self"] = cyclic
    result = validate_candidates([item(provenance=cyclic), item(chunk_id="ok", text="OCR \ufffd text")])
    assert result.rejected[0].reason == "invalid_metadata"
    assert result.accepted[0].chunk.text == "OCR \ufffd text"
    assert "integrity:suspicious_text:ok" in result.warnings


def test_seeded_unicode_properties_preserve_originals_and_versions():
    rng = random.Random(731)
    alphabet = "abc é東京²\u0301\t\n🙂"
    for _ in range(200):
        raw = "X" + "".join(rng.choice(alphabet) for _ in range(rng.randrange(1, 60)))
        normalized = normalize_text(raw)
        assert normalize_text(normalized) == normalized
        assert normalized == unicodedata.normalize("NFKC", normalized)
        result = validate_candidates([item(text=raw), item(text=raw, document_version="v2"),
                                      item(text=raw, sub_query_ids=["q2"])],
                                     ComponentDConfig(max_similarity_pairs=0))
        assert [a.chunk.text for a in result.accepted] == [raw, raw]
        assert [a.chunk.document_version for a in result.accepted] == ["v1", "v2"]
        assert len(result.exact_duplicates) == 1
        assert result.metrics.similarity_comparisons == 0


def test_large_pool_obeys_comparison_budget_and_retains_all_references():
    calls = []
    records = [item(chunk_id=f"c{i}", document_id=f"d{i}") for i in range(1200)]
    result = validate_candidates(records, ComponentDConfig(max_similarity_pairs=7),
                                 similarity_fn=lambda a, b: calls.append((a, b)) or 1.0)
    assert len(result.accepted) == 1200
    assert len(calls) == result.metrics.similarity_comparisons == 7
    assert result.metrics.similarity_pairs_skipped == 1200 * 1199 // 2 - 7
    assert result.similarity_flags[0].document_a_id == "d0"
    assert result.similarity_flags[0].document_b_id == "d1"

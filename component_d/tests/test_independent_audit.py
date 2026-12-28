from dataclasses import replace
from threading import Barrier, Lock

import pytest

from component_d.adapters import accumulate_evidence
from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, EvidenceStatus, ProcessingStatus
from component_d.pipeline import assess
from component_d.optimization import OptimizationRuntime, TransientProviderError
from component_d.stages.evidence_models import RelationScores, SupportJudgment
from component_d.stages.stage1_validation import validate_candidates
from component_d.stages.stage2_reranking import rerank
from component_d.stages.stage5_conflicts import analyze_evidence


def chunk(id, doc, text, **kwargs):
    return CandidateChunk(chunk_id=id, document_id=doc, document_version="v1", text=text, **kwargs)


def request(*chunks, query="sick days"):
    return EvidenceInput(request_id="audit", original_query=query, candidates=chunks)


def test_adaptive_selection_does_not_hide_conflicts():
    chunks = (chunk("a", "d1", "Employees receive 10 sick days."),
              chunk("b", "d2", "Travel expenses require approval."),
              chunk("c", "d3", "Office hours vary by location."),
              chunk("d", "d4", "Employees receive 12 sick days."))
    config = replace(ComponentDConfig(), score_fusion_alpha=1, min_rerank_k=3,
                     rerank_score_gap=0.25, selection_top_k=1, rerank_pool_size=4)
    scores = {c.text: score for c, score in zip(chunks, (1, 0.95, 0.9, 0.1), strict=True)}
    result = assess(request(*chunks), config, relevance_scorer=lambda _, text: scores[text])
    assert result.processing_status is ProcessingStatus.OK
    assert len(result.citations) == 1
    assert any({c["left_id"], c["right_id"]} == {"a", "d"} for c in result.conflicts)
    assert "material_conflict" in result.decision_details["hard_gate_failures"]


def test_overlap_cannot_support_an_undelivered_quote():
    chunks = (chunk("a", "d", "Employees receive ten sick days.", page_number=1),
              chunk("b", "d", "ten sick days. Each year.", page_number=1))
    config = replace(ComponentDConfig(), score_fusion_alpha=1, adaptive_top_k=False,
                     require_registered_sources=False)

    def verify(aspect, candidate):
        if aspect.id == "q1" and candidate.chunk_id == "a":
            return SupportJudgment(status="supported", confidence=1, quote="Employees receive")
        if aspect.id == "q2" and candidate.chunk_id == "b" and "ten sick days." in candidate.text:
            return SupportJudgment(status="supported", confidence=1, quote="ten sick days.")
        return SupportJudgment(status="unsupported", confidence=1)

    result = assess(request(*chunks, query="leave amount; annual frequency"), config,
                    relevance_scorer=lambda _, text: 1 if text.startswith("Employees") else 0.9,
                    support_verifier=verify)
    assert result.processing_status is ProcessingStatus.OK
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert "q2" in result.missing_information
    assert "Each year." in result.packed_context


def test_refinement_keeps_document_local_chunk_ids_distinct():
    first = request(chunk("local", "d1", "First policy."))
    second = request(chunk("local", "d2", "Second policy."))
    assert [c.document_id for c in accumulate_evidence(first, second).candidates] == ["d1", "d2"]


def test_refinement_rejects_conflicting_content_at_same_reference():
    with pytest.raises(ValueError, match="Conflicting content"):
        accumulate_evidence(request(chunk("a", "d", "First policy.")),
                            request(chunk("a", "d", "Changed policy.")))


def test_claim_truncation_is_reported_as_incomplete():
    config = replace(ComponentDConfig(), max_claims_per_chunk=1, require_registered_sources=False)
    result = assess(request(chunk("a", "d", "Employees receive 10 days. Travel requires approval.")),
                    config, support_verifier=lambda a, c: SupportJudgment(
                        status="supported", confidence=1, quote="Employees receive 10 days."))
    assert result.processing_status is ProcessingStatus.OK
    assert result.decision_details["analysis_incomplete"] is True
    assert result.evidence_status is not EvidenceStatus.SUFFICIENT


def test_numeric_check_remains_active_with_neutral_nli():
    class NeutralNLI:
        def classify(self, pairs):
            return [RelationScores(entailment=0.05, contradiction=0.05, neutral=0.9) for _ in pairs]

    chunks = [chunk("a", "d1", "Employees receive 10 sick days."),
              chunk("b", "d2", "Employees receive 12 sick days.")]
    report = analyze_evidence(rerank("sick days", validate_candidates(chunks).accepted), nli=NeutralNLI())
    assert len(report.conflicts) == 1
    assert report.comparisons[0].relation == "contradiction"


def test_batch_reranking_uses_bounded_parallel_workers():
    barrier, lock = Barrier(2), Lock()

    class Scorer:
        active = 0
        peak = 0

        def score_batch(self, query, passages):
            with lock:
                self.active += 1
                self.peak = max(self.peak, self.active)
            barrier.wait(timeout=5)
            with lock:
                self.active -= 1
            return [0.8] * len(passages)

    config = replace(ComponentDConfig(), rerank_batch_size=1, max_parallel_workers=2,
                     adaptive_top_k=False)
    chunks = [chunk(str(i), str(i), f"Policy {i}.") for i in range(4)]
    scorer = Scorer()
    result = rerank("policy", validate_candidates(chunks).accepted, config,
                    scorer=scorer, runtime=OptimizationRuntime(config))
    assert len(result) == 4
    assert scorer.peak == 2


def test_extractive_support_does_not_require_abstraction():
    calls = []
    config = replace(ComponentDConfig(), max_context_tokens=13, reserved_tokens_for_instructions=0,
                     reserved_tokens_for_generation=0, enable_abstractive_compression=True,
                     require_registered_sources=False)
    result = assess(request(chunk("a", "d", "Background details are extensive. Sick days are ten.")),
                    config, compressor=lambda *args: calls.append(args) or "rewritten",
                    compression_validator=lambda *_: True,
                    support_verifier=lambda a, c: SupportJudgment(
                        status="supported", confidence=1, quote="Sick days are ten."))
    assert result.processing_status is ProcessingStatus.OK
    assert "Sick days are ten." in result.packed_context
    assert not calls


def test_compression_provider_retries_transient_failure():
    attempts = []

    def compress(text, budget):
        attempts.append(text)
        if len(attempts) == 1:
            raise TransientProviderError("temporary")
        return "Sick days are ten."

    config = replace(ComponentDConfig(), max_context_tokens=13, reserved_tokens_for_instructions=0,
                     reserved_tokens_for_generation=0, enable_abstractive_compression=True,
                     retry_backoff_seconds=0)
    result = assess(request(chunk("a", "d", "Background details are extensive. Sick days are ten.")),
                    config, compressor=compress, compression_validator=lambda *_: True)
    assert result.processing_status is ProcessingStatus.OK
    assert len(attempts) == 2
    assert result.decision_details["execution_metrics"]["compression"]["retries"] == 1


def test_pool_cap_prevents_unqualified_sufficiency():
    config = replace(ComponentDConfig(), rerank_pool_size=1, min_rerank_k=1,
                     require_registered_sources=False)
    chunks = (chunk("a", "d1", "Employees receive 10 sick days."),
              chunk("b", "d2", "Employees receive 12 sick days."))
    result = assess(request(*chunks), config, support_verifier=lambda a, c: SupportJudgment(
        status="supported", confidence=1, quote=c.text))
    assert result.processing_status is ProcessingStatus.OK
    assert result.evidence_status is not EvidenceStatus.SUFFICIENT
    assert result.decision_details["analysis_incomplete"] is True
    assert result.decision_details["ranked_pool_truncated"] is True
    assert "reranking:conflict_pool_truncated" in result.warnings

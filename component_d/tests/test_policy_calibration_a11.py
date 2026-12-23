from dataclasses import replace
from datetime import date

import pytest
from pydantic import ValidationError

from component_d.calibration import CalibrationExample, MonotonicCalibration, evaluate_split, fit_monotonic
from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, EvidenceStatus as S, ProcessingStatus
from component_d.evaluate_calibration import synthetic_split
from component_d.pipeline import assess
from component_d.stages.evidence_models import RankedEvidence, SourceRecord, SupportJudgment
from component_d.stages.stage4_authority import AuthorityPolicy, assess_authority
from component_d.stages.stage7_context import TokenizerCounter, count_tokens, pack_context
from component_d.stages.stage8_packaging import decide_status, package_evidence
from component_d.stages.stage6_coverage import assess_coverage, plan_coverage


def ranked(doc="d", version="v1", text="Employees receive 10 days.", **kwargs):
    chunk = CandidateChunk(chunk_id=doc + version, document_id=doc, document_version=version, text=text, **kwargs)
    return RankedEvidence(chunk=chunk, relevance=1, reranker_score=1, upstream_score=1)


def cfg(**kw):
    return replace(ComponentDConfig(), reserved_tokens_for_instructions=0,
                   reserved_tokens_for_generation=0, **kw)


def test_policy_ranking_registry_and_declarations_are_separate():
    policy = AuthorityPolicy("team-example", {"primary": 1, "secondary": 2}, reference="review-123")
    a = ranked("a", metadata={"authority_level": "primary"}, provenance={"authority_level": "secondary"})
    b = ranked("b", metadata={"authority_level": "primary"})
    registry = {("a", "v1"): SourceRecord(document_id="a", document_version="v1", authority_level="secondary"),
                ("b", "v1"): SourceRecord(document_id="b", document_version="v1", authority_level="primary")}
    result = assess_authority([a, b, ranked("unknown", metadata={"authority_level": "primary"})],
                              registry=registry, policy=policy)
    assert [e.level for e in result] == ["primary", "secondary", "unknown"]
    assert set(result[1].authority_warnings) == {"conflicting_declarations", "declaration_registry_mismatch",
                                               "timestamps_missing"}
    assert result[2].registry_status == "unregistered"
    assert result[0].policy_status == "referenced"
    assert assess_authority([a])[0].policy_status == "provisional"


def test_age_missing_invalid_and_version_boundaries():
    policy = AuthorityPolicy("example", {"primary": 1}, max_age_days=10)
    records = {("d", "v1"): SourceRecord(document_id="d", document_version="v1", authority_level="primary",
                                          published_on=date(2025, 1, 1), effective_from=date(2025, 1, 1)),
               ("d", "v2"): SourceRecord(document_id="d", document_version="v2", authority_level="primary")}
    items = assess_authority([ranked(version="v1"), ranked(version="v2")], registry=records,
                             policy=policy, as_of=date(2025, 1, 11))
    assert [e.recency for e in items] == ["current", "unknown"]
    assert "timestamps_missing" in items[1].authority_warnings
    assert assess_authority([ranked()], registry=records, policy=policy, as_of=date(2025, 1, 12))[0].recency == "stale"
    with pytest.raises(ValidationError):
        SourceRecord(document_id="d", document_version="v1", authority_level="primary", published_on="not-a-date")
    with pytest.raises(ValueError):
        AuthorityPolicy("bad", {"primary": -1})
    with pytest.raises(ValueError):
        AuthorityPolicy("bad", {"primary": 1}, max_age_days=-1)


def test_equal_authority_versions_do_not_discard_conflicts():
    policy = AuthorityPolicy("example", {"primary": 1, "peer": 1})
    a, b = ranked(version="v1"), ranked(version="v2", text="Employees receive 12 days.")
    registry = {("d", v): SourceRecord(document_id="d", document_version=v, authority_level=level)
                for v, level in (("v1", "primary"), ("v2", "peer"))}
    request = EvidenceInput(request_id="r", original_query="days", candidates=(a.chunk, b.chunk))
    result = assess(request, source_registry=registry, authority_policy=policy)
    assert result.processing_status is ProcessingStatus.OK
    assert len(result.conflicts) == 1 and len(result.provenance_summary["sources"]) == 2
    assert "material_conflict" in result.decision_details["hard_gate_failures"]


def test_tokenizer_injection_prompt_overhead_and_exact_boundary():
    class Chars:
        def encode(self, text, **kwargs):
            return list(text)
    counter = TokenizerCounter(Chars())
    assert counter("a b") == 3 and count_tokens("a b") == 2
    renderer = lambda q, c: "SYSTEM|" + q + "|" + c + "|END"
    evidence = assess_authority([ranked(text="Sick days are ten.")])
    big = pack_context(evidence, cfg(max_context_tokens=200), token_counter=counter,
                       query="q", prompt_renderer=renderer)
    exact = len(renderer("q", big.text)) + 5
    config = replace(cfg(max_context_tokens=exact), reserved_tokens_for_generation=5)
    packed = pack_context(evidence, config, token_counter=counter, query="q", prompt_renderer=renderer)
    assert packed.text == big.text and packed.token_usage["prompt"] + 5 == exact
    assert packed.prompt_count_mode == "rendered"
    smaller = pack_context(evidence, replace(config, max_context_tokens=exact - 1), token_counter=counter,
                           query="q", prompt_renderer=renderer)
    assert smaller.token_usage["prompt"] + 5 <= exact - 1
    assert pack_context(evidence).token_count_mode == "approximate"
    with pytest.raises(ValueError, match="Rendered prompt"):
        pack_context([], cfg(max_context_tokens=3), token_counter=counter, prompt_renderer=renderer)


@pytest.mark.parametrize("bad", [-1, True, 1.5, float("nan")])
def test_invalid_tokenizer_results_fail(bad):
    with pytest.raises(ValueError, match="Token counter"):
        pack_context([], token_counter=lambda _: bad)


def test_conflict_not_compressed_and_gate_survives_context_loss():
    a = ranked("a", text="Employees receive 10 days.")
    b = ranked("b", text="Employees receive 12 days.")
    request = EvidenceInput(request_id="r", original_query="days", candidates=(a.chunk, b.chunk))
    result = assess(request, cfg(max_context_tokens=8, require_registered_sources=False),
                    support_verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote=c.text))
    assert result.evidence_status is S.INSUFFICIENT
    assert "material_conflict" in result.decision_details["hard_gate_failures"]
    assert any("conflict_omitted" in w for w in result.warnings)
    assert len(result.provenance_summary["sources"]) == 2


def test_discarded_support_cannot_pass_packaging_gate():
    evidence = assess_authority([ranked()])
    coverage = assess_coverage(plan_coverage("days"), evidence,
        verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote="10 days"))
    context = pack_context(evidence).model_copy(update={"items": (), "text": ""})
    result = package_evidence("r", evidence, coverage, (), context, cfg(require_registered_sources=False),
                              calibrator=lambda _: 1)
    assert result.evidence_status is S.INSUFFICIENT
    assert "missing_mandatory_requirements" in result.decision_details["hard_gate_failures"]


@pytest.mark.parametrize(("score", "expected"), [
    (0, S.INSUFFICIENT), (.449999, S.INSUFFICIENT), (.45, S.CONDITIONALLY_SUFFICIENT),
    (.749999, S.CONDITIONALLY_SUFFICIENT), (.75, S.SUFFICIENT), (1, S.SUFFICIENT)])
def test_decision_threshold_boundaries_and_hard_gates(score, expected):
    config = ComponentDConfig()
    assert decide_status(score, (), True, config) is expected
    assert decide_status(score, ("material_conflict",), True, config) is S.INSUFFICIENT
    assert decide_status(1, (), False, config) is S.CONDITIONALLY_SUFFICIENT


def test_reference_gate_and_calibration_configuration():
    evidence = assess_authority([ranked()], registry={
        ("d", "v1"): SourceRecord(document_id="d", document_version="v1", authority_level="approved")})
    coverage = assess_coverage(plan_coverage("days"), evidence,
        verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote="10 days"))
    config = cfg(require_authority_policy_reference=True)
    result = package_evidence("r", evidence, coverage, (), pack_context(evidence), config, calibrator=lambda _: 1)
    assert result.evidence_status is S.INSUFFICIENT
    assert result.decision_details["decision_thresholds"]["sufficient"] == .75
    for x, y in [((0, 1), (1, 0)), ((0, 0), (0, 1)), ((0, 1), (0, float("nan")))]:
        with pytest.raises(ValueError):
            MonotonicCalibration("bad", x, y)
    with pytest.raises(ValueError):
        replace(config, conditional_score_threshold=.9, sufficient_score_threshold=.5)


def test_calibration_split_is_disjoint_and_gates_remain_authoritative():
    train, holdout = synthetic_split()
    result = evaluate_split(train, holdout, ComponentDConfig(), "test")
    assert result["fit_cases"] == 7
    assert result["calibrated"]["cases"] == 8
    assert result["calibrated"]["false_sufficient_rate"] == 0
    with pytest.raises(ValueError, match="disjoint"):
        evaluate_split(train, [train[0]], ComponentDConfig(), "test")
    with pytest.raises(ValueError, match="eligible"):
        fit_monotonic([train[-1]], "test")
    with pytest.raises(ValueError):
        CalibrationExample("x", float("inf"), S.SUFFICIENT, (), True)


def test_prompt_renderer_cannot_omit_context_and_packaging_checks_rendering():
    evidence = assess_authority([ranked()])
    with pytest.raises(ValueError, match="preserve the context"):
        pack_context(evidence, prompt_renderer=lambda q, c: "prompt only")
    coverage = assess_coverage(plan_coverage("days"), evidence,
        verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote="10 days"))
    context = pack_context(evidence).model_copy(update={"text": "different rendered context"})
    with pytest.raises(ValueError, match="citation items"):
        package_evidence("r", evidence, coverage, (), context)


@pytest.mark.parametrize(("confidence", "covered"), [(.799999, False), (.8, True), (1, True)])
def test_support_confidence_boundary(confidence, covered):
    evidence = assess_authority([ranked()])
    coverage = assess_coverage(plan_coverage("days"), evidence, verifier=lambda a, c:
        SupportJudgment(status="supported", confidence=confidence, quote="10 days"))
    assert bool(coverage.covered) is covered


def test_calibration_cannot_override_missing_provenance_and_changes_are_auditable():
    evidence = assess_authority([ranked()])
    coverage = assess_coverage(plan_coverage("days"), evidence,
        verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote="10 days"))
    context = pack_context(evidence)
    result = package_evidence("r", evidence, coverage, (), context, calibrator=lambda _: 1)
    assert result.evidence_status is S.INSUFFICIENT
    assert "source_requirements_unmet" in result.decision_details["hard_gate_failures"]
    assert result.decision_details["calibrator_applied"] is True
    assert result.decision_details["calibrated"] is False
    valid = assess_authority([ranked()], registry={
        ("d", "v1"): SourceRecord(document_id="d", document_version="v1", authority_level="approved")})
    low = package_evidence("r", valid, coverage, (), context, calibrator=lambda _: .1)
    mid = package_evidence("r", valid, coverage, (), context, calibrator=lambda _: .5)
    assert low.evidence_status is S.INSUFFICIENT
    assert mid.evidence_status is S.CONDITIONALLY_SUFFICIENT


def test_extractive_fallback_keeps_source_reference_after_compressor_failure():
    evidence = assess_authority([ranked(text="Unrelated introduction. Employees receive 10 days.")])
    result = pack_context(evidence, cfg(max_context_tokens=13, enable_abstractive_compression=True),
        query="days", compressor=lambda *_: "invented", compression_validator=lambda *_: False)
    assert "invented" not in result.text
    assert result.items[0].citation.document_id == "d"
    assert "context:abstractive_rejected" in result.warnings


def test_compression_cannot_hide_mandatory_evidence():
    chunk = ranked(text="Background details are extensive. Employees receive 10 days.").chunk
    request = EvidenceInput(request_id="r", original_query="days", candidates=(chunk,))
    def verify(a, c):
        return (SupportJudgment(status="supported", confidence=1, quote="10 days")
                if "10 days" in c.text else SupportJudgment(status="unknown", confidence=0))
    result = assess(request, cfg(max_context_tokens=30, enable_abstractive_compression=True,
                                 require_registered_sources=False), token_counter=len,
                    support_verifier=verify, compressor=lambda *_: "Summary.",
                    compression_validator=lambda *_: True)
    assert result.processing_status is ProcessingStatus.OK
    assert result.evidence_status is S.INSUFFICIENT
    assert "missing_mandatory_requirements" in result.decision_details["hard_gate_failures"]


def test_missing_conflict_report_cannot_be_unqualified():
    evidence = assess_authority([ranked()])
    coverage = assess_coverage(plan_coverage("days"), evidence,
        verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote="10 days"))
    result = package_evidence("r", evidence, coverage, (), pack_context(evidence),
                              cfg(require_registered_sources=False), calibrator=lambda _: 1)
    assert result.evidence_status is S.CONDITIONALLY_SUFFICIENT
    assert result.decision_details["analysis_incomplete"]

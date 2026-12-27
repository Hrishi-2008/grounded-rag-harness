"""Plan requirements and assess evidence-backed support for each one."""
from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable, Sequence
from graphlib import CycleError, TopologicalSorter
from itertools import islice
from numbers import Integral, Real
from typing import Protocol

from ..config import ComponentDConfig
from ..contracts import CandidateChunk
from .evidence_models import (
    AuthorityEvidence, ConflictReport, Coverage, CoverageCell, QueryAspect, SupportJudgment,
)
from .stage5_conflicts import NLIProvider, _validated_scores

SupportVerifier = Callable[[QueryAspect, CandidateChunk], SupportJudgment]


class BatchSupportVerifier(Protocol):
    def assess_batch(self, pairs: Sequence[tuple[QueryAspect, CandidateChunk]]) -> Sequence[SupportJudgment]: ...


class NLISupportVerifier:
    """Validate requirements using caller-provided declarative hypotheses.

    Questions need a task-appropriate hypothesis conversion. The builder may
    return None when it cannot produce a valid hypothesis.
    """

    def __init__(self, nli: NLIProvider, hypothesis_builder: Callable[[QueryAspect], str | None],
                 threshold: float = 0.8) -> None:
        if not 0 <= threshold <= 1:
            raise ValueError("Support threshold must be between 0 and 1")
        self.nli, self.builder, self.threshold = nli, hypothesis_builder, threshold

    def assess_batch(self, pairs: Sequence[tuple[QueryAspect, CandidateChunk]]) -> Sequence[SupportJudgment]:
        hypotheses = [self.builder(aspect) for aspect, _ in pairs]
        active = [(i, chunk.text, hypothesis) for i, ((_, chunk), hypothesis)
                  in enumerate(zip(pairs, hypotheses, strict=True)) if hypothesis]
        scores = _validated_scores(self.nli, [(text, hypothesis) for _, text, hypothesis in active]) if active else []
        results = [SupportJudgment(status="unknown", confidence=0) for _ in pairs]
        for (i, text, _), score in zip(active, scores, strict=True):
            if score.entailment >= self.threshold:
                results[i] = SupportJudgment(status="supported", confidence=score.entailment, quote=text)
            elif score.contradiction >= self.threshold:
                results[i] = SupportJudgment(status="contradicted", confidence=score.contradiction, quote=text)
            else:
                results[i] = SupportJudgment(status="unknown", confidence=score.neutral)
        return results


class LocalQASupportVerifier:
    """Optional local extractive QA provider with an explicit no-answer threshold.

    QA scores require task-specific calibration. A span is evidence of a
    possible answer, and does not establish authority or resolve conflicts.
    """

    def __init__(self, model_path: str, *, threshold: float, device: int = -1) -> None:
        from pathlib import Path
        if not Path(model_path).is_dir():
            raise ValueError("QA model directory does not exist")
        if not 0 < threshold <= 1:
            raise ValueError("QA threshold must be in (0, 1]")
        from transformers import AutoModelForQuestionAnswering, AutoTokenizer, pipeline

        tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
        model = AutoModelForQuestionAnswering.from_pretrained(model_path, local_files_only=True)
        self.qa = pipeline("question-answering", model=model, tokenizer=tokenizer, device=device)
        self.threshold = threshold

    def assess_batch(self, pairs: Sequence[tuple[QueryAspect, CandidateChunk]]) -> Sequence[SupportJudgment]:
        results = []
        for aspect, chunk in pairs:
            answer = self.qa(question=aspect.text, context=chunk.text, handle_impossible_answer=True)
            score, start, end = answer["score"], answer["start"], answer["end"]
            if (isinstance(score, bool) or not isinstance(score, Real) or not 0 <= score <= 1
                    or isinstance(start, bool) or isinstance(end, bool)
                    or not isinstance(start, Integral) or not isinstance(end, Integral)
                    or not 0 <= start <= end <= len(chunk.text)):
                raise ValueError("Invalid QA result")
            score, start, end = float(score), int(start), int(end)
            quote = chunk.text[start:end]
            if quote and quote == answer.get("answer") and score >= self.threshold:
                results.append(SupportJudgment(status="supported", confidence=score, quote=quote))
            else:
                results.append(SupportJudgment(status="unknown", confidence=score))
        return results


def plan_coverage(query: str) -> tuple[QueryAspect, ...]:
    """Split explicit questions and flag unresolved coordination for review."""
    parts = [part.strip() for part in re.split(
        r"[?;]+|\s+and\s+(?=(?:how|what|when|where|who|why|which)\b)", query,
        flags=re.IGNORECASE) if part.strip()]
    if len(parts) > 128:
        raise ValueError("At most 128 requirements are supported")
    result = []
    for i, part in enumerate(parts, 1):
        optional = bool(re.match(r"^optional\s*:", part, re.IGNORECASE))
        text = re.sub(r"^optional\s*:\s*", "", part, flags=re.IGNORECASE)
        lower = text.casefold()
        intent = next((name for prefix, name in (
            ("how many", "quantity"), ("how much", "quantity"), ("when", "time"),
            ("where", "location"), ("who", "person"), ("why", "reason"),
            ("compare", "comparison"), ("how", "procedure"),
        ) if lower.startswith(prefix)), "information")
        entities = tuple(dict.fromkeys(re.findall(r'"([^"]+)"|\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\b', text)))
        names = tuple(a or b for a, b in entities)
        # Avoid treating a coordinated request as fully answered when the
        # individual requirements cannot be separated reliably by these rules.
        unquoted = re.sub(r'"[^"]*"', "", text)
        coordinated = bool(re.search(r"\b(?:and|or)\b", unquoted, re.IGNORECASE))
        temporal = tuple(re.findall(r"\b(?:in|during|as of|before|after|until|since)\s+\d{4}(?:-\d{2}-\d{2})?\b", text, re.I))
        numerical = tuple(re.findall(r"\b(?:at least|at most|up to|more than|less than)\s+\d+(?:\.\d+)?\s*\w*", text, re.I))
        conditions = tuple(re.findall(r"\b(?:if|unless|except|provided that)\b[^?;]+", text, re.I))
        result.append(QueryAspect(id=f"q{i}", text=text, mandatory=not optional,
                                  intent=intent, entities=names, requires_decomposition=coordinated,
                                  original_query=query, temporal_constraints=temporal,
                                  numerical_constraints=numerical, conditions=conditions,
                                  expected_evidence=intent))
    return tuple(result)


def _schedule(aspects, chunks, budget):
    """Round-robin mandatory requirements first, preserving evidence rank."""
    for mandatory in (True, False):
        active = deque((a, iter(chunks)) for a in aspects if a.mandatory == mandatory)
        while active and budget:
            aspect, stream = active.popleft()
            chunk = next(stream, None)
            if chunk is not None:
                yield aspect, chunk
                budget -= 1
                active.append((aspect, stream))


def _constraints_observed(aspect: QueryAspect, quote: str) -> bool:
    """Conservative checks for explicit bounds and years, not general entailment."""
    for constraint in aspect.temporal_constraints:
        year = re.search(r"\b\d{4}\b", constraint)
        if not year or not re.search(rf"\b{year.group()}\b", quote):
            return False
    for constraint in aspect.numerical_constraints:
        bound = re.fullmatch(r"(at least|at most|up to|more than|less than)\s+(\d+(?:\.\d+)?)\s*(\w*)",
                             constraint.strip(), re.I)
        if not bound:
            return False
        unit = bound[3].casefold().rstrip("s")
        values = re.finditer(r"\b(\d+(?:\.\d+)?)\s*(\w*)", quote)
        def meets(match):
            if unit and match[2].casefold().rstrip("s") != unit:
                return False
            value, target = float(match[1]), float(bound[2])
            return {"at least": value >= target, "at most": value <= target, "up to": value <= target,
                    "more than": value > target, "less than": value < target}[bound[1].casefold()]
        if not any(meets(m) for m in values):
            return False
    return True


def assess_coverage(
    aspects: Sequence[QueryAspect], evidence: Sequence[AuthorityEvidence], *,
    report: ConflictReport | None = None,
    verifier: SupportVerifier | BatchSupportVerifier | None = None,
    config: ComponentDConfig = ComponentDConfig(),
) -> Coverage:
    """Retain a requirement/evidence matrix. Lexical overlap never proves support."""
    if len({a.id for a in aspects}) != len(aspects):
        raise ValueError("Requirement IDs must be unique")
    if len(aspects) > 128:
        raise ValueError("At most 128 requirements are supported")
    ids = {a.id for a in aspects}
    if any(set(a.dependencies) - ids for a in aspects):
        raise ValueError("Unknown requirement dependency")
    try:
        dependency_order = tuple(TopologicalSorter({a.id: a.dependencies for a in aspects}).static_order())
    except CycleError as exc:
        raise ValueError("Cyclic requirement dependencies") from exc
    chunks = [item.ranked.chunk for item in evidence]
    total = len(aspects) * len(chunks)
    pairs = list(_schedule(aspects, chunks, config.max_coverage_pairs))
    contested = {(doc, version, chunk) for conflict in (report.conflicts if report else ())
                 if conflict.material for doc, version, chunk in (
                     (conflict.left_document_id, conflict.left_version, conflict.left_id),
                     (conflict.right_document_id, conflict.right_version, conflict.right_id))}
    matrix = []
    for start in range(0, len(pairs), config.rerank_batch_size):
        batch = pairs[start:start + config.rerank_batch_size]
        if verifier is None:
            judgments = [SupportJudgment(status="unknown", confidence=0) for _ in batch]
        elif hasattr(verifier, "assess_batch"):
            judgments = list(islice(verifier.assess_batch(batch), len(batch) + 1))
        else:
            judgments = [verifier(a, c) for a, c in batch]
        if len(judgments) != len(batch):
            raise ValueError("Support verifier returned an incorrect number of results")
        for (aspect, chunk), judgment in zip(batch, judgments, strict=True):
            if not isinstance(judgment, SupportJudgment):
                raise ValueError("Support verifier must return SupportJudgment")
            status = judgment.status
            if status in ("supported", "partial", "contradicted") and (not judgment.quote or judgment.quote not in chunk.text):
                raise ValueError("Supporting quote must be present in the source chunk")
            if status in ("supported", "contradicted") and judgment.confidence < config.support_confidence_threshold:
                status = "partial"
            if status == "supported" and aspect.requires_decomposition:
                status = "partial"
            if status == "supported" and not _constraints_observed(aspect, judgment.quote):
                status = "partial"
            if status == "supported" and (chunk.document_id, chunk.document_version, chunk.chunk_id) in contested:
                status = "contested"
            matrix.append(CoverageCell(requirement_id=aspect.id, chunk_id=chunk.chunk_id,
                document_id=chunk.document_id, document_version=chunk.document_version,
                status=status, confidence=judgment.confidence, quote=judgment.quote))
    covered, partial, missing = [], [], []
    for aspect in aspects:
        statuses = {cell.status for cell in matrix if cell.requirement_id == aspect.id}
        if "supported" in statuses and not statuses & {"contradicted", "contested"}:
            covered.append(aspect.id)
        else:
            missing.append(aspect.id)
            if statuses & {"partial", "contested", "contradicted"}:
                partial.append(aspect.id)
    contradicted = tuple(a.id for a in aspects if any(c.requirement_id == a.id and
                         c.status in ("contradicted", "contested") for c in matrix))
    covered_set = set(covered)
    by_id = {a.id: a for a in aspects}
    unresolved = {}
    for id in dependency_order:
        missing_deps = tuple(d for d in by_id[id].dependencies if d not in covered_set)
        if missing_deps:
            unresolved[id] = missing_deps
            covered_set.discard(id)
    for id in tuple(covered):
        if id not in covered_set:
            covered.remove(id)
            if id not in missing:
                missing.append(id)
            if id not in partial:
                partial.append(id)
    matrix = [cell.model_copy(update={"status": "dependency_unresolved"})
              if cell.requirement_id in unresolved and cell.status == "supported" else cell for cell in matrix]
    evaluated = {a.id: 0 for a in aspects}
    for cell in matrix:
        evaluated[cell.requirement_id] += 1
    skipped = {a.id: len(chunks) - evaluated[a.id] for a in aspects if evaluated[a.id] < len(chunks)}
    mandatory = [a for a in aspects if a.mandatory]
    mandatory_weight = sum(a.weight for a in mandatory)
    ratio = sum(a.weight for a in mandatory if a.id in covered) / mandatory_weight if mandatory_weight else 1.0
    total_weight = sum(a.weight for a in aspects)
    weighted = (sum(a.weight * (1 if a.id in covered else 0.5 if a.id in partial else 0)
                    for a in aspects) / total_weight) if total_weight else 0.0
    return Coverage(covered=tuple(covered), missing=tuple(missing), partial=tuple(partial),
                    mandatory_ratio=ratio, weighted_ratio=weighted, requirements=tuple(aspects),
                    matrix=tuple(matrix), pairs_skipped=total - len(pairs),
                    skipped_by_requirement=skipped, unresolved_dependencies=unresolved,
                    contradicted=contradicted, analysis_qualified=bool(
                        skipped or unresolved or (report and (report.comparisons_skipped or report.comparisons_unresolved))))

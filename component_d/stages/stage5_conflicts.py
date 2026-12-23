"""Claim-level comparisons and evidence gaps over the retained ranked pool."""
from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable, Sequence
from itertools import combinations, islice, product
from typing import Protocol

from ..config import ComponentDConfig
from .evidence_models import (
    AuthorityEvidence, Claim, ClaimComparison, Conflict, ConflictReport, EvidenceGap,
    RankedEvidence, RelationScores,
)
from .stage4_authority import SourceRegistry

ConflictScorer = Callable[[str, str], float]
EntityResolver = Callable[[str], str]
_NUMBER = re.compile(r"\b\d+(?:\.\d+)?\b")
_NEGATION = re.compile(r"\b(is|are|was|were|can|may|must) not (?!only\b|necessarily\b)")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_SUBJECT = re.compile(
    r"^(.+?)\s+(?:is|are|was|were|has|have|receives?|gets?|must|may|can|"
    r"provides?|requires?|allows?|includes?|equals?)\b", re.IGNORECASE,
)


class NLIProvider(Protocol):
    def classify(self, pairs: Sequence[tuple[str, str]]) -> Sequence[RelationScores]: ...


class LocalNLI:
    """Optional local Transformers sequence-classification model.

    Label indices must be supplied for the chosen model. No model is downloaded.
    """

    def __init__(self, model_path: str, label_indices: dict[str, int], *, device: str = "cpu") -> None:
        from pathlib import Path
        if not Path(model_path).is_dir():
            raise ValueError("NLI model directory does not exist")
        if (set(label_indices) != {"entailment", "contradiction", "neutral"}
                or set(label_indices.values()) != {0, 1, 2}):
            raise ValueError("Provide indices 0, 1 and 2 for the three NLI labels")
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.torch, self.device, self.indices = torch, device, dict(label_indices)
        self.tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
        self.model = AutoModelForSequenceClassification.from_pretrained(
            model_path, local_files_only=True).to(device).eval()
        if self.model.config.num_labels != 3:
            raise ValueError("NLI model must produce three label scores")

    def classify(self, pairs: Sequence[tuple[str, str]]) -> Sequence[RelationScores]:
        if not pairs:
            return ()
        inputs = self.tokenizer([a for a, _ in pairs], [b for _, b in pairs],
                                padding=True, truncation=True, return_tensors="pt").to(self.device)
        with self.torch.no_grad():
            probabilities = self.model(**inputs).logits.softmax(dim=-1).cpu().tolist()
        return [RelationScores(**{label: row[index] for label, index in self.indices.items()})
                for row in probabilities]


def numeric_conflict(left: str, right: str) -> float:
    """Detect differing numbers in otherwise identical statements."""
    a, b = (" ".join(s.casefold().split()) for s in (left, right))
    if _NUMBER.findall(a) and _NUMBER.sub("#", a) == _NUMBER.sub("#", b):
        return 0.8 if _NUMBER.findall(a) != _NUMBER.findall(b) else 0.0
    return 0.0


def literal_conflict(left: str, right: str) -> float:
    """Check numeric changes and narrowly scoped, literal negation.

    This rule is a comparison hint, not a general semantic classifier.
    """
    numeric = numeric_conflict(left, right)
    if numeric:
        return numeric
    a, b = (" ".join(s.casefold().split()) for s in (left, right))
    for negative, positive in ((a, b), (b, a)):
        if _NEGATION.sub(r"\1 ", negative, count=1) == positive and negative != positive:
            return 0.8
    return 0.0


def extract_claims(
    candidates: Sequence[RankedEvidence], config: ComponentDConfig,
    entity_resolver: EntityResolver | None = None,
) -> tuple[tuple[Claim, ...], tuple[EvidenceGap, ...]]:
    claims, gaps = [], []
    for item in candidates:
        chunk = item.chunk
        sentences = [s.strip() for s in _SENTENCE.split(chunk.text) if s.strip() and not s.strip().endswith("?")]
        if not sentences:
            gaps.append(EvidenceGap(chunk_id=chunk.chunk_id, document_id=chunk.document_id,
                                    document_version=chunk.document_version, reason="no_assertion_found"))
        if len(sentences) > config.max_claims_per_chunk:
            gaps.append(EvidenceGap(chunk_id=chunk.chunk_id, document_id=chunk.document_id,
                                    document_version=chunk.document_version, reason="claim_limit_reached"))
        for index, sentence in enumerate(sentences[:config.max_claims_per_chunk]):
            match = _SUBJECT.match(sentence)
            subject = " ".join(match.group(1).casefold().split()) if match else None
            if subject and entity_resolver:
                subject = entity_resolver(subject)
            claims.append(Claim(text=sentence, subject=subject, chunk_id=chunk.chunk_id,
                                document_id=chunk.document_id, document_version=chunk.document_version,
                                index=index))
    return tuple(claims), tuple(gaps)


def _temporal(left: Claim, right: Claim, registry: SourceRegistry | None) -> str:
    if registry:
        a = registry.get((left.document_id, left.document_version))
        b = registry.get((right.document_id, right.document_version))
        if a and b:
            if ((a.expires_on and b.effective_from and a.expires_on < b.effective_from)
                    or (b.expires_on and a.effective_from and b.expires_on < a.effective_from)):
                return "different_periods"
    if left.document_id == right.document_id and left.document_version != right.document_version:
        return "version_uncertain"
    return "unspecified"


def _round_robin(streams):
    """Take one pair per group per turn in insertion order."""
    active = deque(iter(stream) for stream in streams)
    while active:
        stream = active.popleft()
        try:
            yield next(stream)
            active.append(stream)
        except StopIteration:
            pass


def _between_groups(indices, group_key):
    """Visit distinct groups before spending more pairs on any group pair.

    Group distance puts neighboring groups first, then expands outward. Pair
    products are lazy so the full quadratic pair set is never materialized.
    """
    groups = {}
    for index in indices:
        groups.setdefault(group_key(index), []).append(index)
    groups = list(groups.values())
    pending = deque()
    for distance in range(1, len(groups)):
        for i in range(len(groups) - distance):
            stream = iter(product(groups[i], groups[i + distance]))
            yield next(stream)
            pending.append(stream)
    yield from _round_robin(pending)


def _comparison_pairs(claims: Sequence[Claim], limit: int, registry: SourceRegistry | None):
    """Schedule bounded comparisons without changing their interpretation.

    Numeric templates are scheduling hints only. All selected pairs still go
    through the existing scorer and NLI. Known disjoint periods are deferred.
    """
    total = len(claims) * (len(claims) - 1) // 2
    if limit <= 0:
        return ()
    if total <= limit:
        return tuple(combinations(claims, 2))

    scan_limit = max(64, limit * 8)
    subjects, templates = {}, {}
    for i, claim in enumerate(claims):
        if claim.subject:
            subjects.setdefault(claim.subject, []).append(i)
            text = " ".join(claim.text.casefold().split())
            if _NUMBER.search(text):
                templates.setdefault(claim.subject, {}).setdefault(_NUMBER.sub("#", text), []).append(i)

    def cross_document(indices):
        return _between_groups(indices, lambda i: claims[i].document_id)

    def numeric_candidates(indices):
        values = {tuple(_NUMBER.findall(claims[i].text)) for i in indices}
        if len(values) < 2:
            return iter(())
        return ((a, b) for a, b in islice(_between_groups(
            indices, lambda i: tuple(_NUMBER.findall(claims[i].text))), scan_limit)
            if claims[a].document_id != claims[b].document_id)

    def current_pairs(stream):
        return ((a, b) for a, b in islice(stream, scan_limit)
                if _temporal(claims[a], claims[b], registry) != "different_periods")

    def subject_cross_source(subject, indices):
        # Prefer numeric templates within each subject, then other cross-document
        # pairs and different versions. Round-robin subjects outside this stream.
        by_document = {}
        for i in indices:
            by_document.setdefault(claims[i].document_id, []).append(i)
        tiers = (
            _round_robin(current_pairs(numeric_candidates(g))
                         for g in templates.get(subject, {}).values()),
            current_pairs(cross_document(indices)),
            _round_robin(current_pairs(_between_groups(g, lambda i: claims[i].document_version))
                         for g in by_document.values()),
        )
        seen_pairs = set()
        for tier in tiers:
            for a, b in islice(tier, scan_limit):
                pair = tuple(sorted((a, b)))
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    yield pair

    # Bound priority probing as well as emitted comparisons. The final pass
    # fills unused slots in original order, including unknown subjects and
    # disjoint periods, so no pair is declared irrelevant by the scheduler.
    tiers = (
        _round_robin(subject_cross_source(s, g) for s, g in subjects.items()),
        _round_robin(combinations(g, 2) for g in subjects.values()),
    )
    selected, seen = [], set()

    def add(pair):
        a, b = sorted(pair)
        if (a, b) not in seen:
            seen.add((a, b))
            selected.append((claims[a], claims[b]))
        return len(selected) >= limit

    for stream in tiers:
        for pair in islice(stream, scan_limit):
            if add(pair):
                return tuple(selected)
    for pair in combinations(range(len(claims)), 2):
        if add(pair):
            break
    return tuple(selected)


def analyze_evidence(
    candidates: Sequence[RankedEvidence], config: ComponentDConfig = ComponentDConfig(), *,
    scorer: ConflictScorer = literal_conflict, nli: NLIProvider | None = None,
    entity_resolver: EntityResolver | None = None, registry: SourceRegistry | None = None,
    nli_compare_unmatched_subjects: bool = False,
) -> ConflictReport:
    claims, gaps = extract_claims(candidates, config, entity_resolver)
    total = len(claims) * (len(claims) - 1) // 2
    pairs = _comparison_pairs(claims, config.max_claim_comparisons, registry)
    comparisons, conflicts = [], []
    corroborated = set()
    for start in range(0, len(pairs), config.rerank_batch_size):
        batch = pairs[start:start + config.rerank_batch_size]
        def unmatched(a, b):
            return bool(a.subject and b.subject and a.subject != b.subject)

        comparable = [(a, b) for a, b in batch if not unmatched(a, b) or nli_compare_unmatched_subjects]
        scores = list(nli.classify([(a.text, b.text) for a, b in comparable])) if nli and comparable else []
        if nli and len(scores) != len(comparable):
            raise ValueError("NLI returned an incorrect number of results")
        score_iter = iter(scores)
        for left, right in batch:
            temporal = _temporal(left, right, registry)
            if unmatched(left, right) and not (nli and nli_compare_unmatched_subjects):
                relation, confidence = "neutral", 1.0
            else:
                numeric = 0.0 if unmatched(left, right) else scorer(left.text, right.text)
                if isinstance(numeric, bool) or not isinstance(numeric, (float, int)) or not 0 <= numeric <= 1:
                    raise ValueError("Conflict score must be between 0 and 1")
                if nli:
                    score = next(score_iter)
                    if not isinstance(score, RelationScores):
                        raise ValueError("NLI must return RelationScores")
                    relation, confidence = max(score.model_dump().items(), key=lambda pair: pair[1])
                    if numeric >= config.nli_confidence_threshold and numeric > 0:
                        relation, confidence = "contradiction", max(numeric, confidence if relation == "contradiction" else 0)
                elif numeric:
                    relation, confidence = "contradiction", numeric
                elif " ".join(left.text.casefold().split()) == " ".join(right.text.casefold().split()):
                    relation, confidence = "entailment", 1.0
                else:
                    relation, confidence = "neutral", 0.0
            comparisons.append(ClaimComparison(left=left, right=right, relation=relation,
                                               confidence=confidence, temporal_status=temporal))
            if (relation == "entailment" and confidence >= config.nli_confidence_threshold
                    and temporal != "different_periods"
                    and (left.document_id, left.document_version) != (right.document_id, right.document_version)):
                corroborated.update((c.document_id, c.document_version, c.chunk_id, c.index)
                                    for c in (left, right))
            if relation == "contradiction" and confidence >= config.nli_confidence_threshold:
                conflicts.append(Conflict(left_id=left.chunk_id, right_id=right.chunk_id,
                    left_document_id=left.document_id, right_document_id=right.document_id,
                    left_version=left.document_version, right_version=right.document_version,
                    left_claim=left.text, right_claim=right.text,
                    subject=(left.subject or "unresolved") if not unmatched(left, right) else "unresolved",
                    detail="Potential claim contradiction", confidence=confidence,
                    temporal_status=temporal, material=temporal != "different_periods"))
    support_gaps = tuple(EvidenceGap(chunk_id=c.chunk_id, document_id=c.document_id,
        document_version=c.document_version, reason="independent_support_not_observed")
        for c in claims if (c.document_id, c.document_version, c.chunk_id, c.index) not in corroborated)
    return ConflictReport(claims=claims, comparisons=tuple(comparisons), conflicts=tuple(conflicts),
                          gaps=(*gaps, *support_gaps), comparisons_skipped=total - len(pairs))


def detect_conflicts(
    evidence: Sequence[AuthorityEvidence], config: ComponentDConfig = ComponentDConfig(), *,
    scorer: ConflictScorer = literal_conflict,
) -> tuple[Conflict, ...]:
    """Compatibility entry point for callers holding authority assessments."""
    return analyze_evidence([item.ranked for item in evidence], config, scorer=scorer).conflicts

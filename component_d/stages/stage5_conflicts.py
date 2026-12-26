"""Claim-level comparisons and evidence gaps over the retained ranked pool."""
from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable, Sequence
from decimal import Decimal
from itertools import combinations, islice, product
from math import isfinite
from typing import Protocol

from ..config import ComponentDConfig
from .evidence_models import (
    AuthorityEvidence, Claim, ClaimComparison, ClaimQuantity, Conflict, ConflictReport, Coverage,
    EvidenceGap, RankedEvidence, RelationScores,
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
_VERBS = {
    "is": "be", "are": "be", "was": "be_past", "were": "be_past",
    "receive": "receive", "receives": "receive", "received": "receive_past",
    "get": "get", "gets": "get", "have": "have", "has": "have",
    "require": "require", "requires": "require", "allow": "allow", "allows": "allow",
    "provide": "provide", "provides": "provide", "include": "include", "includes": "include",
    "must": "must", "may": "may", "can": "can", "will": "will",
}
_ASSERTION = re.compile(
    r"^(?P<subject>.+?)\s+(?:(?P<aux>do|does|did)\s+(?P<auxneg>not)\s+)?"
    r"(?P<verb>is|are|was|were|receive[sd]?|get[s]?|have|has|require[s]?|allow[s]?|"
    r"provide[s]?|include[s]?|must|may|can|will)\b(?P<tail>.*)$", re.I)
_CONDITION = re.compile(r"\b(if|unless|provided that|only when|when)\b", re.I)
_TIME = re.compile(r"\b(?:in|during|as of|before|after|until|since)\s+\d{4}(?:-\d{2}-\d{2})?\b", re.I)
_QUANTITY = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*(business days?|working days?|sick days?|vacation days?|"
    r"calendar days?|paid days?|seconds?|minutes?|hours?|"
    r"days?|weeks?|months?|years?|percent|%)"
    r"(?!\w)", re.I)
_UNITS = {"second": ("seconds", 1), "minute": ("seconds", 60), "hour": ("seconds", 3600),
          "day": ("days", 1), "week": ("weeks", 1), "month": ("months", 1),
          "year": ("years", 1), "business day": ("business_days", 1),
          "working day": ("working_days", 1), "sick day": ("sick_days", 1),
          "vacation day": ("vacation_days", 1), "calendar day": ("calendar_days", 1),
          "paid day": ("paid_days", 1), "percent": ("percent", 1), "%": ("percent", 1)}
_APPROXIMATE = re.compile(
    r"\b(?:at least|at most|up to|more than|less than|approximately|about|between|"
    r"minimum|maximum|under|over|within|or more|or less)\b", re.I)


def _normal(text: str) -> str:
    return " ".join(text.casefold().split())


def _unit(unit: str) -> tuple[str, int]:
    key = unit.casefold()
    if key.endswith("s"):
        key = key[:-1]
    return _UNITS[key]


def _parse_assertion(text: str):
    """Conservative surface parsing. Unrecognized syntax remains unresolved."""
    body, condition = text.strip(), None
    prefix = re.match(r"^(if|unless|when|provided that)\b[^,]+,", body, re.I)
    if prefix:
        condition, body = _normal(prefix.group()[:-1]), body[prefix.end():].strip()
    else:
        suffix = _CONDITION.search(body)
        if suffix:
            condition, body = _normal(body[suffix.start():].rstrip(".!?")), body[:suffix.start()].strip()
    match = _ASSERTION.match(body)
    if not match:
        return None, None, None, None, condition
    verb, tail = match["verb"].casefold(), match["tail"].strip().rstrip(".!?")
    negated = bool(match["auxneg"])
    if re.match(r"^not\b(?!\s+(?:only|necessarily)\b)", tail, re.I):
        negated, tail = True, re.sub(r"^not\s*", "", tail, count=1, flags=re.I)
    predicate = _VERBS.get(verb, "receive_past" if verb == "received" else None)
    if match["aux"] and match["aux"].casefold() == "did" and predicate:
        predicate += "_past"
    return _normal(match["subject"]), predicate, _normal(tail), negated, condition


def _quantity_template(text: str):
    matches = list(_QUANTITY.finditer(text))
    if len(matches) != 1:
        return None
    match = matches[0]
    if len(match[1].replace(".", "")) > 18:
        return None
    dimension, multiplier = _unit(match[2])
    value = Decimal(match[1]) * multiplier
    return _normal(text[:match.start()] + f" <{dimension}> " + text[match.end():]), value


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
    if _APPROXIMATE.search(a) or _APPROXIMATE.search(b):
        return 0.0
    if _TIME.findall(a) != _TIME.findall(b):
        return 0.0
    if _parse_assertion(a)[4] != _parse_assertion(b)[4]:
        return 0.0
    qa, qb = _quantity_template(a), _quantity_template(b)
    if qa and qb and qa[0] == qb[0]:
        return 0.8 if qa[1] != qb[1] else 0.0
    # Unmatched dimensions, identifiers and multiple quantities remain unresolved.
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
        if re.sub(r"\b(?:do|does|did) not\s+", "", negative, count=1) == positive and negative != positive:
            return 0.8
    sa, pa, oa, na, ca = _parse_assertion(a)
    sb, pb, ob, nb, cb = _parse_assertion(b)
    if (sa and pa and oa and (sa, pa, oa, ca) == (sb, pb, ob, cb)
            and na is not None and nb is not None and na != nb):
        return 0.8
    return 0.0


def extract_claims(
    candidates: Sequence[RankedEvidence], config: ComponentDConfig,
    entity_resolver: EntityResolver | None = None,
) -> tuple[tuple[Claim, ...], tuple[EvidenceGap, ...]]:
    claims, gaps = [], []
    for item in candidates:
        chunk = item.chunk
        def sentences_with_offsets():
            start = 0
            for boundary in _SENTENCE.finditer(chunk.text):
                raw = chunk.text[start:boundary.start()]
                offset = start + len(raw) - len(raw.lstrip())
                if raw.strip() and not raw.strip().endswith("?"):
                    yield raw.strip(), offset
                start = boundary.end()
            raw = chunk.text[start:]
            if raw.strip() and not raw.strip().endswith("?"):
                yield raw.strip(), start + len(raw) - len(raw.lstrip())

        sentences = list(islice(sentences_with_offsets(), config.max_claims_per_chunk + 1))
        if not sentences:
            gaps.append(EvidenceGap(chunk_id=chunk.chunk_id, document_id=chunk.document_id,
                                    document_version=chunk.document_version, reason="no_assertion_found"))
        if len(sentences) > config.max_claims_per_chunk:
            gaps.append(EvidenceGap(chunk_id=chunk.chunk_id, document_id=chunk.document_id,
                                    document_version=chunk.document_version, reason="claim_limit_reached"))
        for index, (sentence, offset) in enumerate(sentences[:config.max_claims_per_chunk]):
            subject, predicate, obj, negated, condition = _parse_assertion(sentence)
            if subject is None:
                match = _SUBJECT.match(sentence)
                subject = _normal(match.group(1)) if match else None
            if subject and entity_resolver:
                subject = entity_resolver(subject)
            claims.append(Claim(text=sentence, subject=subject, chunk_id=chunk.chunk_id,
                                document_id=chunk.document_id, document_version=chunk.document_version,
                                index=index, predicate=predicate, object_text=obj, negated=negated,
                                condition=condition, quantities=tuple(ClaimQuantity(value=m[1], unit=m[2].casefold())
                                    for m in _QUANTITY.finditer(sentence)),
                                time_references=tuple(_normal(m.group()) for m in _TIME.finditer(sentence)),
                                start_char=offset, end_char=offset + len(sentence)))
    return tuple(claims), tuple(gaps)


def _temporal(left: Claim, right: Claim, registry: SourceRegistry | None) -> str:
    if len(left.time_references) == len(right.time_references) == 1:
        a, b = left.time_references[0], right.time_references[0]
        if (re.fullmatch(r"(?:in|during) \d{4}", a) and re.fullmatch(r"(?:in|during) \d{4}", b)
                and a[-4:] != b[-4:]):
            return "different_periods"
    if registry:
        a = registry.get((left.document_id, left.document_version))
        b = registry.get((right.document_id, right.document_version))
        if a and b:
            if ((a.expires_on and b.effective_from and a.expires_on < b.effective_from)
                    or (b.expires_on and a.effective_from and b.expires_on < a.effective_from)
                    or (a.superseded_on and b.effective_from and a.superseded_on <= b.effective_from)
                    or (b.superseded_on and a.effective_from and b.superseded_on <= a.effective_from)):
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
    subjects, templates, polarities = {}, {}, {}
    for i, claim in enumerate(claims):
        if claim.subject:
            subjects.setdefault(claim.subject, []).append(i)
            if claim.predicate and claim.object_text and claim.negated is not None:
                key = (claim.predicate, claim.object_text, claim.condition)
                polarities.setdefault(claim.subject, {}).setdefault(key, []).append(i)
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
            _round_robin(current_pairs(_between_groups(g, lambda i: claims[i].negated))
                         for g in polarities.get(subject, {}).values()),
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


def _validated_scores(provider: NLIProvider, pairs: Sequence[tuple[str, str]]) -> list[RelationScores]:
    scores = list(islice(provider.classify(pairs), len(pairs) + 1))
    if len(scores) != len(pairs):
        raise ValueError("NLI returned an incorrect number of results")
    for score in scores:
        if not isinstance(score, RelationScores):
            raise ValueError("NLI must return RelationScores")
        values = (score.entailment, score.contradiction, score.neutral)
        if (any(type(v) not in (float, int) or not isfinite(v) or not 0 <= v <= 1 for v in values)
                or abs(sum(values) - 1) > 0.001):
            raise ValueError("NLI probabilities must be finite and sum to one")
    return scores


def coverage_gaps(coverage: Coverage) -> tuple[EvidenceGap, ...]:
    """Translate Stage 6's evaluated requirements into gaps without inferring falsity."""
    missing = set(coverage.missing)
    partial = set(coverage.partial)
    return tuple(EvidenceGap(chunk_id="", document_id="", document_version="", requirement_id=a.id,
                             reason=("mandatory_requirement_partial" if a.id in partial
                                     else "mandatory_requirement_unanswered"))
                 for a in coverage.requirements if a.mandatory and a.id in missing)


def analyze_evidence(
    candidates: Sequence[RankedEvidence], config: ComponentDConfig = ComponentDConfig(), *,
    scorer: ConflictScorer = literal_conflict, nli: NLIProvider | None = None,
    entity_resolver: EntityResolver | None = None, registry: SourceRegistry | None = None,
    nli_compare_unmatched_subjects: bool = False,
) -> ConflictReport:
    claims, gaps = extract_claims(candidates, config, entity_resolver)
    total = len(claims) * (len(claims) - 1) // 2
    pairs = _comparison_pairs(claims, config.max_claim_comparisons, registry)
    comparisons, conflicts, warnings = [], [], []
    unresolved = 0
    corroborated = set()
    for start in range(0, len(pairs), config.rerank_batch_size):
        batch = pairs[start:start + config.rerank_batch_size]
        def unmatched(a, b):
            return bool(a.subject and b.subject and a.subject != b.subject)

        comparable = [(a, b) for a, b in batch if not unmatched(a, b) or nli_compare_unmatched_subjects]
        fallback = False
        try:
            scores = _validated_scores(nli, [(a.text, b.text) for a, b in comparable]) if nli and comparable else []
        except Exception:
            if config.nli_failure_mode == "error":
                raise
            fallback, scores = True, []
            unresolved += len(comparable)
            if "nli_batch_failed" not in warnings:
                warnings.append("nli_batch_failed")
        score_iter = iter(scores)
        for left, right in batch:
            temporal = _temporal(left, right, registry)
            method = "literal"
            if unmatched(left, right) and not (nli and nli_compare_unmatched_subjects):
                relation, confidence = "neutral", 1.0
                method = "subject_mismatch"
            else:
                numeric = 0.0 if unmatched(left, right) else scorer(left.text, right.text)
                if (numeric == 0 and scorer is literal_conflict and temporal == "different_periods"
                        and left.time_references and right.time_references):
                    numeric = literal_conflict(_TIME.sub("<period>", left.text),
                                               _TIME.sub("<period>", right.text))
                if isinstance(numeric, bool) or not isinstance(numeric, (float, int)) or not 0 <= numeric <= 1:
                    raise ValueError("Conflict score must be between 0 and 1")
                if nli and not fallback:
                    score = next(score_iter)
                    method = "nli"
                    relation, confidence = max(score.model_dump().items(), key=lambda pair: pair[1])
                    if numeric >= config.nli_confidence_threshold and numeric > 0:
                        relation, confidence = "contradiction", max(numeric, confidence if relation == "contradiction" else 0)
                        method = "literal_with_nli"
                    elif confidence < config.nli_confidence_threshold:
                        relation = "insufficient"
                        unresolved += 1
                        if "nli_low_confidence" not in warnings:
                            warnings.append("nli_low_confidence")
                elif numeric:
                    relation, confidence = "contradiction", numeric
                    method = "literal_fallback" if fallback else "literal"
                elif " ".join(left.text.casefold().split()) == " ".join(right.text.casefold().split()):
                    relation, confidence = "entailment", 1.0
                    method = "exact_text"
                else:
                    relation, confidence = "neutral", 0.0
                    method = "literal_inconclusive"
                if relation == "contradiction" and left.condition != right.condition:
                    relation, method = "insufficient", "conditional_scope_uncertain"
                    if not fallback:
                        unresolved += 1
                    if "conditional_scope_uncertain" not in warnings:
                        warnings.append("conditional_scope_uncertain")
            comparisons.append(ClaimComparison(left=left, right=right, relation=relation,
                                               confidence=confidence, temporal_status=temporal, method=method))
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
                    temporal_status=temporal, material=temporal != "different_periods",
                    classification=("temporal_difference" if temporal == "different_periods" else
                        "numerical" if numeric_conflict(left.text, right.text) else
                        "negation" if left.negated is not None and right.negated is not None
                                      and left.negated != right.negated else "semantic"),
                    severity="informational" if temporal == "different_periods" else "material"))
    support_gaps = tuple(EvidenceGap(chunk_id=c.chunk_id, document_id=c.document_id,
        document_version=c.document_version, reason="independent_support_not_observed")
        for c in claims if (c.document_id, c.document_version, c.chunk_id, c.index) not in corroborated)
    return ConflictReport(claims=claims, comparisons=tuple(comparisons), conflicts=tuple(conflicts),
                          gaps=(*gaps, *support_gaps), comparisons_skipped=total - len(pairs),
                          comparisons_unresolved=unresolved, analysis_warnings=tuple(warnings))


def detect_conflicts(
    evidence: Sequence[AuthorityEvidence], config: ComponentDConfig = ComponentDConfig(), *,
    scorer: ConflictScorer = literal_conflict,
) -> tuple[Conflict, ...]:
    """Compatibility entry point for callers holding authority assessments."""
    return analyze_evidence([item.ranked for item in evidence], config, scorer=scorer).conflicts

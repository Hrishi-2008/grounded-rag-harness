"""Stage 1 — Input Validation.

Responsibilities (per the Component D Revised Architecture):
1. Validate individual candidate records without failing the whole batch.
2. Normalize chunk text safely (Unicode NFKC, collapse whitespace) while
   preserving the original ``chunk.text`` untouched.
3. Validate ``chunk_id``, ``document_id``, and ``document_version``.
4. Run basic metadata and integrity checks (warnings for missing optional
   metadata/provenance, self-parenting, etc.).
5. Perform exact deduplication within the same ``(document_id, document_version)``
   and record removed duplicates for traceability. Never merge different
   document versions.
6. Flag potentially similar chunks (detection ONLY — never delete or merge).
7. Return structured validation output including accepted candidates, rejected
   candidates with reasons, duplicate traces, similarity flags, warnings, and
   basic timing/count metrics.

Similarity note:
When no ``similarity_fn`` is injected, Stage 1 falls back to a lightweight
lexical Jaccard token-overlap heuristic (``method="lexical_jaccard_placeholder"``).
This is strictly a zero-dependency placeholder for testing and early development.
**It is NOT equivalent to embedding-based semantic similarity.**
"""

from __future__ import annotations

import hashlib
import math
import re
import time
import unicodedata
from collections.abc import Callable, Sequence
from itertools import combinations, islice
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..config import ComponentDConfig
from ..contracts import CandidateChunk, RetrievalSignals

# Signature for an optional injectable similarity function:
# takes (normalized_text_a, normalized_text_b) and returns a float in [0.0, 1.0].
SimilarityFn = Callable[[str, str], float]

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


class ValidatedCandidate(BaseModel):
    """Accepted candidate carrying both original chunk and normalized text."""

    model_config = ConfigDict(frozen=True)

    chunk: CandidateChunk
    normalized_text: str
    exact_hash: str


class RejectedCandidate(BaseModel):
    """Structured record explaining why an individual candidate was rejected."""

    model_config = ConfigDict(frozen=True)

    index: int = Field(ge=0)
    chunk_id: str | None = None
    reason: str = Field(min_length=1)
    detail: str = Field(min_length=1)


class DuplicateRecord(BaseModel):
    """Trace record for an exact duplicate dropped during Stage 1."""

    model_config = ConfigDict(frozen=True)

    index: int = Field(ge=0)
    duplicate_chunk_id: str = Field(min_length=1)
    duplicate_document_version: str = Field(min_length=1)
    kept_chunk_id: str = Field(min_length=1)
    kept_document_version: str = Field(min_length=1)
    duplicate_chunk: CandidateChunk | None = None


class SimilarityFlag(BaseModel):
    """Detection-only flag for two potentially similar accepted chunks."""

    model_config = ConfigDict(frozen=True)

    chunk_a_id: str = Field(min_length=1)
    chunk_a_version: str = Field(min_length=1)
    chunk_b_id: str = Field(min_length=1)
    chunk_b_version: str = Field(min_length=1)
    score: float = Field(ge=0.0, le=1.0)
    method: str = Field(min_length=1)


class Stage1Metrics(BaseModel):
    """Basic Stage 1 counts and latency measurement (no raw text)."""

    model_config = ConfigDict(frozen=True)

    input_count: int = Field(ge=0)
    accepted_count: int = Field(ge=0)
    rejected_count: int = Field(ge=0)
    exact_duplicate_count: int = Field(ge=0)
    similarity_flag_count: int = Field(ge=0)
    similarity_comparisons: int = Field(default=0, ge=0)
    similarity_pairs_skipped: int = Field(default=0, ge=0)
    validation_time_ms: float = Field(ge=0.0)


class Stage1Result(BaseModel):
    """Complete structured output of Stage 1 (Input Validation)."""

    model_config = ConfigDict(frozen=True)

    accepted: tuple[ValidatedCandidate, ...] = ()
    rejected: tuple[RejectedCandidate, ...] = ()
    exact_duplicates: tuple[DuplicateRecord, ...] = ()
    similarity_flags: tuple[SimilarityFlag, ...] = ()
    warnings: tuple[str, ...] = ()
    metrics: Stage1Metrics


def normalize_text(text: str) -> str:
    """Normalize a comparison copy of text, leaving original text unchanged.

    NFKC can change technical notation such as superscripts and subscripts.

    Steps:
    1. Unicode NFKC normalization (consistent compatibility characters).
    2. Replace ASCII control characters with spaces.
    3. Collapse consecutive whitespace and strip leading/trailing spaces.
    """
    normalized = unicodedata.normalize("NFKC", text)
    normalized = _CONTROL_CHAR_RE.sub(" ", normalized)
    normalized = _WHITESPACE_RE.sub(" ", normalized).strip()
    return normalized


def lexical_jaccard_similarity(text_a: str, text_b: str) -> float:
    """Lightweight lexical token-overlap placeholder (NOT semantic embeddings).

    Computes ``|tokens_a ∩ tokens_b| / |tokens_a ∪ tokens_b|``.
    """
    tokens_a = set(_TOKEN_RE.findall(text_a.casefold()))
    tokens_b = set(_TOKEN_RE.findall(text_b.casefold()))
    if not tokens_a or not tokens_b:
        return 0.0
    return len(tokens_a & tokens_b) / len(tokens_a | tokens_b)


def _compute_exact_hash(document_id: str, document_version: str, normalized_text: str) -> str:
    """Hash scoped to (document_id, document_version) so versions never collide."""
    material = f"{document_id}\x00{document_version}\x00{normalized_text}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def _parse_single_candidate(
    raw: Any,
    *,
    index: int,
    retrieval_strategy: str | None,
    retrieval_attempt: int,
) -> tuple[CandidateChunk | None, RejectedCandidate | None]:
    """Validate and convert one raw dict or CandidateChunk without throwing."""
    if isinstance(raw, CandidateChunk):
        chunk = raw
        if not chunk.chunk_id.strip():
            return None, RejectedCandidate(
                index=index,
                chunk_id=chunk.chunk_id,
                reason="invalid_chunk_id",
                detail="chunk_id must not be blank or whitespace-only",
            )
        if not chunk.document_id.strip():
            return None, RejectedCandidate(
                index=index,
                chunk_id=chunk.chunk_id,
                reason="invalid_document_id",
                detail="document_id must not be blank or whitespace-only",
            )
        if not chunk.document_version.strip():
            return None, RejectedCandidate(
                index=index,
                chunk_id=chunk.chunk_id,
                reason="invalid_document_version",
                detail="document_version must not be blank or whitespace-only",
            )
        return chunk, None

    if not isinstance(raw, dict):
        return None, RejectedCandidate(
            index=index,
            chunk_id=None,
            reason="invalid_record_type",
            detail=f"Expected dict or CandidateChunk, got {type(raw).__name__}",
        )

    chunk_id = raw.get("chunk_id")
    if not isinstance(chunk_id, str) or not chunk_id.strip():
        return None, RejectedCandidate(
            index=index,
            chunk_id=chunk_id if isinstance(chunk_id, str) else None,
            reason="invalid_chunk_id",
            detail="chunk_id is required and must be a non-blank string",
        )

    document_id = raw.get("document_id")
    if not isinstance(document_id, str) or not document_id.strip():
        return None, RejectedCandidate(
            index=index,
            chunk_id=chunk_id,
            reason="invalid_document_id",
            detail="document_id is required and must be a non-blank string",
        )

    text = raw.get("text")
    if not isinstance(text, str):
        return None, RejectedCandidate(
            index=index,
            chunk_id=chunk_id,
            reason="invalid_text",
            detail="text is required and must be a string",
        )

    raw_version = raw.get("document_version")
    if raw_version is None:
        document_version = "unknown"
    elif isinstance(raw_version, str) and raw_version.strip():
        document_version = raw_version
    else:
        return None, RejectedCandidate(
            index=index,
            chunk_id=chunk_id,
            reason="invalid_document_version",
            detail="document_version must be a non-blank string or None",
        )

    raw_section_path = raw.get("section_path")
    if raw_section_path is None:
        section_path: tuple[str, ...] = ()
    elif isinstance(raw_section_path, (list, tuple)) and all(
        isinstance(part, str) for part in raw_section_path
    ):
        section_path = tuple(raw_section_path)
    else:
        return None, RejectedCandidate(
            index=index,
            chunk_id=chunk_id,
            reason="invalid_section_path",
            detail="section_path must be a list/tuple of strings or None",
        )

    raw_provenance = raw.get("provenance")
    if raw_provenance is None:
        provenance: dict[str, Any] = {}
    elif isinstance(raw_provenance, dict):
        provenance = dict(raw_provenance)
    else:
        return None, RejectedCandidate(
            index=index,
            chunk_id=chunk_id,
            reason="invalid_provenance",
            detail="provenance must be a dict or None",
        )

    raw_metadata = raw.get("metadata")
    if raw_metadata is None:
        metadata: dict[str, Any] = {}
    elif isinstance(raw_metadata, dict):
        metadata = dict(raw_metadata)
    else:
        return None, RejectedCandidate(
            index=index,
            chunk_id=chunk_id,
            reason="invalid_metadata",
            detail="metadata must be a dict or None",
        )

    raw_sub_query_ids = raw.get("sub_query_ids")
    if raw_sub_query_ids is None:
        sub_query_ids: tuple[str, ...] = ()
    elif isinstance(raw_sub_query_ids, (list, tuple)) and all(
        isinstance(sq, str) for sq in raw_sub_query_ids
    ):
        sub_query_ids = tuple(raw_sub_query_ids)
    else:
        return None, RejectedCandidate(
            index=index,
            chunk_id=chunk_id,
            reason="invalid_sub_query_ids",
            detail="sub_query_ids must be a list/tuple of strings or None",
        )

    try:
        signals = RetrievalSignals(
            vector_score=raw.get("vector_score"),
            keyword_score=raw.get("keyword_score"),
            fused_rank=raw.get("fused_rank"),
            retrieval_strategy=retrieval_strategy,
            sub_query_ids=sub_query_ids,
        )
        chunk = CandidateChunk(
            chunk_id=chunk_id,
            document_id=document_id,
            document_version=document_version,
            text=text,
            page_number=raw.get("page_number"),
            parent_id=raw.get("parent_id"),
            section_path=section_path,
            provenance=provenance,
            metadata=metadata,
            signals=signals,
            retrieval_attempt=retrieval_attempt,
        )
    except ValidationError as exc:
        return None, RejectedCandidate(
            index=index,
            chunk_id=chunk_id,
            reason="schema_validation_failed",
            detail=exc.errors()[0]["msg"] if exc.errors() else str(exc),
        )

    return chunk, None


def validate_candidates(
    raw_candidates: Sequence[Any],
    config: ComponentDConfig = ComponentDConfig(),
    *,
    retrieval_strategy: str | None = None,
    retrieval_attempt: int = 0,
    similarity_fn: SimilarityFn | None = None,
) -> Stage1Result:
    """Run Stage 1 Input Validation on a sequence of candidate records.

    Accepts either raw Component C result dicts (e.g., from
    ``extract_component_c_envelope``) or ``CandidateChunk`` instances.
    Malformed individual records are rejected with structured reasons without
    discarding valid records in the same batch.
    """
    t0 = time.perf_counter()

    accepted: list[ValidatedCandidate] = []
    rejected: list[RejectedCandidate] = []
    exact_duplicates: list[DuplicateRecord] = []
    similarity_flags: list[SimilarityFlag] = []
    warnings: list[str] = []

    seen_hashes: dict[str, list[int]] = {}

    for index, raw in enumerate(raw_candidates):
        chunk, rejection = _parse_single_candidate(
            raw,
            index=index,
            retrieval_strategy=retrieval_strategy,
            retrieval_attempt=retrieval_attempt,
        )
        if rejection is not None or chunk is None:
            if rejection is not None:
                rejected.append(rejection)
            continue

        normalized = normalize_text(chunk.text)
        if not normalized:
            rejected.append(
                RejectedCandidate(
                    index=index,
                    chunk_id=chunk.chunk_id,
                    reason="empty_text",
                    detail="text is empty or contains only whitespace/control characters",
                )
            )
            continue

        # Integrity checks produce warnings without discarding usable evidence.
        if chunk.parent_id is not None and chunk.parent_id == chunk.chunk_id:
            warnings.append(f"integrity:self_parent:{chunk.chunk_id}")
        if chunk.page_number is not None and chunk.page_number < 0:
            warnings.append(f"integrity:negative_page_number:{chunk.chunk_id}")
        if not chunk.provenance:
            warnings.append(f"metadata:missing_provenance:{chunk.chunk_id}")
        if not chunk.metadata:
            warnings.append(f"metadata:missing_metadata:{chunk.chunk_id}")

        # Compatibility normalization can collapse meaningful notation such
        # as m² and m2. Use canonical normalization for duplicate identity.
        exact_text = _WHITESPACE_RE.sub(" ", unicodedata.normalize("NFC", chunk.text)).strip()
        exact_hash = _compute_exact_hash(chunk.document_id, chunk.document_version, exact_text)
        # Identical text at different citation locations remains distinct.
        matching_index = next(
            (i for i in seen_hashes.get(exact_hash, ())
             if accepted[i].chunk.page_number == chunk.page_number
             and accepted[i].chunk.section_path == chunk.section_path
             and accepted[i].chunk.provenance == chunk.provenance
             and accepted[i].chunk.metadata == chunk.metadata),
            None,
        )
        if matching_index is not None:
            kept_idx = matching_index
            kept = accepted[kept_idx]
            exact_duplicates.append(
                DuplicateRecord(
                    index=index,
                    duplicate_chunk_id=chunk.chunk_id,
                    duplicate_document_version=chunk.document_version,
                    kept_chunk_id=kept.chunk.chunk_id,
                    kept_document_version=kept.chunk.document_version,
                    duplicate_chunk=chunk,
                )
            )
            # Preserve the union of sub-query associations on the kept chunk.
            # The duplicate record retains the remaining original signals.
            combined_sq = tuple(
                dict.fromkeys((*kept.chunk.signals.sub_query_ids, *chunk.signals.sub_query_ids))
            )
            if combined_sq != kept.chunk.signals.sub_query_ids:
                updated_signals = kept.chunk.signals.model_copy(
                    update={"sub_query_ids": combined_sq}
                )
                accepted[kept_idx] = kept.model_copy(
                    update={"chunk": kept.chunk.model_copy(update={"signals": updated_signals})}
                )
            continue

        seen_hashes.setdefault(exact_hash, []).append(len(accepted))
        accepted.append(
            ValidatedCandidate(
                chunk=chunk,
                normalized_text=normalized,
                exact_hash=exact_hash,
            )
        )

    # Step 6 — Similarity flagging (detection ONLY; never deletes chunks).
    scorer: SimilarityFn = similarity_fn or lexical_jaccard_similarity
    method = "injected_similarity" if similarity_fn is not None else "lexical_jaccard_placeholder"

    pair_count = len(accepted) * (len(accepted) - 1) // 2
    comparisons = 0
    for left, right in islice(combinations(accepted, 2), min(pair_count, config.max_similarity_pairs)):
        score = scorer(left.normalized_text, right.normalized_text)
        if (isinstance(score, bool) or not isinstance(score, (int, float))
                or not 0.0 <= score <= 1.0 or not math.isfinite(score)):
            raise ValueError(f"similarity_fn returned out-of-range score: {score!r}")
        comparisons += 1
        if score >= config.semantic_flag_threshold:
            similarity_flags.append(
                SimilarityFlag(
                    chunk_a_id=left.chunk.chunk_id,
                    chunk_a_version=left.chunk.document_version,
                    chunk_b_id=right.chunk.chunk_id,
                    chunk_b_version=right.chunk.document_version,
                    score=score,
                    method=method,
                )
            )

    skipped = pair_count - comparisons
    if skipped:
        warnings.append(f"similarity:comparison_limit:skipped:{skipped}")

    if similarity_flags:
        warnings.append(f"similarity:flagged_pairs:{len(similarity_flags)}")

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 3)
    metrics = Stage1Metrics(
        input_count=len(raw_candidates),
        accepted_count=len(accepted),
        rejected_count=len(rejected),
        exact_duplicate_count=len(exact_duplicates),
        similarity_flag_count=len(similarity_flags),
        similarity_comparisons=comparisons,
        similarity_pairs_skipped=skipped,
        validation_time_ms=elapsed_ms,
    )

    return Stage1Result(
        accepted=tuple(accepted),
        rejected=tuple(rejected),
        exact_duplicates=tuple(exact_duplicates),
        similarity_flags=tuple(similarity_flags),
        warnings=tuple(warnings),
        metrics=metrics,
    )

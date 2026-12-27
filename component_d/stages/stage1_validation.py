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
import json
import math
import re
import time
import unicodedata
from collections.abc import Callable, Sequence
from enum import StrEnum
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


class ContentFingerprints(BaseModel):
    """Domain-separated hashes. Content hashes never establish citation identity."""

    model_config = ConfigDict(frozen=True)
    raw_content: str
    normalized_content: str
    document_identity: str
    version_identity: str
    chunk_identity: str


class ValidatedCandidate(BaseModel):
    """Accepted candidate carrying both original chunk and normalized text."""

    model_config = ConfigDict(frozen=True)

    chunk: CandidateChunk
    normalized_text: str
    exact_hash: str
    fingerprints: ContentFingerprints | None = None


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
    document_a_id: str | None = None
    chunk_a_version: str = Field(min_length=1)
    chunk_b_id: str = Field(min_length=1)
    document_b_id: str | None = None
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


class ValidationCompleteness(StrEnum):
    COMPLETE = "complete"
    DEGRADED = "degraded"  # optional metadata was repaired, evidence retained
    INCOMPLETE = "incomplete"  # one or more evidence records were rejected


class Stage1Result(BaseModel):
    """Complete structured output of Stage 1 (Input Validation)."""

    model_config = ConfigDict(frozen=True)

    accepted: tuple[ValidatedCandidate, ...] = ()
    rejected: tuple[RejectedCandidate, ...] = ()
    exact_duplicates: tuple[DuplicateRecord, ...] = ()
    similarity_flags: tuple[SimilarityFlag, ...] = ()
    warnings: tuple[str, ...] = ()
    completeness: ValidationCompleteness = ValidationCompleteness.COMPLETE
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
    """Hash an unambiguous, version-scoped representation for indexing."""
    material = json.dumps([document_id, document_version, normalized_text],
                          ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(material).hexdigest()


def _is_json_value(value: Any, *, max_nodes: int = 10000, max_chars: int = 100000) -> bool:
    """Validate JSON values with bounded depth, nodes and total string length."""
    pending = [(value, 0, frozenset())]
    nodes = chars = 0
    while pending:
        current, depth, ancestors = pending.pop()
        nodes += 1
        if nodes > max_nodes or depth > 32:
            return False
        if type(current) is str:
            chars += len(current)
            if chars > max_chars:
                return False
            try:
                current.encode("utf-8", errors="strict")
            except UnicodeEncodeError:
                return False
        elif current is None or type(current) is bool:
            continue
        elif type(current) is int:
            if current.bit_length() > 4096:
                return False
        elif type(current) is float:
            if not math.isfinite(current):
                return False
        elif type(current) in (dict, list):
            if id(current) in ancestors or len(current) * (2 if type(current) is dict else 1) + nodes + len(pending) > max_nodes:
                return False
            path = ancestors | {id(current)}
            if type(current) is dict:
                if any(type(k) is not str for k in current):
                    return False
                for key, item in current.items():
                    pending.append((key, depth + 1, path))
                    pending.append((item, depth + 1, path))
            else:
                pending.extend((item, depth + 1, path) for item in current)
        else:
            return False
    return True


def _fingerprint(domain: str, *values: str) -> str:
    payload = json.dumps([domain, *values], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def raw_content_fingerprint(text: str) -> str:
    """Stage 1 raw-content-v1 fingerprint, independent of source identity."""
    return _fingerprint("raw-content-v1", text)


def content_fingerprints(chunk: CandidateChunk) -> ContentFingerprints:
    """Hash raw text, layout-aware NFC text and separately scoped source identities."""

    normalized = unicodedata.normalize("NFC", chunk.text.replace("\r\n", "\n").replace("\r", "\n"))
    normalized = "\n".join(re.sub(r"[^\S\n]+", " ", line).strip() for line in normalized.split("\n"))
    return ContentFingerprints(
        raw_content=raw_content_fingerprint(chunk.text),
        normalized_content=_fingerprint("normalized-content-v1", normalized),
        document_identity=_fingerprint("document-v1", chunk.document_id),
        version_identity=_fingerprint("version-v1", chunk.document_id, chunk.document_version),
        chunk_identity=_fingerprint("chunk-v1", *_source_identity(chunk)),
    )


def _source_identity(chunk: CandidateChunk) -> tuple[str, str, str]:
    return chunk.document_id, chunk.document_version, chunk.chunk_id


def _source_record(chunk: CandidateChunk) -> tuple[Any, ...]:
    # Retrieval signals may differ between observations of the same source.
    return (chunk.text, chunk.page_number, chunk.parent_id, chunk.section_path,
            chunk.provenance, chunk.metadata)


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

    raw_location = raw.get("location")
    if raw_location is None:
        location: dict[str, Any] | None = None
    elif isinstance(raw_location, dict):
        location = dict(raw_location)
    else:
        return None, RejectedCandidate(
            index=index,
            chunk_id=chunk_id,
            reason="invalid_location",
            detail="location must be a dict or None",
        )

    raw_source_block_ids = raw.get("source_block_ids")
    if raw_source_block_ids is not None:
        if isinstance(raw_source_block_ids, (list, tuple)) and all(
            isinstance(b, str) for b in raw_source_block_ids
        ):
            source_block_ids: tuple[str, ...] = tuple(raw_source_block_ids)
        else:
            return None, RejectedCandidate(
                index=index,
                chunk_id=chunk_id,
                reason="invalid_source_block_ids",
                detail="source_block_ids must be a list/tuple of strings or None",
            )
    elif isinstance(raw.get("block_id"), str) and raw["block_id"].strip():
        source_block_ids = (raw["block_id"],)
    else:
        source_block_ids = ()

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
            generation_id=raw.get("generation_id"),
            representation_id=raw.get("representation_id"),
            page_start=raw.get("page_start"),
            page_end=raw.get("page_end"),
            location=location,
            source_block_ids=source_block_ids,
            exact_digest=raw.get("exact_digest"),
            char_start=raw.get("char_start"),
            char_end=raw.get("char_end"),
            cell=raw.get("cell"),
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

    if len(raw_candidates) > config.max_candidate_count:
        raise ValueError("Candidate count exceeds max_candidate_count")
    total_chars = 0
    for raw in raw_candidates:
        text = raw.text if isinstance(raw, CandidateChunk) else raw.get("text") if isinstance(raw, dict) else None
        if isinstance(text, str):
            total_chars += len(text)
            if total_chars > config.max_total_text_chars:
                raise ValueError("Candidate text exceeds max_total_text_chars")

    def valid_metadata(value: Any) -> bool:
        return _is_json_value(value, max_nodes=config.max_metadata_nodes, max_chars=config.max_metadata_chars)

    accepted: list[ValidatedCandidate] = []
    rejected: list[RejectedCandidate] = []
    exact_duplicates: list[DuplicateRecord] = []
    similarity_flags: list[SimilarityFlag] = []
    warnings: list[str] = []

    parsed: list[tuple[int, CandidateChunk, str]] = []
    first_by_identity: dict[tuple[str, str, str], CandidateChunk] = {}
    conflicting: set[tuple[str, str, str]] = set()
    for index, raw in enumerate(raw_candidates):
        def field(name: str, default: Any = None) -> Any:
            return getattr(raw, name, default) if isinstance(raw, CandidateChunk) else raw.get(name, default) if isinstance(raw, dict) else default

        text = field("text")
        if isinstance(text, str) and len(text) > config.max_chunk_chars:
            rejected.append(RejectedCandidate(index=index, reason="oversized_text", detail="Chunk exceeds max_chunk_chars"))
            continue
        if any(isinstance(field(name), str) and len(field(name)) > config.max_identity_chars
               for name in ("document_id", "document_version", "chunk_id", "parent_id")):
            rejected.append(RejectedCandidate(index=index, reason="oversized_identity", detail="Source identifier exceeds max_identity_chars"))
            continue
        path, subqueries = field("section_path"), field("sub_query_ids")
        if ((isinstance(path, (list, tuple)) and len(path) > config.max_path_parts) or
                (isinstance(subqueries, (list, tuple)) and len(subqueries) > config.max_sub_query_ids)):
            rejected.append(RejectedCandidate(index=index, reason="oversized_structure", detail="Source path or query associations exceed configured limits"))
            continue
        if (isinstance(path, (list, tuple)) and sum(len(p) for p in path if isinstance(p, str)) > config.max_metadata_chars or
                isinstance(subqueries, (list, tuple)) and any(isinstance(q, str) and len(q) > config.max_identity_chars for q in subqueries)):
            rejected.append(RejectedCandidate(index=index, reason="oversized_structure", detail="Source path or query identifiers exceed configured limits"))
            continue
        provenance = field("provenance")
        if provenance is not None and (not isinstance(provenance, dict) or not valid_metadata(provenance)):
            rejected.append(RejectedCandidate(index=index, reason="invalid_metadata", detail="Provenance must contain bounded finite JSON values"))
            continue
        if isinstance(raw, dict):
            def valid_number(value: Any) -> bool:
                if type(value) not in (int, float):
                    return False
                try:
                    return math.isfinite(value)
                except OverflowError:
                    return False
            if (any(raw.get(key) is not None and not valid_number(raw[key])
                    for key in ("vector_score", "keyword_score")) or
                    (raw.get("fused_rank") is not None and
                     (type(raw["fused_rank"]) is not int or raw["fused_rank"] < 1))):
                rejected.append(RejectedCandidate(index=index, reason="invalid_retrieval_signal", detail="Scores must be finite numbers and rank a positive integer"))
                continue
            if raw.get("page_number") is not None and type(raw["page_number"]) is not int:
                rejected.append(RejectedCandidate(index=index, reason="invalid_page_number", detail="Page number must be an integer or None"))
                continue
        # Optional descriptive metadata may be omitted if malformed. Never
        # repair an explicit source-identity disagreement in that metadata.
        metadata = raw.metadata if isinstance(raw, CandidateChunk) else raw.get("metadata") if isinstance(raw, dict) else None
        if metadata is not None and (not isinstance(metadata, dict) or not valid_metadata(metadata)):
            identity_fields = ("document_id", "document_version", "chunk_id")
            has_identity = isinstance(metadata, dict) and any(k in metadata for k in identity_fields)
            if not has_identity:
                raw = (raw.model_copy(update={"metadata": {}}) if isinstance(raw, CandidateChunk)
                       else {**raw, "metadata": {}})
                warnings.append(f"metadata:invalid_optional_omitted:{index}")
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

        if (chunk.signals.fused_rank is not None and chunk.signals.fused_rank > 2**63 - 1) or (
                chunk.page_number is not None and abs(chunk.page_number) > 2**63 - 1):
            rejected.append(RejectedCandidate(index=index, reason="invalid_numeric_range", detail="Rank or page number exceeds the supported integer range"))
            continue
        if chunk.parent_id is not None and (not chunk.parent_id.strip() or chunk.parent_id != chunk.parent_id.strip()
                or any(unicodedata.category(c) == "Cc" for c in chunk.parent_id)):
            rejected.append(RejectedCandidate(index=index, reason="invalid_parent_identity", detail="Parent identifier must be a non-blank source identifier"))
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

        try:
            for value in (chunk.document_id, chunk.document_version, chunk.chunk_id, chunk.text,
                          *(chunk.section_path), *(chunk.signals.sub_query_ids),
                          *((chunk.parent_id,) if chunk.parent_id is not None else ())):
                value.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            rejected.append(RejectedCandidate(index=index, chunk_id=chunk.chunk_id,
                reason="invalid_unicode", detail="Source contains an unpaired Unicode surrogate"))
            continue
        if any(value != value.strip() or any(unicodedata.category(c) == "Cc" for c in value)
               for value in (chunk.document_id, chunk.document_version, chunk.chunk_id)):
            rejected.append(RejectedCandidate(index=index, chunk_id=chunk.chunk_id,
                reason="invalid_identity", detail="Source identifiers contain surrounding whitespace or control characters"))
            continue
        if "\x00" in chunk.text:
            rejected.append(RejectedCandidate(index=index, chunk_id=chunk.chunk_id,
                reason="corrupt_text", detail="Source text contains a null character"))
            continue
        if not valid_metadata(chunk.metadata) or not valid_metadata(chunk.provenance):
            rejected.append(RejectedCandidate(index=index, chunk_id=chunk.chunk_id,
                reason="invalid_metadata", detail="Metadata and provenance must contain finite JSON values"))
            continue
        identity = _source_identity(chunk)
        mismatched = any(
            record.get(field) is not None and record[field] != expected
            for record in (chunk.provenance, chunk.metadata)
            for field, expected in zip(("document_id", "document_version", "chunk_id"), identity)
        )
        if mismatched:
            rejected.append(RejectedCandidate(index=index, chunk_id=chunk.chunk_id,
                reason="identity_metadata_mismatch", detail="Source identity disagrees with metadata or provenance"))
            continue
        prior = first_by_identity.setdefault(identity, chunk)
        if _source_record(prior) != _source_record(chunk):
            conflicting.add(identity)
        parsed.append((index, chunk, normalized))

    seen_identity: dict[tuple[str, str, str], int] = {}
    for index, chunk, normalized in parsed:
        identity = _source_identity(chunk)
        if identity in conflicting:
            rejected.append(RejectedCandidate(index=index, chunk_id=chunk.chunk_id,
                reason="conflicting_identity", detail="Records with the same source identity disagree"))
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
        if chunk.document_version == "unknown":
            warnings.append(f"identity:unknown_version:{chunk.chunk_id}")
        if "\ufffd" in chunk.text or any(
            unicodedata.category(c) == "Cc" and c not in "\t\n\r" for c in chunk.text
        ):
            warnings.append(f"integrity:suspicious_text:{chunk.chunk_id}")

        # Only identical source references can be deduplicated. Preserve raw
        # text, including meaningful whitespace and compatibility notation.
        exact_hash = _compute_exact_hash(chunk.document_id, chunk.document_version, chunk.text)
        matching_index = seen_identity.get(identity)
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

        seen_identity[identity] = len(accepted)
        accepted.append(
            ValidatedCandidate(
                chunk=chunk,
                normalized_text=normalized,
                exact_hash=exact_hash,
                fingerprints=content_fingerprints(chunk),
            )
        )

    # Parent references are document/version-local. Missing parents may be
    # resolved later, so only flag cycles actually present in this batch.
    parents = {_source_identity(a.chunk): a.chunk.parent_id for a in accepted}
    visited: set[tuple[str, str, str]] = set()
    for start in parents:
        trail: dict[tuple[str, str, str], int] = {}
        current = start
        while current in parents and current not in visited and current not in trail:
            trail[current] = len(trail)
            parent = parents[current]
            if not parent:
                break
            current = (current[0], current[1], parent)
        if current in trail and parents[current] and len(trail) - trail[current] > 1:
            warnings.append(f"integrity:parent_cycle:{current[0]}:{current[1]}:{current[2]}")
        visited.update(trail)

    # Similarity flagging is detection only and never deletes chunks.
    scorer: SimilarityFn = similarity_fn or lexical_jaccard_similarity
    method = "injected_similarity" if similarity_fn is not None else "lexical_jaccard_placeholder"
    token_sets: dict[int, set[str]] = {}

    def tokens(index: int) -> set[str]:
        if index not in token_sets:
            token_sets[index] = set(_TOKEN_RE.findall(accepted[index].normalized_text.casefold()))
        return token_sets[index]

    pair_count = len(accepted) * (len(accepted) - 1) // 2
    comparisons = 0
    for i, j in islice(combinations(range(len(accepted)), 2), min(pair_count, config.max_similarity_pairs)):
        left, right = accepted[i], accepted[j]
        if similarity_fn is None:
            a, b = tokens(i), tokens(j)
            score = len(a & b) / len(a | b) if a and b else 0.0
        else:
            score = scorer(left.normalized_text, right.normalized_text)
        if (isinstance(score, bool) or not isinstance(score, (int, float))
                or not 0.0 <= score <= 1.0 or not math.isfinite(score)):
            raise ValueError(f"similarity_fn returned out-of-range score: {score!r}")
        comparisons += 1
        if score >= config.semantic_flag_threshold:
            similarity_flags.append(
                SimilarityFlag(
                    chunk_a_id=left.chunk.chunk_id,
                    document_a_id=left.chunk.document_id,
                    chunk_a_version=left.chunk.document_version,
                    chunk_b_id=right.chunk.chunk_id,
                    document_b_id=right.chunk.document_id,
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
        rejected=tuple(sorted(rejected, key=lambda item: item.index)),
        exact_duplicates=tuple(exact_duplicates),
        similarity_flags=tuple(similarity_flags),
        warnings=tuple(warnings),
        completeness=(ValidationCompleteness.INCOMPLETE if rejected else
                      ValidationCompleteness.DEGRADED if any(w.startswith("metadata:invalid_optional_omitted:") for w in warnings)
                      else ValidationCompleteness.COMPLETE),
        metrics=metrics,
    )

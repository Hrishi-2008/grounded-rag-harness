"""Component D: Reranking, Evidence Assessment, and Context Engineering.

This package implements the eight-stage evidence pipeline for the
Grounded RAG Harness project:
    1. Input Validation
    2. Reranking
    3. Evidence Selection
    4. Provenance and Authority
    5. Contradiction and Gap Detection
    6. Query Coverage (Phase A before Stage 3, Phase B after Stage 5)
    7. Context Engineering
    8. Sufficiency and Packaging

Shared optimization utilities live under ``component_d.optimization`` and are
added incrementally as needed rather than creating a ninth processing stage.
"""

from .config import ComponentDConfig
from .contracts import (
    CandidateChunk,
    CitationRef,
    EvidenceInput,
    EvidencePackage,
    EvidenceStatus,
    PermissionScope,
    ProcessingError,
    ProcessingStatus,
    RetrievalSignals,
)

__all__ = [
    "CandidateChunk",
    "CitationRef",
    "ComponentDConfig",
    "EvidenceInput",
    "EvidencePackage",
    "EvidenceStatus",
    "PermissionScope",
    "ProcessingError",
    "ProcessingStatus",
    "RetrievalSignals",
]

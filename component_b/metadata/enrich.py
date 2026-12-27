"""M1 Metadata Enricher & Validator (docs/component_b.md section 4, M1 and "Integration with
Component A"). Pure rules, no ML. Input is A's NormalizedDocument plus the manifest."""

import logging
from pathlib import PurePosixPath

from component_b.a_schema import NormalizedDocument
from component_b.adapters import from_component_a
from component_b.chunker.config import CHUNKER_VERSION
from component_b.config import DEFAULT_ADAPTER_CONFIG, AdapterConfig
from component_b.contracts import BInputDocument, EnrichedDocument, IngestionManifest
from component_b.embedder.config import EMBEDDING_VERSION
from component_b.generation import build_generation

from .rules import doc_type_from_path

log = logging.getLogger("component_b.metadata")


def _title(doc: BInputDocument, manifest: IngestionManifest) -> str:
    if doc.title and doc.title.strip():
        return doc.title.strip()
    h1s = sorted(
        (s for s in doc.sections if s.level == 1), key=lambda s: (s.page_index, s.char_start)
    )
    if h1s:
        return h1s[0].title
    if manifest.filename:
        return manifest.filename
    if manifest.source_path:
        return PurePosixPath(manifest.source_path.replace("\\", "/")).name
    return doc.document_id


def enrich(
    record: NormalizedDocument,
    manifest: IngestionManifest,
    config: AdapterConfig = DEFAULT_ADAPTER_CONFIG,
    *,
    embedding_version: str = EMBEDDING_VERSION,
    representation_id: str | None = None,
) -> EnrichedDocument:
    """M1. Validates first (tenant, completed, security passed, ACL, trusted manifest: see the
    adapter), then resolves doc_type and title, then computes the generation identity.
    `embedding_version` is the ACTIVE embedding version the document will be indexed with."""
    doc = from_component_a(record, manifest, config)

    flags: list[str] = []
    doc_type = (doc.doc_type or "").strip()
    if not doc_type and manifest.source_path:
        doc_type = doc_type_from_path(manifest.source_path) or ""
    if not doc_type:
        doc_type = "unknown"
        flags.append("doc_type_unknown")
    if doc.effective_date is None:
        flags.append("effective_date_missing")
    if doc.language and not doc.language.lower().startswith("en"):
        # the embedding model is English-only: indexed anyway, but check recall on samples
        flags.append(f"language_not_english:{doc.language}")
    if doc.processing_status == "partial":
        flags.append("partial_input")

    if config.known_groups is not None:
        for group in doc.access_control:
            if group not in config.known_groups:
                flags.append(f"acl_unknown_group:{group}")
                log.warning(
                    "ACL names an unknown group: document_id=%s version=%s group=%s",
                    doc.document_id,
                    doc.document_version,
                    group,
                )

    data = doc.model_dump()
    data.update(
        doc_type=doc_type,
        title=_title(doc, manifest),
        page_count=len(doc.pages),
        section_count=len(doc.sections),
        flags=flags,
        generation=build_generation(
            doc,
            doc_type=doc_type,
            chunker_version=CHUNKER_VERSION,
            embedding_version=embedding_version,
            representation_id=representation_id,
        ),
    )
    return EnrichedDocument.model_validate(data)

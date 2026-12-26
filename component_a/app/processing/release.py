"""Stage 08 support: the representation descriptor made for each released record."""
import hashlib
from datetime import datetime, timezone

from app.schemas.companion import (
    Representation, access_digest, canonical_json, lineage_ref, policy_version, protected_digest, warning_codes,
)
from app.schemas.output import NormalizedDocument


def new_representation(record: NormalizedDocument, previous: Representation | None,
                       merged_cell_tables: list[str]) -> Representation:
    """Describes one release of a record. previous is the document's latest release, if any.

    The ID comes from this attempt's ingestion_id and the exact protected record, so two releases never
    share an ID, even when a later one has the same text, policies and access as an older one.
    """
    p = record.provenance
    digest = protected_digest(record)
    seed = canonical_json([record.tenant_id, record.document_id, record.document_version,
                           record.ingestion_id, digest])
    if previous is None:
        action = "new"
    elif previous.document_version != record.document_version:
        action = "revision"
    else:
        action = "reprocess"
    return Representation(
        representation_id="rep-" + hashlib.sha256(seed).hexdigest()[:32],
        generation=previous.generation + 1 if previous else 1,
        representation_action=action,
        supersedes=previous.representation_id if previous else None,
        tenant_id=record.tenant_id, document_id=record.document_id,
        document_version=record.document_version, ingestion_id=record.ingestion_id,
        content_hash=record.content_hash, protected_digest=digest,
        access_digest=access_digest(record.access_context),
        policy_version=policy_version(p.security_policy_version, p.redaction_policy_version),
        extractor_version=p.pipeline_version, lineage_ref=lineage_ref(p.source_id, p.source_ref),
        processing_status=record.processing_status, warning_codes=warning_codes(record),
        merged_cell_tables=sorted(set(merged_cell_tables)),
        released_at=datetime.now(timezone.utc).replace(microsecond=0),
    )

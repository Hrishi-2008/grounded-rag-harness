"""Generation identity (docs/component_b.md section 24).

A *generation* is one indexed rendition of (tenant_id, document_id, document_version). The same
version can be reprocessed by A or re-labelled by the manifest (new ACL, new trust level, new
policy); each distinct result is a new generation, so old content or old permissions can never be
mistaken for the current ones. All functions are pure and deterministic.

    protected_digest  sha256 of the protected page texts in order: the text B really indexes.
                      NOT A's original-bytes `content_hash` (kept as `original_content_hash`).
    acl_digest        sha256 of the sorted, de-duplicated principals.
    policy_digest     sha256 of trust_level, doc_type, effective_date and A's security and
                      redaction policy versions.
    generation_id     sha256 over the three digests, chunker_version, embedding_version,
                      representation_id and tenant_id, document_id, document_version.

`representation_id` stays None until A sends a representation descriptor. B never invents one.
"""

import hashlib
import json
from collections.abc import Iterable, Sequence

from component_b.contracts import BInputDocument, Generation

GENERATION_SCHEME = "b-generation-v1"


def _sha256(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def protected_digest(page_texts: Iterable[str]) -> str:
    """Each text is length-prefixed, so moving text across a page boundary changes the digest."""
    h = hashlib.sha256()
    for text in page_texts:
        raw = text.encode("utf-8")
        h.update(f"{len(raw)}:".encode("ascii"))
        h.update(raw)
    return h.hexdigest()


def acl_digest(principals: Sequence[str]) -> str:
    return _sha256("\n".join(sorted(set(principals))))


def policy_digest(
    *,
    trust_level: str,
    doc_type: str,
    effective_date: str | None,
    security_policy_version: str,
    redaction_policy_version: str,
) -> str:
    canonical = json.dumps(
        {
            "trust_level": trust_level,
            "doc_type": doc_type,
            "effective_date": effective_date,
            "security_policy_version": security_policy_version,
            "redaction_policy_version": redaction_policy_version,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return _sha256(canonical)


def generation_id_for(
    *,
    tenant_id: str,
    document_id: str,
    document_version: str,
    protected_digest: str,
    acl_digest: str,
    policy_digest: str,
    chunker_version: str,
    embedding_version: str,
    representation_id: str | None,
) -> str:
    canonical = json.dumps(
        {
            "scheme": GENERATION_SCHEME,
            "tenant_id": tenant_id,
            "document_id": document_id,
            "document_version": document_version,
            "protected_digest": protected_digest,
            "acl_digest": acl_digest,
            "policy_digest": policy_digest,
            "chunker_version": chunker_version,
            "embedding_version": embedding_version,
            "representation_id": representation_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return _sha256(canonical)


def build_generation(
    doc: BInputDocument,
    *,
    doc_type: str,
    chunker_version: str,
    embedding_version: str,
    representation_id: str | None = None,
) -> Generation:
    """Identity of `doc` as it would be indexed now. `doc` is already validated (tenant,
    completed, security passed, ACL resolved, trusted trust_level)."""
    protected = protected_digest(page.text for page in doc.pages)
    acl = acl_digest(doc.access_control)
    policy = policy_digest(
        trust_level=doc.trust_level.value,
        doc_type=doc_type,
        effective_date=doc.effective_date.isoformat() if doc.effective_date else None,
        security_policy_version=doc.provenance.security_policy_version,
        redaction_policy_version=doc.provenance.redaction_policy_version,
    )
    return Generation(
        generation_id=generation_id_for(
            tenant_id=doc.tenant_id,
            document_id=doc.document_id,
            document_version=doc.document_version,
            protected_digest=protected,
            acl_digest=acl,
            policy_digest=policy,
            chunker_version=chunker_version,
            embedding_version=embedding_version,
            representation_id=representation_id,
        ),
        original_content_hash=doc.content_hash,
        protected_digest=protected,
        acl_digest=acl,
        policy_digest=policy,
        chunker_version=chunker_version,
        embedding_version=embedding_version,
        representation_id=representation_id,
        source_ingested_at=doc.provenance.ingested_at,
    )

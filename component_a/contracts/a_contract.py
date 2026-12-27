"""Component A's companion contract, v1, using only the Python standard library.

Other components can copy or import this one file instead of importing A's code, so they need no
sys.path changes and none of A's scanners, parsers or detectors:

    import json
    from a_contract import delivery_problems, compare
    delivery = json.loads(text)
    problems = delivery_problems(delivery)      # [] means the descriptor matches the document

Field-by-field validation uses the JSON Schemas next to this file (contracts/schema/*.schema.json),
for example with the jsonschema package. This file adds the checks a schema cannot express: the
digests, and that the descriptor and the document describe the same release.
A's own code does the same checks in app/schemas/companion.py; a test keeps the two in step.
"""
import hashlib
import json

REPRESENTATION_SCHEMA = "component-a.representation/1"
DELIVERY_SCHEMA = "component-a.delivery/1"
NOTICE_SCHEMA = "component-a.notice/1"
RECEIPT_SCHEMA = "component-a.receipt/1"
DOCUMENT_SCHEMA = "1.0"


def canonical_json(value) -> bytes:
    """Sorted keys, no spaces, UTF-8, non-ASCII characters kept as they are."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def digest(value) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value)).hexdigest()


def delivery_problems(delivery: dict) -> list[str]:
    """Every way a Delivery fails to bind its descriptor to its document. Empty when it is sound."""
    if not isinstance(delivery, dict) or delivery.get("schema_version") != DELIVERY_SCHEMA:
        return [f"not a {DELIVERY_SCHEMA} record"]
    rep, doc = delivery.get("representation"), delivery.get("document")
    if not isinstance(rep, dict) or rep.get("schema_version") != REPRESENTATION_SCHEMA:
        return [f"representation is not a {REPRESENTATION_SCHEMA} record"]
    if not isinstance(doc, dict) or doc.get("schema_version") != DOCUMENT_SCHEMA:
        return [f"document is not a NormalizedDocument {DOCUMENT_SCHEMA}"]
    p = doc.get("provenance") or {}
    expected = {
        "tenant_id": doc.get("tenant_id"), "document_id": doc.get("document_id"),
        "document_version": doc.get("document_version"), "ingestion_id": doc.get("ingestion_id"),
        "content_hash": doc.get("content_hash"), "processing_status": doc.get("processing_status"),
        "protected_digest": digest(doc), "access_digest": digest(doc.get("access_context")),
        "policy_version": f"{p.get('security_policy_version')}|{p.get('redaction_policy_version')}",
        "extractor_version": p.get("pipeline_version"),
        "lineage_ref": f"{p.get('source_id')}:{p.get('source_ref')}",
        "warning_codes": sorted({w.get("code") for w in doc.get("warnings", [])}),
    }
    problems = [f"{name} does not match the document" for name, value in expected.items() if rep.get(name) != value]
    if set(rep.get("merged_cell_tables", [])) - {t.get("table_id") for t in doc.get("tables", [])}:
        problems.append("merged_cell_tables names a table the document does not have")
    if doc.get("security_status") != "passed":
        problems.append("the security check did not pass")
    if doc.get("redaction_status") not in ("applied", "not_required"):
        problems.append("protection did not finish")
    if any(page.get("text") != "\n\n".join(b.get("text") for b in page.get("blocks", []))
           for page in doc.get("pages", [])):
        problems.append("a page's text is not its blocks joined by blank lines")
    return problems


def compare(incoming: dict, current: dict | None) -> str:
    """How an incoming representation relates to the one an index holds now for the same document.

    "first"      nothing is held yet for this document
    "duplicate"  the same representation again (a redelivery): nothing to change
    "newer"      a later generation: replace what is held (text, access, or both may have changed)
    "stale"      an older generation: ignore it, never put it back
    Raises ValueError when the two belong to different tenants or documents.
    """
    if current is None:
        return "first"
    if (incoming.get("tenant_id"), incoming.get("document_id")) != (current.get("tenant_id"), current.get("document_id")):
        raise ValueError("the representations belong to different documents")
    if incoming.get("representation_id") == current.get("representation_id"):
        return "duplicate"
    return "newer" if incoming.get("generation", 0) > current.get("generation", 0) else "stale"

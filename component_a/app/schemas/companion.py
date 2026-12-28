"""Companion records, v1: what travels with a released document, and what is said about everything else.

NormalizedDocument 1.0 is not changed: its readers reject extra keys, so everything new lives in these
separate records, each with its own schema_version.

  Representation  one released generation of a document: which bytes, which protected text, under which
                  policies and access. A new one is made each time a document is released, so B can tell
                  a duplicate (same representation) from reprocessing (a new one for the same version).
  Delivery        the only thing B indexes: a Representation bound to the exact NormalizedDocument it
                  describes. It cannot be built for a record that fails the release check.
  IntakeNotice    the separate stream for jobs that deliver nothing: held, duplicate, rejected,
                  quarantined or failed. Never indexed.
  Receipt         B's answer for one Delivery: activated, duplicate, rejected or failed. Recording it
                  never starts a new ingestion.

Digests use canonical JSON (sorted keys, no spaces, UTF-8, non-ASCII kept as is) so any reader can
recompute them from the JSON it received; contracts/a_contract.py does the same with the standard library.
"""
import hashlib
import json
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from app.schemas.errors import HASH_PATTERN, VERSION_PATTERN, ErrorCode, WarningCode
from app.schemas.output import NormalizedDocument, Strict

REPRESENTATION_SCHEMA = "component-a.representation/1"
DELIVERY_SCHEMA = "component-a.delivery/1"
NOTICE_SCHEMA = "component-a.notice/1"
RECEIPT_SCHEMA = "component-a.receipt/1"
REPRESENTATION_ID_PATTERN = r"^rep-[0-9a-f]{32}$"


def canonical_json(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def digest(value) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value)).hexdigest()


def protected_digest(document: NormalizedDocument) -> str:
    """Digest of the exact released record: its protected text, tables, locations and access context."""
    return digest(document.model_dump(mode="json"))


def access_digest(access_context: dict) -> str:
    """Digest of the signed access context. A change in who may see a document changes this value."""
    return digest(access_context)


def policy_version(security_policy_version: str, redaction_policy_version: str) -> str:
    return f"{security_policy_version}|{redaction_policy_version}"


def lineage_ref(source_id: str, source_ref: str) -> str:
    """Where the bytes came from: the trusted source and its reference, as signed in the request."""
    return f"{source_id}:{source_ref}"


def warning_codes(document: NormalizedDocument) -> list[WarningCode]:
    return sorted({w.code for w in document.warnings}, key=lambda c: c.value)


class Representation(Strict):
    schema_version: Literal["component-a.representation/1"] = REPRESENTATION_SCHEMA
    representation_id: str = Field(pattern=REPRESENTATION_ID_PATTERN)   # unique for every release
    generation: int = Field(ge=1)                # 1, 2, 3 ... for this document, across all its versions
    # new: the document's first release. revision: a later version than the one it supersedes.
    # reprocess: the same version again, after a policy, access or pipeline change.
    representation_action: Literal["new", "revision", "reprocess"]
    supersedes: str | None = Field(default=None, pattern=REPRESENTATION_ID_PATTERN)

    tenant_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    document_version: str = Field(pattern=VERSION_PATTERN)
    ingestion_id: str = Field(min_length=1)      # the attempt that produced it; never the trace ID

    content_hash: str = Field(pattern=HASH_PATTERN)       # original bytes, the same as in the record
    protected_digest: str = Field(pattern=HASH_PATTERN)   # the released NormalizedDocument
    access_digest: str = Field(pattern=HASH_PATTERN)      # the signed access context
    policy_version: str = Field(min_length=1)             # "<security policy>|<redaction policy>"
    extractor_version: str = Field(min_length=1)          # A's pipeline version
    lineage_ref: str = Field(min_length=1)                # "<source_id>:<source_ref>"

    processing_status: Literal["completed", "partial"]
    warning_codes: list[WarningCode] = Field(default_factory=list)
    merged_cell_tables: list[str] = Field(default_factory=list)   # tables with merged cells A did not split
    released_at: datetime

    @model_validator(mode="after")
    def consistent(self):
        first = self.generation == 1
        if first != (self.supersedes is None) or first != (self.representation_action == "new"):
            raise ValueError("generation 1 is the only one that is 'new' and supersedes nothing")
        if self.supersedes == self.representation_id:
            raise ValueError("a representation cannot supersede itself")
        codes = [c.value for c in self.warning_codes]
        if codes != sorted(set(codes)) or self.merged_cell_tables != sorted(set(self.merged_cell_tables)):
            raise ValueError("warning_codes and merged_cell_tables are sorted and unique")
        return self


def binding_problems(representation: Representation, document: NormalizedDocument) -> list[str]:
    """Every way a descriptor can fail to match its document, and a document can fail the release rules."""
    p, problems = document.provenance, []
    pairs = {
        "tenant_id": document.tenant_id, "document_id": document.document_id,
        "document_version": document.document_version, "ingestion_id": document.ingestion_id,
        "content_hash": document.content_hash, "processing_status": document.processing_status,
        "protected_digest": protected_digest(document), "access_digest": access_digest(document.access_context),
        "policy_version": policy_version(p.security_policy_version, p.redaction_policy_version),
        "extractor_version": p.pipeline_version, "lineage_ref": lineage_ref(p.source_id, p.source_ref),
        "warning_codes": warning_codes(document),
    }
    problems += [f"{name} does not match the document" for name, value in pairs.items()
                 if getattr(representation, name) != value]
    unknown_tables = set(representation.merged_cell_tables) - {t.table_id for t in document.tables}
    if unknown_tables:
        problems.append("merged_cell_tables names a table the document does not have")
    if document.security_status != "passed":
        problems.append("the security check did not pass")
    if document.redaction_status not in ("applied", "not_required"):
        problems.append("protection did not finish")
    for page in document.pages:
        if page.text != "\n\n".join(b.text for b in page.blocks):
            problems.append("a page's text is not its blocks joined by blank lines")
            break
    return problems


class Delivery(Strict):
    """The only record B indexes. Building one checks the binding, so a mismatch never leaves A."""
    schema_version: Literal["component-a.delivery/1"] = DELIVERY_SCHEMA
    representation: Representation
    document: NormalizedDocument

    @model_validator(mode="after")
    def bound(self):
        problems = binding_problems(self.representation, self.document)
        if problems:
            raise ValueError("; ".join(problems))
        return self


class IntakeNotice(Strict):
    """A job that delivered nothing. Safe IDs and codes only; never indexed."""
    schema_version: Literal["component-a.notice/1"] = NOTICE_SCHEMA
    ingestion_id: str = Field(min_length=1)
    trace_id: str = Field(min_length=1)
    tenant_id: str | None = None
    document_id: str | None = None
    document_version: str | None = Field(default=None, pattern=VERSION_PATTERN)
    status: Literal["held", "duplicate", "rejected", "quarantined", "failed"]
    error_code: ErrorCode | None = None          # null only for held records
    retryable: bool = False
    failed_pages: list[int] = Field(default_factory=list)
    warning_codes: list[WarningCode] = Field(default_factory=list)
    existing_representation_id: str | None = Field(default=None, pattern=REPRESENTATION_ID_PATTERN)
    indexable: Literal[False] = False

    @model_validator(mode="after")
    def consistent(self):
        if (self.status == "held") == (self.error_code is not None):
            raise ValueError("held notices have no error_code; every other notice has one")
        if self.existing_representation_id and self.status != "duplicate":
            raise ValueError("existing_representation_id is only for duplicates")
        return self


class Receipt(Strict):
    """B's answer for one Delivery, sent back through the trusted intake channel."""
    schema_version: Literal["component-a.receipt/1"] = RECEIPT_SCHEMA
    representation_id: str = Field(pattern=REPRESENTATION_ID_PATTERN)
    tenant_id: str = Field(min_length=1)
    status: Literal["activated", "duplicate", "rejected", "failed"]
    error_code: str | None = Field(default=None, pattern=r"^[A-Z][A-Z0-9_]{0,63}$")   # B's own code, never content

"""Stage 02 support: stable document IDs, versions, and a record of every attempt, kept in SQLite.

Identity comes from the trusted source (tenant_id + source_ref), never from the filename or title.
The hash only says whether the bytes match. Two tenants with identical bytes stay separate documents.

Tables:
  documents  one row per logical document: (tenant_id, source_ref) -> document_id
  versions   one row per distinct content of a document: version, hash, action, latest status
  attempts   one row per upload, including rejections and duplicates, with its outcome record
  records    every assembled NormalizedDocument (already masked), and whether it was released to B
  representations  one row per release: the descriptor sent with the record, and B's latest receipt

A version is reused only when the bytes, the policies, the pipeline and the signed access context all
match. A change in any of them reprocesses the same version and releases a new representation.
"""
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from app.schemas.companion import Receipt, Representation
from app.schemas.errors import OutcomeRecord
from app.schemas.output import NormalizedDocument

ATTEMPT_STATUSES = {"processing", "completed", "partial", "failed", "rejected", "quarantined", "duplicate"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id  TEXT NOT NULL UNIQUE,
    tenant_id    TEXT NOT NULL,
    source_ref   TEXT NOT NULL,
    UNIQUE (tenant_id, source_ref)
);
CREATE TABLE IF NOT EXISTS versions (
    document_id      TEXT NOT NULL,
    version          INTEGER NOT NULL,
    content_hash     TEXT NOT NULL,
    version_action   TEXT NOT NULL,
    previous_version TEXT,
    status           TEXT NOT NULL,
    policy_key       TEXT NOT NULL,
    PRIMARY KEY (document_id, version)
);
CREATE TABLE IF NOT EXISTS attempts (
    ingestion_id             TEXT PRIMARY KEY,
    trace_id                 TEXT NOT NULL,
    tenant_id                TEXT,
    source_id                TEXT NOT NULL,
    source_ref               TEXT NOT NULL,
    document_id              TEXT,
    version                  INTEGER,
    content_hash             TEXT,
    status                   TEXT NOT NULL,
    error_code               TEXT,
    outcome_json             TEXT,
    security_policy_version  TEXT NOT NULL,
    redaction_policy_version TEXT NOT NULL,
    pipeline_version         TEXT NOT NULL,
    started_at               TEXT NOT NULL,
    finished_at              TEXT
);
CREATE TABLE IF NOT EXISTS records (
    ingestion_id      TEXT PRIMARY KEY,
    document_id       TEXT NOT NULL,
    document_version  TEXT NOT NULL,
    processing_status TEXT NOT NULL,
    released          INTEGER NOT NULL,
    record_json       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS representations (
    representation_id TEXT PRIMARY KEY,
    tenant_id         TEXT NOT NULL,
    document_id       TEXT NOT NULL,
    document_version  TEXT NOT NULL,
    generation        INTEGER NOT NULL,
    ingestion_id      TEXT NOT NULL UNIQUE,
    descriptor_json   TEXT NOT NULL,
    receipt_status    TEXT,
    receipt_json      TEXT,
    UNIQUE (document_id, generation)
);
"""


@dataclass
class Previous:                 # the latest version row for a document
    version: int
    content_hash: str
    policy_key: str
    status: str


def decide_version(prev: Previous | None, new_hash: str, policy_key: str) -> tuple[str, int]:
    """new, revision, duplicate or reprocess, and the version number to use."""
    if prev is None:
        return "new", 1
    if prev.content_hash == new_hash:
        if prev.status == "completed" and prev.policy_key == policy_key:
            return "duplicate", prev.version
        return "reprocess", prev.version     # same bytes, but a failed attempt or a changed policy
    return "revision", prev.version + 1


def policy_key(security_policy_version: str, redaction_policy_version: str, pipeline_version: str,
               access: str) -> str:
    """A result is reused only if it was produced under the same policies, pipeline and access context.

    access is the digest of the signed access context, so a narrower or wider group list is never
    treated as a duplicate of the old one.
    """
    return f"{security_policy_version}|{redaction_policy_version}|{pipeline_version}|{access}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class VersionTracker:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # --- documents and versions -------------------------------------------------------------
    def document_id_for(self, tenant_id: str, source_ref: str) -> str:
        """The same tenant and source reference always get the same document_id."""
        row = self.db.execute("SELECT document_id FROM documents WHERE tenant_id = ? AND source_ref = ?",
                              (tenant_id, source_ref)).fetchone()
        if row:
            return row["document_id"]
        with self.db:
            cur = self.db.execute("INSERT INTO documents (document_id, tenant_id, source_ref) VALUES (?, ?, ?)",
                                  (f"pending-{uuid.uuid4().hex}", tenant_id, source_ref))
            document_id = f"DOC{cur.lastrowid:03d}"
            self.db.execute("UPDATE documents SET document_id = ? WHERE seq = ?", (document_id, cur.lastrowid))
        return document_id

    def latest_version(self, document_id: str) -> Previous | None:
        row = self.db.execute(
            "SELECT version, content_hash, policy_key, status FROM versions WHERE document_id = ? "
            "ORDER BY version DESC LIMIT 1", (document_id,)).fetchone()
        return Previous(**dict(row)) if row else None

    def version_info(self, document_id: str, version: int) -> tuple[str, str | None]:
        """The version_action and previous_version a version was first given (kept when reprocessing)."""
        row = self.db.execute("SELECT version_action, previous_version FROM versions "
                              "WHERE document_id = ? AND version = ?", (document_id, version)).fetchone()
        return row["version_action"], row["previous_version"]

    def start_version(self, document_id: str, version: int, content_hash: str, version_action: str,
                      previous_version: str | None, policy: str) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO versions (document_id, version, content_hash, version_action, previous_version, "
                "status, policy_key) VALUES (?, ?, ?, ?, ?, 'processing', ?) "
                "ON CONFLICT (document_id, version) DO UPDATE SET status = 'processing', policy_key = ?",
                (document_id, version, content_hash, version_action, previous_version, policy, policy))

    # --- attempts and outcomes ----------------------------------------------------------------
    def record_start(self, ingestion_id: str, trace_id: str, tenant_id: str | None, source_id: str,
                     source_ref: str, security_policy_version: str, redaction_policy_version: str,
                     pipeline_version: str) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO attempts (ingestion_id, trace_id, tenant_id, source_id, source_ref, status, "
                "security_policy_version, redaction_policy_version, pipeline_version, started_at) "
                "VALUES (?, ?, ?, ?, ?, 'processing', ?, ?, ?, ?)",
                (ingestion_id, trace_id, tenant_id, source_id, source_ref, security_policy_version,
                 redaction_policy_version, pipeline_version, _now()))

    def attach_identity(self, ingestion_id: str, document_id: str, version: int, content_hash: str) -> None:
        with self.db:
            self.db.execute("UPDATE attempts SET document_id = ?, version = ?, content_hash = ? "
                            "WHERE ingestion_id = ?", (document_id, version, content_hash, ingestion_id))

    def finish(self, ingestion_id: str, status: str, outcome: OutcomeRecord | None = None) -> None:
        """Closes an attempt. A duplicate never changes the status of the version it points to."""
        if status not in ATTEMPT_STATUSES - {"processing"}:
            raise ValueError(f"unknown final status: {status}")
        with self.db:
            self.db.execute(
                "UPDATE attempts SET status = ?, error_code = ?, outcome_json = ?, finished_at = ? "
                "WHERE ingestion_id = ?",
                (status, outcome.error_code.value if outcome else None,
                 outcome.model_dump_json() if outcome else None, _now(), ingestion_id))
            row = self.db.execute("SELECT document_id, version FROM attempts WHERE ingestion_id = ?",
                                  (ingestion_id,)).fetchone()
            if row and row["version"] is not None and status != "duplicate":
                self.db.execute("UPDATE versions SET status = ? WHERE document_id = ? AND version = ?",
                                (status, row["document_id"], row["version"]))

    def save_record(self, record: NormalizedDocument, released: bool,
                    representation: Representation | None = None) -> None:
        """Keeps every assembled record. A released one is saved with its descriptor in one transaction."""
        if released != (representation is not None):
            raise ValueError("a released record needs its representation, and only a released one")
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO records (ingestion_id, document_id, document_version, processing_status, "
                "released, record_json) VALUES (?, ?, ?, ?, ?, ?)",
                (record.ingestion_id, record.document_id, record.document_version, record.processing_status,
                 int(released), record.model_dump_json()))
            if representation is not None:
                r = representation
                self.db.execute(
                    "INSERT INTO representations (representation_id, tenant_id, document_id, document_version, "
                    "generation, ingestion_id, descriptor_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (r.representation_id, r.tenant_id, r.document_id, r.document_version, r.generation,
                     r.ingestion_id, r.model_dump_json()))

    def record(self, ingestion_id: str) -> tuple[NormalizedDocument, bool] | None:
        row = self.db.execute("SELECT record_json, released FROM records WHERE ingestion_id = ?",
                              (ingestion_id,)).fetchone()
        return (NormalizedDocument.model_validate_json(row["record_json"]), bool(row["released"])) if row else None

    # --- representations and receipts ----------------------------------------------------------
    def _representation(self, where: str, args: tuple) -> Representation | None:
        row = self.db.execute(f"SELECT descriptor_json FROM representations WHERE {where} "
                              "ORDER BY generation DESC LIMIT 1", args).fetchone()
        return Representation.model_validate_json(row["descriptor_json"]) if row else None

    def representation(self, representation_id: str) -> Representation | None:
        return self._representation("representation_id = ?", (representation_id,))

    def representation_for(self, ingestion_id: str) -> Representation | None:
        return self._representation("ingestion_id = ?", (ingestion_id,))

    def latest_representation(self, document_id: str, document_version: str | None = None) \
            -> Representation | None:
        """The newest release of a document, or of one of its versions."""
        if document_version is None:
            return self._representation("document_id = ?", (document_id,))
        return self._representation("document_id = ? AND document_version = ?", (document_id, document_version))

    def record_receipt(self, receipt: Receipt) -> None:
        """Keeps B's latest answer for a delivery. Never starts, repeats or fails an ingestion."""
        row = self.db.execute("SELECT tenant_id FROM representations WHERE representation_id = ?",
                              (receipt.representation_id,)).fetchone()
        if row is None:
            raise ValueError("receipt for an unknown representation")
        if row["tenant_id"] != receipt.tenant_id:
            raise ValueError("receipt tenant does not match the representation")
        with self.db:
            self.db.execute("UPDATE representations SET receipt_status = ?, receipt_json = ? "
                            "WHERE representation_id = ?",
                            (receipt.status, receipt.model_dump_json(), receipt.representation_id))

    def receipt(self, representation_id: str) -> Receipt | None:
        row = self.db.execute("SELECT receipt_json FROM representations WHERE representation_id = ?",
                              (representation_id,)).fetchone()
        return Receipt.model_validate_json(row["receipt_json"]) if row and row["receipt_json"] else None

    def is_current(self, representation_id: str) -> bool:
        """True when no later release of the same document exists."""
        row = self.db.execute(
            "SELECT 1 FROM representations r WHERE r.representation_id = ? AND r.generation = "
            "(SELECT MAX(generation) FROM representations WHERE document_id = r.document_id)",
            (representation_id,)).fetchone()
        return row is not None

    def awaiting_receipt(self, tenant_id: str | None = None) -> list[str]:
        """Current representations B has not confirmed yet (no receipt, or B reported a failure).

        A superseded representation is never listed: sending it again could put old text back in the index.
        """
        sql = ("SELECT representation_id FROM representations r "
               "WHERE (receipt_status IS NULL OR receipt_status = 'failed') AND generation = "
               "(SELECT MAX(generation) FROM representations WHERE document_id = r.document_id)")
        args: tuple = ()
        if tenant_id is not None:
            sql, args = sql + " AND tenant_id = ?", (tenant_id,)
        return [r["representation_id"] for r in self.db.execute(sql + " ORDER BY rowid", args)]

    def outcome(self, ingestion_id: str) -> OutcomeRecord | None:
        row = self.db.execute("SELECT outcome_json FROM attempts WHERE ingestion_id = ?",
                              (ingestion_id,)).fetchone()
        return OutcomeRecord.model_validate_json(row["outcome_json"]) if row and row["outcome_json"] else None

    def attempts(self, tenant_id: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM attempts", ()
        if tenant_id is not None:
            sql, args = sql + " WHERE tenant_id = ?", (tenant_id,)
        return [dict(r) for r in self.db.execute(sql + " ORDER BY started_at, rowid", args)]

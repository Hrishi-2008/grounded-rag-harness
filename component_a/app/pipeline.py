"""Runs the eight stages in order and stops a job at the first problem.

01 Receive   verify the signed access context, read within the size limit, check format and structure
02 Identify  hash the original bytes; new, revision, reprocess or duplicate
03 Scan      YARA-X rules and PDF/DOCX risk checks; quarantine, or hold if a check fails
04 Route     choose the parser from the detected type
05 Extract   pages, blocks, heading paths, tables and locations; OCR for scanned PDF pages
06 Protect   normalize, mask personal data and secrets everywhere, re-scan
07 Assemble  provenance and status; validate the NormalizedDocument against the contract
08 Deliver   release the record with a new representation descriptor, or hold it (partial records
             while allow_partial_delivery is off). app/handoff.py turns every result into either a
             Delivery for B's index or an IntakeNotice, never both.

A stage either returns None (carry on), returns an OutcomeRecord (stop, for example a duplicate), or
raises IngestionError (stop with that code). A stopped job leaves its OutcomeRecord in the tracker and
never reaches Component B. ingest() returns a NormalizedDocument (released), a HeldRecord (kept in A)
or an OutcomeRecord (stopped).

Automatic retries: a risk check that timed out or broke (SCAN_FAILED) is run again, up to max_attempts
in all, and a page whose OCR timed out is read again the same way (app/parsers/ocr.py). Other codes stop
at once: another attempt would give the same answer, or the cause has to be fixed first.
"""
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import BinaryIO, Callable

from pydantic import ValidationError

from app.config import Settings
from app.ingestion.receiver import check_access, read_limited, verify_context
from app.ingestion.validator import Validated, validate
from app.ingestion.version_tracker import VersionTracker, decide_version, policy_key
from app.parsers import PARSERS, ParseResult
from app.parsers.ocr import apply_ocr
from app.processing.provenance import build_provenance
from app.processing.release import new_representation
from app.schemas.companion import access_digest
from app.schemas.errors import (
    OUTCOME_RULES, SAFE_MESSAGES, ErrorCode, ExistingDocument, IngestionError, OutcomeRecord, Retry,
)
from app.schemas.input import IngestionRequest
from app.schemas.output import NormalizedDocument, releasable
from app.security.malware_scanner import scan as run_risk_checks
from app.security.redactor import Protected, protect
from app.utils.hashing import content_hash
from app.utils.logger import log_stage


@dataclass
class HeldRecord:
    """A record that passed every check but is not sent to B: partial while allow_partial_delivery is off.

    The full record stays in A's tracker and can be released later if the team allows partial delivery.
    """
    ingestion_id: str
    trace_id: str
    document_id: str
    document_version: str
    processing_status: str
    failed_pages: list[int] = field(default_factory=list)
    warning_codes: list[str] = field(default_factory=list)
    reason: str = "Partial records are held while allow_partial_delivery is off"


@dataclass
class Job:
    request: IngestionRequest
    settings: Settings
    file: bytes | BinaryIO
    ingestion_id: str
    trace_id: str
    data: bytes | None = None
    validated: Validated | None = None
    content_hash: str | None = None
    document_id: str | None = None
    version: int | None = None
    version_action: str | None = None
    previous_version: str | None = None
    attempt: int = 1                     # raised by each automatic retry inside this job
    parser: Callable | None = None
    parsed: ParseResult | None = None
    protected: Protected | None = None
    record: NormalizedDocument | None = None
    result: NormalizedDocument | HeldRecord | None = None
    counts: dict | None = None           # numbers a stage adds to its log line

    @property
    def document_version(self) -> str | None:
        return f"v{self.version}" if self.version else None

    def outcome(self, code: ErrorCode, failed_pages: list[int] | None = None,
                existing: ExistingDocument | None = None) -> OutcomeRecord:
        """The record kept in A for a job that stops. Status and retry rule come from the code."""
        status, retry = OUTCOME_RULES[code]
        return OutcomeRecord(
            ingestion_id=self.ingestion_id, trace_id=self.trace_id,
            tenant_id=self.request.tenant_id or None,
            document_id=self.document_id, document_version=self.document_version,
            content_hash=self.content_hash, processing_status=status, error_code=code,
            message=SAFE_MESSAGES[code], failed_pages=failed_pages or [],
            retryable=retry is Retry.LIMITED, attempt=self.attempt,
            max_attempts=self.settings.max_attempts, existing=existing,
        )


Stage = Callable[[Job, VersionTracker], OutcomeRecord | None]


# --- 01 Receive ------------------------------------------------------------------------------
def receive(job: Job, tracker: VersionTracker) -> None:
    """Who is asking is checked first; only then are the bytes read and checked."""
    r, s = job.request, job.settings
    verify_context(s.context_signing_key.get_secret_value().encode(), r.tenant_id, r.source_id,
                   r.source_ref, r.access_context, r.context_signature)
    tenant = check_access(r.tenant_id, r.access_context, s.principal_format, s.tenant_id_case)
    if tenant != r.tenant_id:                             # one spelling of the tenant from here on
        job.request = r = r.model_copy(update={"tenant_id": tenant})
    job.data = read_limited(job.file, s.max_file_size_mb * 1024 * 1024)
    job.validated = validate(job.data, r.filename, r.declared_mime_type, s.allowed_types, s.max_pages,
                             s.max_render_pixels, s.ocr_dpi)


# --- 02 Identify -----------------------------------------------------------------------------
def identify(job: Job, tracker: VersionTracker) -> OutcomeRecord | None:
    """Hash the original bytes, find the document, and decide new, revision, reprocess or duplicate."""
    s = job.settings
    job.content_hash = content_hash(job.data)
    job.document_id = tracker.document_id_for(job.request.tenant_id, job.request.source_ref)
    policy = policy_key(s.security_policy_version, s.redaction_policy_version, s.pipeline_version,
                        access_digest(job.request.access_context))
    action, job.version = decide_version(tracker.latest_version(job.document_id), job.content_hash, policy)
    tracker.attach_identity(job.ingestion_id, job.document_id, job.version, job.content_hash)
    if action == "duplicate":
        existing = ExistingDocument(document_id=job.document_id, document_version=job.document_version)
        return job.outcome(ErrorCode.DUPLICATE_DOCUMENT, existing=existing)
    if action == "new":
        job.version_action, job.previous_version = "new", None
    elif action == "revision":
        job.version_action, job.previous_version = "revision", f"v{job.version - 1}"
    else:                                 # reprocess keeps what this version was first given
        job.version_action, job.previous_version = tracker.version_info(job.document_id, job.version)
    tracker.start_version(job.document_id, job.version, job.content_hash, job.version_action,
                          job.previous_version, policy)
    return None


# --- 03 Scan ---------------------------------------------------------------------------------
def scan(job: Job, tracker: VersionTracker) -> None:
    """Risk checks run before anything is unpacked or parsed."""
    run_risk_checks(job.data, job.validated.source_type, job.settings)


# --- 04 Route --------------------------------------------------------------------------------
def route(job: Job, tracker: VersionTracker) -> None:
    """Choose the parser from the type detected in stage 01, never from the filename."""
    job.parser = PARSERS.get(job.validated.source_type)
    if job.parser is None:
        raise IngestionError(ErrorCode.UNSUPPORTED_FORMAT)


# --- 05 Extract ------------------------------------------------------------------------------
def extract(job: Job, tracker: VersionTracker) -> None:
    """Read text, headings, tables and locations, with OCR for PDF pages that need it.

    A file with no readable content stops here: OCR_FAILED when OCR could not read any page,
    PARTIAL_EXTRACTION when the parser could not, EMPTY_FILE when every page is blank.
    """
    job.parsed = job.parser(job.data, job.settings)
    ocr_pages = apply_ocr(job.data, job.parsed, job.settings) if job.validated.source_type == "pdf" else 0
    pages = job.parsed.pages
    job.counts = {"page_count": len(pages), "pages_processed": sum(p.status == "ok" for p in pages),
                  "ocr_pages": ocr_pages}
    if not job.parsed.has_content:
        failed = [p.page_number for p in pages if p.status == "failed" and p.page_number]
        if any(p.status == "failed" for p in pages):
            ocr = any(e.code is ErrorCode.OCR_FAILED for e in job.parsed.errors)
            raise IngestionError(ErrorCode.OCR_FAILED if ocr else ErrorCode.PARTIAL_EXTRACTION, failed_pages=failed)
        raise IngestionError(ErrorCode.EMPTY_FILE)           # only blank pages: nothing to read


# --- 06 Protect ------------------------------------------------------------------------------
def protect_stage(job: Job, tracker: VersionTracker) -> None:
    """Normalize and mask everything B could read, including the title, then re-scan.

    Masking that breaks for any reason stops the job with REDACTION_FAILED: nothing unmasked leaves A.
    """
    try:
        job.protected = protect(job.parsed, job.request.title or job.parsed.title, job.settings)
    except IngestionError:
        raise
    except Exception:
        raise IngestionError(ErrorCode.REDACTION_FAILED)


# --- 07 Assemble -----------------------------------------------------------------------------
def document_status(pages, warnings) -> str:
    """Never completed when anything is missing: a failed page or text that may sit in an image."""
    missing = any(p.status == "failed" for p in pages) or \
        any(w.code.value == "IMAGE_TEXT_MAY_BE_MISSING" for w in warnings)
    return "partial" if missing else "completed"


def assemble(job: Job, tracker: VersionTracker) -> None:
    """Build the record and validate it against contract v1.0; any violation is SCHEMA_INVALID."""
    r, parsed, safe = job.request, job.parsed, job.protected
    try:
        job.record = NormalizedDocument(
            ingestion_id=job.ingestion_id, trace_id=job.trace_id,
            document_id=job.document_id, document_version=job.document_version,
            version_action=job.version_action, previous_version=job.previous_version,
            content_hash=job.content_hash, tenant_id=r.tenant_id,
            source_type=job.validated.source_type, mime_type=job.validated.mime_type,
            title=safe.title, language=r.language, page_count=len(safe.pages),
            provenance=build_provenance(r.source_id, r.source_ref, parsed.extractors, job.settings),
            access_context=r.access_context, pages=safe.pages, tables=safe.tables,
            processing_status=document_status(safe.pages, parsed.warnings), security_status="passed",
            redaction_status=safe.redaction_status, redaction_summary=safe.summary,
            failed_pages=sorted(p.page_number for p in safe.pages if p.status == "failed" and p.page_number),
            warnings=parsed.warnings, errors=parsed.errors,
        )
    except ValidationError:
        raise IngestionError(ErrorCode.SCHEMA_INVALID)


# --- 08 Deliver ------------------------------------------------------------------------------
def deliver(job: Job, tracker: VersionTracker) -> None:
    """Release only what passes the release check; keep every record in A either way."""
    record = job.record
    released = releasable(record, job.settings.allow_partial_delivery)
    representation = None
    if released:
        previous = tracker.latest_representation(record.document_id)
        representation = new_representation(record, previous, job.parsed.merged_tables)
        job.counts = {"representation_id": representation.representation_id}
    tracker.save_record(record, released=released, representation=representation)
    tracker.finish(job.ingestion_id, record.processing_status)
    if released:
        job.result = record
    else:
        job.result = HeldRecord(
            ingestion_id=record.ingestion_id, trace_id=record.trace_id, document_id=record.document_id,
            document_version=record.document_version, processing_status=record.processing_status,
            failed_pages=list(record.failed_pages), warning_codes=[w.code.value for w in record.warnings])


STAGES: list[tuple[str, Stage]] = [
    ("receive", receive), ("identify", identify), ("scan", scan), ("route", route), ("extract", extract),
    ("protect", protect_stage), ("assemble", assemble), ("deliver", deliver),
]


def stages_until(name: str) -> list[tuple[str, Stage]]:
    """The stages up to and including one, for testing a part of the pipeline on its own."""
    names = [n for n, _ in STAGES]
    return STAGES[: names.index(name) + 1]


# Codes that may clear on another try inside the same job. Everything else stops at once.
RETRIED_IN_JOB = {ErrorCode.SCAN_FAILED}


def run_stages(job: Job, stages: list[tuple[str, Stage]], tracker: VersionTracker) \
        -> Job | NormalizedDocument | HeldRecord | OutcomeRecord:
    for name, stage in stages:
        while True:
            started, outcome, retry, code = time.perf_counter(), None, False, None
            try:
                outcome = stage(job, tracker)
            except IngestionError as err:
                code = err.code
                retry = code in RETRIED_IN_JOB and job.attempt < job.settings.max_attempts
                if not retry:
                    outcome = job.outcome(code, err.failed_pages)
            counts, job.counts = job.counts or {}, None
            status = "retrying" if retry else (outcome.processing_status if outcome else "ok")
            log_stage(trace_id=job.trace_id, ingestion_id=job.ingestion_id, document_id=job.document_id,
                      document_version=job.document_version, stage=name, status=status,
                      error_code=code.value if code else (outcome.error_code.value if outcome else None),
                      attempt=job.attempt if job.attempt > 1 or retry else None,
                      duration_ms=int((time.perf_counter() - started) * 1000), **counts)
            if not retry:
                break
            job.attempt += 1              # the same stage runs again
        if outcome is not None:
            tracker.finish(job.ingestion_id, outcome.processing_status, outcome)
            return outcome                # later stages never run
    return job.result if job.result is not None else job


def new_ids() -> tuple[str, str]:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"ING-{stamp}-{uuid.uuid4().hex[:8]}", f"TRACE-{uuid.uuid4().hex[:12]}"


def ingest(file: bytes | BinaryIO, request: IngestionRequest, settings: Settings, tracker: VersionTracker,
           stages: list[tuple[str, Stage]] | None = None) -> NormalizedDocument | HeldRecord | OutcomeRecord | Job:
    """Component A's entry point. Every call is recorded as an attempt, whatever its outcome."""
    ingestion_id, trace_id = new_ids()
    job = Job(request=request, settings=settings, file=file, ingestion_id=ingestion_id, trace_id=trace_id)
    tracker.record_start(ingestion_id, trace_id, request.tenant_id or None, request.source_id,
                         request.source_ref, settings.security_policy_version,
                         settings.redaction_policy_version, settings.pipeline_version)
    return run_stages(job, STAGES if stages is None else stages, tracker)

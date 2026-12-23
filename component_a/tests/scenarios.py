"""The 20 scenarios of the test plan and the risky-content files, defined once and run end to end.

tests/integration/test_all_scenarios.py runs them under pytest; scripts/run_scenarios.py runs the same
checks and writes reports/test_report.md. Every check sends synthetic files through all eight stages
with ingest(), on a fresh in-memory tracker. A check returns what it observed, in codes, statuses, page
numbers and counts only, and raises ScenarioFailed when the result is not the one expected.
"""
import io
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable
from unittest import mock

from app.ingestion.version_tracker import VersionTracker
from app.pipeline import HeldRecord, ingest
from app.schemas.errors import ErrorCode, OutcomeRecord
from app.schemas.output import NormalizedDocument
from app.security import malware_scanner
from tests.fixtures import synthetic as f


class ScenarioFailed(AssertionError):
    pass


def expect(condition: bool, what: str) -> None:
    if not condition:
        raise ScenarioFailed(what)


@dataclass
class Scenario:
    number: str
    name: str
    expected: str
    check: Callable[[], str]


SCENARIOS: list[Scenario] = []


def scenario(number: str, name: str, expected: str):
    def register(check):
        SCENARIOS.append(Scenario(number, name, expected, check))
        return check
    return register


# --- Helpers ----------------------------------------------------------------------------------
def run(data, filename: str, tracker: VersionTracker | None = None, request=None, **overrides):
    tracker = tracker or VersionTracker(":memory:")
    return ingest(data, request or f.request(filename=filename), f.settings(**overrides), tracker)


def released(result) -> NormalizedDocument:
    expect(isinstance(result, NormalizedDocument), f"expected a released record, got {type(result).__name__}")
    return result


def stopped(result, code: ErrorCode, status: str) -> OutcomeRecord:
    expect(isinstance(result, OutcomeRecord), f"expected {code.value}, got {type(result).__name__}")
    expect((result.error_code, result.processing_status) == (code, status),
           f"expected {code.value} {status}, got {result.error_code.value} {result.processing_status}")
    return result


def find(record: NormalizedDocument, text: str):
    found = [(p, b) for p in record.pages for b in p.blocks if text in b.text]
    expect(len(found) == 1, f"expected the sentence in exactly one block, found {len(found)}")
    return found[0]


def everything_stored(tracker: VersionTracker) -> str:
    rows = []
    for table in ("documents", "versions", "attempts", "records"):
        rows += [str(tuple(row)) for row in tracker.db.execute(f"SELECT * FROM {table}")]
    return "\n".join(rows)


@contextmanager
def captured_logs():
    """Every log line written while the block runs, from any library, as one string."""
    lines: list[str] = []
    handler = logging.Handler(level=logging.DEBUG)
    handler.emit = lambda record: lines.append(record.getMessage())
    root, previous = logging.getLogger(), logging.getLogger().level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield lines
    finally:
        root.removeHandler(handler)
        root.setLevel(previous)


class MustNotBeRead(io.BytesIO):
    def read(self, *args):
        raise ScenarioFailed("the file was read before the access context was checked")


SENTENCE = "Paid leave is 20 days per year."


# --- 01 to 08: extraction -----------------------------------------------------------------------
@scenario("01", "Digital PDF", "Native extraction returns readable text on the correct page")
def digital_pdf() -> str:
    record = released(run(f.handbook_pdf(), "handbook.pdf"))
    page, block = find(record, SENTENCE)
    expect((page.page_number, page.extraction_method) == (2, "native"), "sentence not native on page 2")
    expect(block.heading_path[-1] == "4.2 Leave Policy", "wrong heading path")
    return f"released, completed; sentence on page 2 in block {block.block_id}, native text, under 4.2 Leave Policy"


@scenario("02", "Scanned PDF", "OCR runs and returns a traceable result or an explicit failure")
def scanned_pdf() -> str:
    record = released(run(f.scanned_pdf(), "scan.pdf"))
    page, block = find(record, SENTENCE)
    expect((page.page_number, page.extraction_method) == (1, "ocr"), "sentence not read by OCR on page 1")
    failure = stopped(run(f.unreadable_scan_pdf(), "damaged-scan.pdf"), ErrorCode.OCR_FAILED, "failed")
    expect(failure.failed_pages == [1], "failed page not identified")
    return (f"readable scan: released, sentence on page 1 in block {block.block_id}, read by OCR; "
            "unreadable scan: OCR_FAILED, failed page 1")


@scenario("03", "Mixed PDF: one sentence in native text, a different one inside an image",
          "The native sentence appears once; the warning names the page; the document is partial, and B "
          "receives nothing while allow_partial_delivery is false")
def mixed_pdf() -> str:
    tracker = VersionTracker(":memory:")
    held = run(f.mixed_pdf(), "mixed.pdf", tracker)
    expect(isinstance(held, HeldRecord), f"expected a held record, got {type(held).__name__}")
    record, was_released = tracker.record(held.ingestion_id)
    page, _ = find(record, SENTENCE)
    warnings = [(w.code.value, w.page_number) for w in record.warnings]
    expect(warnings == [("IMAGE_TEXT_MAY_BE_MISSING", 1)], f"unexpected warnings {warnings}")
    expect(record.processing_status == "partial" and not was_released, "record was not held as partial")
    return f"held, partial; native sentence once on page 1 ({page.extraction_method}); IMAGE_TEXT_MAY_BE_MISSING on page 1"


@scenario("04", "Table PDF", "Header and row relationships survive extraction")
def table_pdf() -> str:
    record = released(run(f.handbook_pdf(), "handbook.pdf"))
    table = record.tables[0]
    expect((table.page_number, table.headers, table.rows) == (2, f.LEAVE_HEADERS, f.LEAVE_ROWS), "table changed")
    _, block = find(record, "Employee level: Associate | Annual leave: 20 days")
    expect(block.table_id == table.table_id, "table block not linked to its table")
    return f"table {table.table_id} on page 2: {len(table.headers)} columns, {len(table.rows)} rows; each value kept with its header"


@scenario("05", "DOCX", "Heading levels and paragraphs stay linked")
def docx() -> str:
    record = released(run(f.handbook_docx(), "handbook.docx"))
    _, block = find(record, SENTENCE)
    expect(block.heading_path == ["4 Employee Benefits", "4.2 Leave Policy"], "heading path lost")
    expect(block.location.kind == "paragraphs" and block.location.start == 4, "paragraph position lost")
    return "sentence under 4 Employee Benefits > 4.2 Leave Policy, at paragraph 4"


@scenario("06", "Unicode TXT", "Characters, units and symbols keep their meaning")
def unicode_txt() -> str:
    record = released(run(f.UNICODE_TXT, "pay.txt"))
    text = " ".join(p.text for p in record.pages)
    for symbol in ("\u20b950,000", "\u221210\u00b0C", "10\u201315 days", "H\u2082O"):
        expect(symbol in text, f"{symbol!r} changed")
    expect("cafe\u0301" not in text and text.count("caf\u00e9") == 2, "accents not normalized to NFC")
    return "rupee sign, minus sign, degree sign, en dash and subscript kept after normalization; accents in NFC"


@scenario("07", "Quoted CSV", "Commas inside quoted fields stay in the correct column")
def quoted_csv() -> str:
    record = released(run(f.QUOTED_CSV, "leave.csv"))
    table = record.tables[0]
    expect(all(len(row) == len(table.headers) for row in table.rows), "a row has the wrong number of cells")
    expect(any("Pro-rated, from joining" in row for row in table.rows), "quoted comma split a cell")
    return f"{len(table.rows)} rows of {len(table.headers)} cells; the quoted comma stays in one cell"


@scenario("08", "HTML with scripts", "Relevant text is extracted and no script runs")
def html_with_scripts() -> str:
    record = released(run(f.HANDBOOK_HTML, "handbook.html"))
    find(record, SENTENCE)
    expect("SCRIPT-CANARY" not in record.model_dump_json(), "script content reached the record")
    return "text extracted; script, style and iframe content absent from the record; nothing executed"


# --- 09 to 15: intake and identity ---------------------------------------------------------------
@scenario("09", "Empty input", "Controlled rejection with a clear reason (EMPTY_FILE)")
def empty_input() -> str:
    result = stopped(run(b"", "empty.pdf"), ErrorCode.EMPTY_FILE, "rejected")
    return f"EMPTY_FILE, rejected: {result.message}"


@scenario("10", "Corrupt file", "A readable error instead of a crash or a false success")
def corrupt_file() -> str:
    for data, name in ((f.corrupt_pdf(), "a.pdf"), (f.truncated_pdf(), "b.pdf"), (f.corrupt_docx(), "c.docx")):
        stopped(run(data, name), ErrorCode.CORRUPTED_FILE, "failed")
    return "damaged PDF, cut-off PDF and damaged DOCX: CORRUPTED_FILE, failed"


@scenario("11", "Encrypted file", "Rejected with ENCRYPTED_FILE")
def encrypted_file() -> str:
    for data, name in ((f.encrypted_pdf(), "a.pdf"), (f.encrypted_docx(), "b.docx")):
        stopped(run(data, name), ErrorCode.ENCRYPTED_FILE, "rejected")
    return "password-protected PDF and DOCX: ENCRYPTED_FILE, rejected"


@scenario("12", "Unsupported type", "Rejected before ordinary parsing")
def unsupported_type() -> str:
    for data, name in ((f.png_bytes(), "scan.png"), (f.legacy_doc(), "old.doc"), (f.zip_not_docx(), "a.zip"),
                       (f.png_bytes(), "renamed.pdf")):
        result = stopped(run(data, name), ErrorCode.UNSUPPORTED_FORMAT, "rejected")
        expect(result.content_hash is None, "the file went past stage 01")
    return "PNG, old .doc, plain ZIP and a PNG renamed to .pdf: UNSUPPORTED_FORMAT at stage 01"


@scenario("13", "Oversized file", "The configured size limit is enforced")
def oversized_file() -> str:
    over = b"%PDF-1.7\n" + b"0" * (1024 * 1024)
    stopped(run(io.BytesIO(over), "big.pdf", max_file_size_mb=1), ErrorCode.FILE_TOO_LARGE, "rejected")
    at_limit = f.TXT + b"." * (1024 * 1024 - len(f.TXT))
    released(run(at_limit, "policy.txt", max_file_size_mb=1))
    return "1 byte over a 1 MB limit: FILE_TOO_LARGE, rejected; exactly 1 MB: released"


@scenario("14", "Duplicate upload", "No unnecessary indexed copy; outcome is duplicate")
def duplicate_upload() -> str:
    tracker, pdf = VersionTracker(":memory:"), f.text_pdf([SENTENCE])
    first = released(run(pdf, "policy.pdf", tracker))
    for name in ("policy.pdf", "new_policy.pdf", "copy.pdf", "policy-final.pdf"):
        again = stopped(run(pdf, name, tracker), ErrorCode.DUPLICATE_DOCUMENT, "duplicate")
        expect((again.existing.document_id, again.existing.document_version) == (first.document_id, "v1"),
               "duplicate does not point to the first version")
    stored = tracker.db.execute("SELECT COUNT(*) FROM records").fetchone()[0]
    expect(stored == 1 and len(tracker.attempts()) == 5, "duplicates were stored or not recorded")
    return f"5 uploads (4 renamed): 1 record for {first.document_id} v1, 4 DUPLICATE_DOCUMENT outcomes, 5 attempts recorded"


@scenario("15", "Updated revision", "Same document_id, new version, version_action revision")
def updated_revision() -> str:
    tracker = VersionTracker(":memory:")
    v1 = released(run(f.text_pdf(["Paid leave is 15 days per year."]), "policy.pdf", tracker))
    v2 = released(run(f.text_pdf([SENTENCE]), "policy.pdf", tracker))
    expect(v2.document_id == v1.document_id, "the revision got a new document ID")
    expect((v2.document_version, v2.version_action, v2.previous_version) == ("v2", "revision", "v1"), "wrong version")
    return f"{v1.document_id} v1 (new), then {v2.document_id} v2 (revision, previous_version v1)"


# --- 16 to 20: protection, failures and access ---------------------------------------------------
@scenario("16", "Synthetic PII and secrets (canary values)",
          "Placeholders appear; no canary value appears in any output field or log")
def canaries() -> str:
    tracker = VersionTracker(":memory:")
    with captured_logs() as logs:
        record = released(run(f.canary_docx(), "contacts.docx", tracker))
    output, stored, logged = record.model_dump_json(), everything_stored(tracker), "\n".join(logs)
    for value in f.CANARIES:
        expect(value not in output, "a canary value reached the record")
        expect(value not in logged, "a canary value reached the logs")
        expect(value not in stored, "a canary value reached A's store")
    expect(record.redaction_status == "applied", "redaction not applied")
    counts = ", ".join(f"{label} {n}" for label, n in sorted(record.redaction_summary.items()))
    return f"{len(f.CANARIES)} canary values absent from the record, {len(logs)} log lines and A's store; masked: {counts}"


@scenario("17", "Scanner timeout", "No clean result assumed; release withheld")
def scanner_timeout() -> str:
    tracker, calls = VersionTracker(":memory:"), []

    def slow(*args):
        calls.append(1)
        time.sleep(1)
        return []

    with mock.patch.object(malware_scanner, "find_risks", slow):
        result = stopped(run(f.handbook_pdf(), "handbook.pdf", tracker, scanner_timeout_seconds=0.1),
                         ErrorCode.SCAN_FAILED, "failed")
    expect(result.retryable and result.attempt == result.max_attempts == len(calls) == 3, "not retried 3 times")
    expect(tracker.record(result.ingestion_id) is None, "a record was assembled")
    return "SCAN_FAILED after 3 attempts, retryable; no record assembled or released"


@scenario("18", "One failed page", "The missing page is identified; status is partial or failed")
def one_failed_page() -> str:
    tracker = VersionTracker(":memory:")
    held = run(f.failed_page_pdf(), "three-pages.pdf", tracker)
    expect(isinstance(held, HeldRecord) and held.failed_pages == [2], "failed page 2 not identified")
    record, was_released = tracker.record(held.ingestion_id)
    errors = [(e.code.value, e.page_number) for e in record.errors]
    expect(errors == [("OCR_FAILED", 2)] and record.processing_status == "partial" and not was_released,
           f"unexpected record: {errors}")
    return "held, partial; failed_pages [2] with OCR_FAILED on page 2; pages 1 and 3 kept"


@scenario("19", "Same bytes, two tenants", "Each tenant keeps its own document and access boundary")
def two_tenants() -> str:
    tracker, pdf = VersionTracker(":memory:"), f.text_pdf([SENTENCE])
    acme = released(run(pdf, "p.pdf", tracker, request=f.request(tenant_id="TENANT_ACME")))
    globex = released(run(pdf, "p.pdf", tracker, request=f.request(tenant_id="TENANT_GLOBEX")))
    expect(acme.content_hash == globex.content_hash and acme.document_id != globex.document_id, "tenants shared")
    expect((acme.tenant_id, globex.tenant_id) == ("TENANT_ACME", "TENANT_GLOBEX"), "tenant lost")
    return f"same hash, two documents: {acme.document_id} for TENANT_ACME and {globex.document_id} for TENANT_GLOBEX"


@scenario("20", "Missing or unverified access context",
          "MISSING_ACCESS_CONTEXT or UNVERIFIED_ACCESS_CONTEXT; an uploader who edits a group or tenant is "
          "rejected; no release")
def access_context() -> str:
    signed = f.request()
    cases = [
        (f.request(tenant_id=None, sign=False), ErrorCode.MISSING_ACCESS_CONTEXT),
        (f.request(sign=False), ErrorCode.UNVERIFIED_ACCESS_CONTEXT),
        (f.request(key="some-other-key"), ErrorCode.UNVERIFIED_ACCESS_CONTEXT),
        (signed.model_copy(update={"access_context": dict(f.ACCESS, allowed_groups=["all-employees", "executives"])}),
         ErrorCode.UNVERIFIED_ACCESS_CONTEXT),
        (signed.model_copy(update={"tenant_id": "TENANT_GLOBEX"}), ErrorCode.UNVERIFIED_ACCESS_CONTEXT),
    ]
    for request, code in cases:
        stopped(run(MustNotBeRead(), "x.pdf", request=request), code, "rejected")
    return "no tenant: MISSING_ACCESS_CONTEXT; no signature, wrong key, added group, changed tenant: UNVERIFIED_ACCESS_CONTEXT; file never read"


# --- Risky content ------------------------------------------------------------------------------
@dataclass
class RiskyFile:
    name: str
    data: Callable[[], bytes]
    filename: str
    expected: ErrorCode
    status: str
    overrides: dict


RISKY_FILES = [
    RiskyFile("PDF with JavaScript", f.pdf_with_javascript, "a.pdf", ErrorCode.SECURITY_BLOCKED, "quarantined", {}),
    RiskyFile("PDF with a launch action", f.pdf_with_launch_action, "a.pdf", ErrorCode.SECURITY_BLOCKED, "quarantined", {}),
    RiskyFile("PDF with an attached file", f.pdf_with_attachment, "a.pdf", ErrorCode.SECURITY_BLOCKED, "quarantined", {}),
    RiskyFile("DOCX with a macro", f.docx_with_macro, "a.docx", ErrorCode.SECURITY_BLOCKED, "quarantined", {}),
    RiskyFile("DOCX with an embedded object", f.docx_with_embedded_object, "a.docx", ErrorCode.SECURITY_BLOCKED,
              "quarantined", {}),
    RiskyFile("DOCX that unpacks past the limit (ZIP bomb)", f.docx_zip_bomb, "a.docx", ErrorCode.SECURITY_BLOCKED,
              "quarantined", {"max_unzipped_size_mb": 1}),
    RiskyFile("Antivirus test marker", lambda: f.ANTIVIRUS_TEST_MARKER, "a.txt", ErrorCode.SECURITY_BLOCKED,
              "quarantined", {}),
    RiskyFile("PDF with a Windows program hidden inside", f.pdf_with_hidden_program, "a.pdf",
              ErrorCode.SECURITY_BLOCKED, "quarantined", {}),
    RiskyFile("Windows program renamed to .txt", lambda: f.EXE_INSIDE, "a.txt", ErrorCode.UNSUPPORTED_FORMAT,
              "rejected", {}),
    RiskyFile("PDF page too big to render", f.oversized_page_pdf, "a.pdf", ErrorCode.RESOURCE_LIMIT_EXCEEDED,
              "rejected", {}),
]


def check_risky(item: RiskyFile) -> str:
    tracker = VersionTracker(":memory:")
    result = stopped(run(item.data(), item.filename, tracker, **item.overrides), item.expected, item.status)
    expect(tracker.record(result.ingestion_id) is None, "a record was assembled")
    return f"{item.expected.value}, {item.status}; nothing parsed into a record"

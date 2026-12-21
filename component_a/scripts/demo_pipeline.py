"""Runs synthetic files through all eight stages and prints what B would receive, or why not.

Run from the component_a folder:  python -m scripts.demo_pipeline
Shows masking on a document full of made-up personal data and secrets, risky files being quarantined,
and a partial record being held. Synthetic files only; nothing is written to disk.
"""
from app.ingestion.version_tracker import VersionTracker
from app.pipeline import HeldRecord, ingest
from app.schemas.output import NormalizedDocument
from tests.fixtures import synthetic as f


def main() -> None:
    tracker, settings = VersionTracker(":memory:"), f.settings()
    uploads = [
        ("Handbook PDF", "handbook.pdf", f.handbook_pdf()),
        ("Contacts DOCX (made-up PII)", "contacts.docx", f.canary_docx()),
        ("PDF with JavaScript", "policy.pdf", f.pdf_with_javascript()),
        ("DOCX with a macro", "policy.docx", f.docx_with_macro()),
        ("Antivirus test marker", "notes.txt", f.ANTIVIRUS_TEST_MARKER),
        ("Page too big to render", "poster.pdf", f.oversized_page_pdf()),
        ("Text page + scanned page", "mixed.pdf", f.join_pdfs(f.text_pdf(["Paid leave is 20 days."]), f.image_only_pdf())),
    ]
    print(f"{'Upload':30} {'Goes to B?':11} {'Status':12} Detail")
    contacts = None
    for i, (label, filename, data) in enumerate(uploads):
        result = ingest(data, f.request(filename=filename, source_ref=f"demo://{i}"), settings, tracker)
        if isinstance(result, NormalizedDocument):
            detail = f"redaction {result.redaction_status} {result.redaction_summary or ''}".strip()
            print(f"{label:30} {'yes':11} {result.processing_status:12} {detail}")
            contacts = result if filename == "contacts.docx" else contacts
        elif isinstance(result, HeldRecord):
            print(f"{label:30} {'no, held':11} {result.processing_status:12} failed pages {result.failed_pages}")
        else:
            print(f"{label:30} {'no':11} {result.processing_status:12} {result.error_code.value}")

    print("\nWhat B receives for the contacts document (title, then every block):")
    print(f"  title: {contacts.title}")
    for block in (b for p in contacts.pages for b in p.blocks):
        print(f"  {block.block_id:6} {block.type:9} {block.text}")
    tracker.close()


if __name__ == "__main__":
    main()

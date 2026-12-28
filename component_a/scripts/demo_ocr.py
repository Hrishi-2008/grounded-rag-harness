"""Runs synthetic scanned and mixed PDFs through all eight stages and prints what OCR did on each page.

Run from the component_a folder:  python -m scripts.demo_ocr
Synthetic files only; nothing is written to disk.
"""
from app.ingestion.version_tracker import VersionTracker
from app.pipeline import HeldRecord, ingest
from app.schemas.output import NormalizedDocument
from tests.fixtures import synthetic as f


def main() -> None:
    tracker, settings = VersionTracker(":memory:"), f.settings()
    uploads = [
        ("Scanned page", f.scanned_pdf()),
        ("Scanned page with contact details", f.scanned_pdf(["Contact Rahul at rahul@example.com"])),
        ("Blank scan", f.image_only_pdf()),
        ("Damaged scan (ink, no words)", f.unreadable_scan_pdf()),
        ("Text page, damaged scan, text page", f.failed_page_pdf()),
        ("Text plus a sentence in an image", f.mixed_pdf()),
    ]
    print(f"{'Upload':36} {'Result':26} Pages (status / method)")
    for i, (label, data) in enumerate(uploads):
        result = ingest(data, f.request(filename=f"scan{i}.pdf", source_ref=f"demo://ocr/{i}"), settings, tracker)
        if isinstance(result, HeldRecord):
            record, _ = tracker.record(result.ingestion_id)
            outcome = "held (partial)"
        elif isinstance(result, NormalizedDocument):
            record, outcome = result, f"released ({result.processing_status})"
        else:
            stopped = f"{result.error_code.value} ({result.processing_status})"
            print(f"{label:36} {stopped:26} {'failed pages ' + str(result.failed_pages) if result.failed_pages else ''}")
            continue
        pages = ", ".join(f"{p.page_number}: {p.status} / {p.extraction_method}" for p in record.pages)
        print(f"{label:36} {outcome:26} {pages}")
        for problem in record.errors + record.warnings:
            print(f"{'':36} {'':26} page {problem.page_number}: {problem.code.value}")
        for page in record.pages:
            if page.extraction_method == "ocr":
                print(f"{'':36} {'':26} page {page.page_number} text: {page.text}")
    tracker.close()


if __name__ == "__main__":
    main()

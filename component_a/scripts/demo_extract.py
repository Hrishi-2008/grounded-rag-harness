"""Runs one synthetic file per format through stages 01 to 05 and prints what extraction found.

Run from the component_a folder:  python -m scripts.demo_extract
For each page or section: where it sits in the original, then each block with its type, location,
nearest heading and text. Synthetic files only; nothing is written to disk.
"""
from app.ingestion.version_tracker import VersionTracker
from app.pipeline import Job, ingest, stages_until
from tests.fixtures import synthetic as f


def where(location) -> str:
    if location is None:
        return ""
    if location.kind == "html_element":
        return f"{location.ref}"
    span = f"{location.start}" if location.start == location.end else f"{location.start}-{location.end}"
    return f"{location.kind} {span}"


def main() -> None:
    tracker, settings = VersionTracker(":memory:"), f.settings()
    files = [("handbook.pdf", f.handbook_pdf()), ("handbook.docx", f.handbook_docx()),
             ("pay.txt", f.UNICODE_TXT), ("leave.csv", f.QUOTED_CSV), ("handbook.html", f.HANDBOOK_HTML)]
    for filename, data in files:
        job = ingest(data, f.request(filename=filename, source_ref=f"demo://{filename}"), settings, tracker,
                     stages=stages_until("extract"))
        if not isinstance(job, Job):
            print(f"{filename}: stopped with {job.error_code.value}")
            continue
        parsed = job.parsed
        print(f"\n=== {filename}  ({job.validated.source_type}, title: {parsed.title!r}, "
              f"{len(parsed.pages)} entries, {len(parsed.tables)} tables)")
        for page in parsed.pages:
            label = f"page {page.page_number}" if page.page_number else where(page.location)
            print(f"  [{label}] {page.status}")
            for block in page.blocks:
                text = block.text.replace("\n", " / ")
                text = text if len(text) <= 60 else text[:57] + "..."
                section = block.heading_path[-1] if block.heading_path else "-"
                print(f"    {block.block_id:6} {block.type:9} {where(block.location):24} {section[:22]:22} {text}")
        for warning in parsed.warnings:
            print(f"  warning: {warning.code.value}")
    tracker.close()


if __name__ == "__main__":
    main()

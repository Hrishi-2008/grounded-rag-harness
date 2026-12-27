"""Runs synthetic files through the whole pipeline and saves the records B receives (contract v1.0).

Run from the component_a folder:  python -m scripts.export_pipeline_records
Writes contracts/pipeline/*.json: one released record per format, one with masked personal data, and
one from a scanned page read with OCR.
These are produced by the real pipeline (unlike contracts/samples/, which are written by hand), so B can
test against exactly what A sends. Synthetic files only; IDs and timestamps change on every run.
"""
from pathlib import Path

from app.ingestion.version_tracker import VersionTracker
from app.pipeline import ingest
from app.schemas.output import NormalizedDocument
from tests.fixtures import synthetic as f

OUT_DIR = Path(__file__).resolve().parents[1] / "contracts" / "pipeline"
FILES = [
    ("handbook_pdf", "handbook.pdf", f.handbook_pdf),
    ("handbook_docx", "handbook.docx", f.handbook_docx),
    ("pay_txt", "pay.txt", lambda: f.UNICODE_TXT),
    ("leave_csv", "leave.csv", lambda: f.QUOTED_CSV),
    ("handbook_html", "handbook.html", lambda: f.HANDBOOK_HTML),
    ("contacts_redacted_docx", "contacts.docx", f.canary_docx),
    ("scanned_pdf", "scan.pdf", f.scanned_pdf),
]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tracker, settings = VersionTracker(":memory:"), f.settings()
    for name, filename, build in FILES:
        record = ingest(build(), f.request(filename=filename, source_ref=f"hr-portal://documents/{name}"),
                        settings, tracker)
        if not isinstance(record, NormalizedDocument):
            raise SystemExit(f"{filename} was not released: {record}")
        (OUT_DIR / f"{name}.json").write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8")
        print(f"wrote contracts/pipeline/{name}.json  ({record.source_type}, {record.processing_status}, "
              f"redaction {record.redaction_status})")
    tracker.close()


if __name__ == "__main__":
    main()

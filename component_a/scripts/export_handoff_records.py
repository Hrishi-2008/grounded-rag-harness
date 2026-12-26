"""Runs synthetic files through ingest() and handoff() and saves both streams B receives.

Run from the component_a folder:  python -m scripts.export_handoff_records
Writes contracts/handoff/*.json:
  delivery_*.json  what B indexes: a NormalizedDocument bound to its representation descriptor
  notice_*.json    what B never indexes: held, duplicate, rejected, quarantined and failed jobs
  receipt_*.json   what B sends back for a delivery
Produced by the real pipeline, so B can test against exactly what A sends. Synthetic files only; IDs,
digests and timestamps change on every run.
"""
import json
from pathlib import Path

from app.handoff import handoff
from app.ingestion.version_tracker import VersionTracker
from app.pipeline import ingest
from app.schemas.companion import Delivery, IntakeNotice, Receipt
from tests.fixtures import synthetic as f

OUT_DIR = Path(__file__).resolve().parents[1] / "contracts" / "handoff"


def _write(name: str, record) -> None:
    (OUT_DIR / f"{name}.json").write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8")
    print(f"wrote contracts/handoff/{name}.json")


def _run(tracker, settings, data: bytes, filename: str, ref: str, **request):
    result = ingest(data, f.request(filename=filename, source_ref=f"hr-portal://documents/{ref}", **request),
                    settings, tracker)
    return handoff(result, tracker)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tracker, settings = VersionTracker(":memory:"), f.settings()
    narrower = {**f.ACCESS, "allowed_groups": ["hr"]}
    steps = [
        ("delivery_new", Delivery, f.handbook_pdf(), "handbook.pdf", "handbook", {}),
        ("notice_duplicate", IntakeNotice, f.handbook_pdf(), "handbook copy.pdf", "handbook", {}),
        ("delivery_access_changed", Delivery, f.handbook_pdf(), "handbook.pdf", "handbook",
         {"access_context": narrower}),
        ("delivery_csv", Delivery, f.QUOTED_CSV, "leave.csv", "leave", {}),
        ("notice_held", IntakeNotice, f.failed_page_pdf(), "report.pdf", "report", {}),
        ("notice_rejected", IntakeNotice, f.handbook_pdf(), "handbook.pdf", "unsigned", {"sign": False}),
        ("notice_quarantined", IntakeNotice, f.pdf_with_javascript(), "form.pdf", "form", {}),
        ("notice_failed", IntakeNotice, f.unreadable_scan_pdf(), "scan.pdf", "scan", {}),
    ]
    for name, kind, data, filename, ref, request in steps:
        record = _run(tracker, settings, data, filename, ref, **request)
        if not isinstance(record, kind):
            raise SystemExit(f"{name}: expected {kind.__name__}, got {type(record).__name__}")
        _write(name, record)
        if name == "delivery_access_changed":
            receipt = Receipt(representation_id=record.representation.representation_id,
                              tenant_id=record.representation.tenant_id, status="activated")
            _write("receipt_activated", receipt)
    tracker.close()


if __name__ == "__main__":
    main()

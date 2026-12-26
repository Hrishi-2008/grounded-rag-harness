"""Shows the handoff to B: which uploads B indexes and which it only hears about.

Run from the component_a folder:  python -m scripts.demo_handoff
Synthetic files only. Prints IDs, codes and digests, never document text.
"""
import logging

from app.handoff import acknowledge, handoff, redeliver
from app.ingestion.version_tracker import VersionTracker
from app.pipeline import ingest
from app.schemas.companion import Delivery
from tests.fixtures import synthetic as f


def show(step: str, item) -> None:
    if isinstance(item, Delivery):
        r = item.representation
        print(f"{step:<38} DELIVERY  {r.document_id} {r.document_version}  generation {r.generation} "
              f"({r.representation_action})  {r.representation_id}")
    else:
        extra = f"  points to {item.existing_representation_id}" if item.existing_representation_id else ""
        print(f"{step:<38} notice    {item.status}  {item.error_code.value if item.error_code else '-'}{extra}")


def main() -> None:
    logging.getLogger("component_a").setLevel(logging.WARNING)      # keep the output to the summary
    tracker, settings = VersionTracker(":memory:"), f.settings()
    handbook = f.handbook_pdf()
    narrower = {**f.ACCESS, "allowed_groups": ["hr"]}
    steps = [
        ("1 handbook uploaded", handbook, "handbook.pdf", {}, settings),
        ("2 same file, new name", handbook, "copy.pdf", {}, settings),
        ("3 same file, only HR may see it", handbook, "handbook.pdf", {"access_context": narrower}, settings),
        ("4 same file, new redaction policy", handbook, "handbook.pdf", {"access_context": narrower},
         f.settings(redaction_policy_version="redact-v3")),
        ("5 unsigned upload", handbook, "handbook.pdf", {"sign": False, "source_ref": "x://other"}, settings),
        ("6 PDF with a hidden script", f.pdf_with_javascript(), "form.pdf", {"source_ref": "x://form"}, settings),
        ("7 one page unreadable", f.failed_page_pdf(), "report.pdf", {"source_ref": "x://report"}, settings),
    ]
    latest = None
    for step, data, name, request, step_settings in steps:
        item = handoff(ingest(data, f.request(filename=name, **request), step_settings, tracker), tracker)
        show(step, item)
        if isinstance(item, Delivery):
            latest = item

    rep_id = latest.representation.representation_id
    print(f"\nWaiting for B's receipt: {tracker.awaiting_receipt()}")
    same = redeliver(rep_id, tracker).model_dump_json() == latest.model_dump_json()
    print(f"B timed out; sent again without ingesting: identical = {same}, attempts = {len(tracker.attempts())}")
    acknowledge({"representation_id": rep_id, "tenant_id": "TENANT_ACME", "status": "activated"}, tracker)
    print(f"After B's 'activated' receipt, waiting: {tracker.awaiting_receipt()}")
    tracker.close()


if __name__ == "__main__":
    main()

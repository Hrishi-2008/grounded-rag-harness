"""Runs synthetic uploads through the pipeline and prints what intake (stages 01 and 02) decided for each.

Run from the component_a folder:  python -m scripts.demo_intake
Uses an in-memory tracker, so nothing is written to disk. Synthetic files only.
"""
from app.pipeline import HeldRecord, ingest
from app.schemas.output import NormalizedDocument
from app.ingestion.version_tracker import VersionTracker
from tests.fixtures import synthetic as f


def main() -> None:
    tracker = VersionTracker(":memory:")
    settings = f.settings()
    handbook_v1 = f.text_pdf(["Paid leave is 15 days per year."])
    handbook_v2 = f.text_pdf(["Paid leave is 20 days per year."])

    uploads = [
        ("Valid PDF, first upload", handbook_v1, f.request()),
        ("Same PDF again", handbook_v1, f.request()),
        ("Changed PDF, same source", handbook_v2, f.request()),
        ("Same PDF, other tenant", handbook_v2, f.request(tenant_id="TENANT_GLOBEX")),
        ("Empty file", b"", f.request()),
        ("Damaged PDF", f.corrupt_pdf(), f.request()),
        ("Password-protected PDF", f.encrypted_pdf(), f.request()),
        ("PNG renamed to .pdf", f.png_bytes(), f.request(filename="scan.pdf")),
        ("Group added by uploader", handbook_v1,
         f.request().model_copy(update={"access_context": dict(f.ACCESS, allowed_groups=["executives"])})),
        ("No signature", handbook_v1, f.request(sign=False)),
    ]

    print(f"{'Upload':28} {'Result':12} {'Code or action':26} {'Document':9} Version")
    for label, data, request in uploads:
        result = ingest(data, request, settings, tracker)
        if isinstance(result, (NormalizedDocument, HeldRecord)):
            action = getattr(result, "version_action", "held")
            print(f"{label:28} {'released':12} {action:26} {result.document_id:9} {result.document_version}")
        else:
            print(f"{label:28} {result.processing_status:12} {result.error_code.value:26} "
                  f"{result.document_id or '-':9} {result.document_version or '-'}")
    print(f"\n{len(tracker.attempts())} attempts recorded")
    tracker.close()


if __name__ == "__main__":
    main()

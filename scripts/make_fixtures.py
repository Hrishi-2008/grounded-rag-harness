"""Build tests/component_b/fixtures/component_a/: copies of A's records,
a manifest for each, and the test-only records A does not provide (handbook_pdf_v2, table_25_rows).

Usage: python scripts/make_fixtures.py
Re-run it when A's contracts/ files change (a test fails if the copies drift from A's).
"""

import hashlib
import json
import shutil
import sys
from pathlib import Path

from component_b.a_schema import Block, Location, NormalizedDocument, Page, Table

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # for scripts.* and tests.*

A_ROOT = ROOT / "component_a"  # read for its sample records only, never imported
OUT = ROOT / "tests" / "component_b" / "fixtures" / "component_a"
SOURCES = [A_ROOT / "contracts" / "pipeline", A_ROOT / "contracts" / "samples"]


def dump(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def manifest(**fields) -> dict:
    base = {"trust_level": "approved", "owner_department": "HR", "effective_date": "2026-01-01"}
    return base | fields


MANIFESTS = {
    # doc_type left out on purpose: the folder rule /hr/policies/* gives "policy".
    "handbook_pdf": manifest(
        document_id="DOC001", tenant_id="TENANT_ACME", source_path="/hr/policies/handbook.pdf"
    ),
    "handbook_pdf_v2": manifest(
        document_id="DOC001",
        source_path="/hr/policies/handbook.pdf",
        effective_date="2026-06-01",
        supersedes="v1",
    ),
    "handbook_docx": manifest(doc_type="handbook", source_path="/hr/handbook.docx"),
    "handbook_html": manifest(doc_type="handbook", source_path="/hr/handbook.html"),
    "pay_txt": manifest(effective_date=None, owner_department=None, source_path="/misc/pay.txt"),
    "leave_csv": manifest(doc_type="reference", source_path="/hr/leave.csv"),
    "scanned_pdf": manifest(doc_type="policy", source_path="/hr/scans/leave.pdf"),
    "contacts_redacted_docx": manifest(
        doc_type="directory", trust_level="draft", access_control=["group:all-employees"]
    ),
    "completed": manifest(doc_type="calendar", source_path="/hr/calendar.txt"),
    "redacted": manifest(doc_type="policy", source_path="/hr/policies/redacted.pdf"),
    "partial": manifest(doc_type="policy", source_path="/finance/policies/travel.pdf"),
    "failed": manifest(),
    "table_25_rows": manifest(doc_type="directory", source_path="/hr/directory/employees.pdf"),
}


def v2_of_handbook(v1: dict) -> dict:
    """Same record, version v2, with "20 days" changed to "24 days" everywhere. Lengths are equal,
    so A's rule page.text == "\\n\\n".join(block.text) still holds."""
    text = json.dumps(v1, ensure_ascii=False).replace("20 days", "24 days")
    d = json.loads(text)
    d.update(
        document_version="v2",
        version_action="revision",
        previous_version="v1",
        ingestion_id=v1["ingestion_id"] + "-v2",
        trace_id=v1["trace_id"] + "-v2",
        content_hash="sha256:" + hashlib.sha256(b"handbook_pdf test-only v2").hexdigest(),
    )
    return d


def table_25_rows() -> dict:
    headers = ["Employee ID", "Name", "Department", "Location"]
    rows = [
        [f"E{i:03d}", f"Employee {i}", ["HR", "Finance", "Engineering"][i % 3], "Bengaluru"]
        for i in range(1, 26)
    ]
    path = ["Employee Directory"]
    table_text = "\n".join(
        " | ".join(f"{h}: {v}" for h, v in zip(headers, r, strict=True)) for r in rows
    )
    blocks = [
        Block(
            block_id="p1-b1", type="heading", text="Employee Directory", heading_path=path, level=1
        ),
        Block(
            block_id="p1-b2",
            type="paragraph",
            text="The table below lists every employee with their department and office location.",
            heading_path=path,
        ),
        Block(block_id="p1-b3", type="table", text=table_text, heading_path=path, table_id="t1"),
    ]
    loc = Location(kind="page", start=1, end=1)
    doc = json.loads((OUT / "handbook_pdf.json").read_text(encoding="utf-8"))
    page = Page(
        page_number=1,
        page_label="1",
        location=loc,
        status="ok",
        extraction_method="native",
        text="\n\n".join(b.text for b in blocks),
        blocks=blocks,
    )
    table = Table(
        table_id="t1",
        page_number=1,
        location=loc,
        heading_path=path,
        caption="Table 1: Employees by department",  # A leaves captions null; B must handle both
        headers=headers,
        rows=rows,
    )
    doc.update(
        document_id="DOC002",
        title="Employee Directory",
        page_count=1,
        ingestion_id="ING-TEST-table25",
        trace_id="TRACE-TEST-table25",
        content_hash="sha256:" + hashlib.sha256(b"table_25_rows test-only").hexdigest(),
        pages=[page.model_dump(mode="json")],
        tables=[table.model_dump(mode="json")],
    )
    NormalizedDocument.model_validate(doc)  # prove it satisfies A's contract
    return doc


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for src_dir in SOURCES:
        for src in sorted(src_dir.glob("*.json")):
            shutil.copyfile(src, OUT / src.name)
    dump(
        OUT / "handbook_pdf_v2.json",
        v2_of_handbook(json.loads((OUT / "handbook_pdf.json").read_text(encoding="utf-8"))),
    )
    dump(OUT / "table_25_rows.json", table_25_rows())
    for name, m in MANIFESTS.items():
        dump(OUT / f"{name}.manifest.json", {k: v for k, v in m.items() if v is not None})
    from scripts.edge_fixtures import build as build_edge
    from scripts.eval_corpus import build as build_eval

    for name, (record, man) in {**build_edge(), **build_eval()}.items():
        NormalizedDocument.model_validate(record)  # prove it satisfies A's contract
        dump(OUT / f"{name}.json", record)
        dump(OUT / f"{name}.manifest.json", man)
    # The v2 record again, but dated BEFORE v1 (edge case: older effective_date).
    dump(
        OUT / "handbook_pdf_v2_older.manifest.json",
        manifest(
            effective_date="2025-06-01",
            document_id="DOC001",
            source_path="/hr/policies/handbook.pdf",
            supersedes="v1",
        ),
    )
    # Empty access_control: A allows a group, but the manifest narrows it to nobody.
    dump(OUT / "handbook_pdf.empty_acl.manifest.json", manifest(access_control=[]))
    print(f"wrote {len(list(OUT.glob('*.json')))} files to {OUT}")


if __name__ == "__main__":
    main()

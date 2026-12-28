"""A's side of the joint check with B and D: where one passage came from.

Run from the component_a folder:
    python -m scripts.trace_passage
    python -m scripts.trace_passage "Paid leave is 20 days per year." contracts/pipeline/handbook_pdf.json

It reads a record B already has (contracts/pipeline/), so the IDs match what B indexed. B finds the chunk
built from the block printed here; D's citation for that chunk should show the same page or location,
block ID and heading path.
"""
import json
import sys
from pathlib import Path

from app.schemas.output import NormalizedDocument

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SENTENCE = "Paid leave is 20 days per year."
DEFAULT_RECORD = "contracts/pipeline/handbook_pdf.json"


def main() -> int:
    sentence = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SENTENCE
    path = ROOT / (sys.argv[2] if len(sys.argv) > 2 else DEFAULT_RECORD)
    record = NormalizedDocument.model_validate(json.loads(path.read_text(encoding="utf-8")))
    hits = [(page, block) for page in record.pages for block in page.blocks if sentence in block.text]
    if not hits:
        print(f"Not found in {path.relative_to(ROOT)}")
        return 1
    for page, block in hits:
        where = block.location or page.location
        position = f"page {page.page_number}" if page.page_number else \
            f"{where.kind} {where.ref or f'{where.start}-{where.end}'}"
        print(f"Passage:        {sentence}")
        print(f"Record file:    {path.relative_to(ROOT)}")
        print(f"Document:       {record.document_id} {record.document_version} ({record.source_type}, "
              f"tenant {record.tenant_id})")
        print(f"Source:         {record.provenance.source_ref}")
        print(f"Found at:       {position}, block {block.block_id} ({block.type}, {page.extraction_method} text)")
        print(f"Heading path:   {' > '.join(block.heading_path) or '(none)'}")
        print(f"Content hash:   {record.content_hash}")
        print()
    print("B: the chunk built from this block should carry the same document, version and block ID.")
    print("D: the citation for that chunk should show the same position and heading path.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

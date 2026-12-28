"""Write the ChunkOrigin contract fixtures to contracts/fixtures/b_origin/v1/.

Usage: python scripts/make_origin_fixtures.py   (from the repository root)

Each positive fixture holds a chunk's exact text, its ChunkOrigin and the parts of A's record the
segments point into, so a consumer can check them without B. `ambiguous.json` is an A record B
refuses.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from component_b.a_schema import NormalizedDocument  # noqa: E402
from component_b.chunker import chunk_with_origins  # noqa: E402
from component_b.errors import BException  # noqa: E402
from component_b.metadata import enrich  # noqa: E402
from tests.component_b.helpers import load_fixture  # noqa: E402

OUT_DIR = ROOT / "contracts" / "fixtures" / "b_origin" / "v1"


def _positive(description: str, name: str, pick) -> dict:
    record, manifest = load_fixture(name)
    _, children, origins = chunk_with_origins(enrich(record, manifest))
    chunk, origin = next((c, o) for c, o in zip(children, origins, strict=True) if pick(c, o))
    pages = sorted({s.page_index for s in origin.segments if s.kind != "rendered"})
    tables = {s.table_id for s in origin.segments if s.kind == "cell"}
    return {
        "description": description,
        "a_fixture": name,
        "chunk_text": chunk.text,
        "origin": origin.model_dump(mode="json"),
        "source": {
            "pages": [
                {
                    "page_index": i,
                    "page_number": record.pages[i].page_number,
                    "text": record.pages[i].text,
                }
                for i in pages
            ],
            "tables": [t.model_dump(mode="json") for t in record.tables if t.table_id in tables],
        },
    }


def ambiguous_record() -> tuple[NormalizedDocument, object]:
    """A valid A record that contradicts itself: the table says page 1, its block is on page 2."""
    record, manifest = load_fixture("handbook_pdf")
    data = record.model_dump(mode="json")
    data["tables"][0]["page_number"] = 1
    data["tables"][0]["location"] = {"kind": "page", "start": 1, "end": 1, "ref": None}
    return NormalizedDocument.model_validate(data), manifest


def _cells(o) -> list:
    return [s for s in o.segments if s.kind == "cell"]


def build() -> dict[str, dict]:
    out = {
        "text_chunk": _positive(
            "A text chunk over several blocks: text segments joined by rendered separators.",
            "handbook_docx",
            lambda c, o: c.chunk_type == "text" and len(o.source_block_ids) > 1,
        ),
        "table_chunk": _positive(
            "A table chunk: rendered header and separators, one cell segment per value.",
            "handbook_pdf",
            lambda c, o: c.chunk_type == "table",
        ),
        "continued_table_chunk": _positive(
            "Rows of a table that continues on the next page: every cell points to A's "
            "original table and page.",
            "edge_table_two_pages",
            lambda c, o: len({s.table_id for s in _cells(o)}) > 1,
        ),
        "rendered_header": _positive(
            "A later row group: its header line is repeated by B and marked 'rendered'.",
            "table_25_rows",
            lambda c, o: c.chunk_type == "table" and _cells(o)[0].row_index > 0,
        ),
    }
    record, manifest = ambiguous_record()
    try:
        chunk_with_origins(enrich(record, manifest))
    except BException as exc:
        error = exc.error.model_dump(mode="json")
    else:
        raise AssertionError("the ambiguous record was not refused")
    out["ambiguous"] = {
        "description": "Refused: table t1 claims page 1 but its table block is on page 2.",
        "record": record.model_dump(mode="json"),
        "manifest": manifest.model_dump(mode="json"),
        "expected_error": error,
    }
    return out


def render(fixture: dict) -> str:
    return json.dumps(fixture, indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, fixture in build().items():
        (OUT_DIR / f"{name}.json").write_text(render(fixture), encoding="utf-8", newline="\n")
        print(f"wrote {name}.json")


if __name__ == "__main__":
    main()

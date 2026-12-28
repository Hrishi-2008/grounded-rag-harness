"""Fixtures for the edge-case table in docs/component_b.md section 14.

Each one is a valid A NormalizedDocument (checked against A's own model) plus a manifest.
`scripts/make_fixtures.py` calls `build()`; the records are built with
tests.component_b.helpers.a_record.
"""

import hashlib

from tests.component_b.helpers import TBL, H, P, a_record, paragraph, sentence  # noqa: I001

MANIFEST = {"trust_level": "approved", "owner_department": "HR", "effective_date": "2026-01-01"}


def _rec(name: str, doc_id: str, pages, **kw) -> dict:
    record = a_record(
        pages,
        document_id=doc_id,
        ingestion_id=f"ING-EDGE-{name}",
        trace_id=f"TRACE-EDGE-{name}",
        content_hash="sha256:" + hashlib.sha256(f"edge {name}".encode()).hexdigest(),
        title=kw.pop("title", name.replace("_", " ").title()),
        **kw,
    )
    return record.model_dump(mode="json")


def build() -> dict[str, tuple[dict, dict]]:
    """name -> (A record as JSON, manifest as JSON)."""
    out: dict[str, tuple[dict, dict]] = {}
    m = dict(MANIFEST)

    # No headings at all: one synthetic parent per page, children by paragraph.
    out["edge_no_headings"] = (
        _rec(
            "no_headings",
            "EDGE01",
            [
                [P(paragraph(100, 3)), P(paragraph(110, 3))],
                [P(paragraph(120, 3)), P(paragraph(130, 3))],
            ],
        ),
        m,
    )

    # One sentence far longer than the maximum chunk size (no full stop inside it).
    long = " ".join(sentence(i, 14).rstrip(".") + "," for i in range(60)).rstrip(",") + "."
    out["edge_long_sentence"] = (
        _rec("long_sentence", "EDGE02", [[H(1, "Long clause"), P(long)]]),
        m,
    )

    # Sections shorter than ~40 tokens next to a normal one.
    out["edge_tiny_sections"] = (
        _rec(
            "tiny_sections",
            "EDGE03",
            [
                [
                    H(1, "Office rules"),
                    H(2, "Badges"),
                    P("Wear your badge at all times."),
                    H(2, "Visitors"),
                    P("Visitors sign in at the front desk."),
                    H(2, "Parking"),
                    P(paragraph(200, 5)),
                ]
            ],
        ),
        m,
    )

    # A table that carries on at the top of the next page (A reports it once per page).
    hdr = ["Ticket", "Owner", "Status"]
    rows = [[f"T{i:03d}", f"owner{i % 4}", ["open", "done"][i % 2]] for i in range(1, 26)]
    out["edge_table_two_pages"] = (
        _rec(
            "table_two_pages",
            "EDGE04",
            [
                [H(1, "Open tickets"), P("All tickets of the quarter."), TBL("t1", hdr, rows[:12])],
                [TBL("t2", hdr, rows[12:])],
            ],
        ),
        m,
    )

    # A section whose text runs over a page break.
    out["edge_page_break"] = (
        _rec(
            "page_break",
            "EDGE05",
            [
                [H(1, "Travel policy"), P(paragraph(300, 6)), P(paragraph(310, 6))],
                [P(paragraph(320, 6)), P(paragraph(330, 6))],
            ],
        ),
        m,
    )

    # The same disclaimer in two sections, and twice inside one of them.
    disc = "This document is confidential and may not be shared outside the company."
    out["edge_repeated_disclaimer"] = (
        _rec(
            "repeated_disclaimer",
            "EDGE06",
            [
                [
                    H(1, "Handbook"),
                    H(2, "Leave"),
                    P(paragraph(400, 3)),
                    P(disc),
                    P(disc),
                    H(2, "Expenses"),
                    P(paragraph(410, 3)),
                    P(disc),
                ],
                [P(disc)],  # a footer page: only the disclaimer ...
                [P(disc)],  # ... and again: an identical chunk in the same section
            ],
        ),
        m,
    )

    # An ACL naming a group nobody has defined yet.
    out["edge_unknown_group"] = (
        _rec(
            "unknown_group",
            "EDGE07",
            [[H(1, "Secret project"), P(paragraph(500, 3))]],
            access_context={"allowed_groups": ["all-employees", "project-phoenix"]},
        ),
        m,
    )
    return out

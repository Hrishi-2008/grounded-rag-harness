"""Shared test helpers: A's fixtures, and a builder for synthetic A records."""

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from component_b.a_schema import (
    Block,
    Location,
    NormalizedDocument,
    Page,
    Provenance,
    Table,
)
from component_b.contracts import EnrichedDocument, IngestionManifest
from component_b.embedder import DIMENSION
from component_b.metadata import enrich

FIXTURES = Path(__file__).parent / "fixtures" / "component_a"

VOCAB = (
    "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november "
    "oscar papa quebec romeo sierra tango uniform victor whiskey xray yankee zulu leave policy "
    "employee manager request approval"
).split()

# Every A record that can reach B, and the ones that must be refused.
ACCEPTED = [
    "handbook_pdf",
    "handbook_pdf_v2",
    "handbook_docx",
    "handbook_html",
    "pay_txt",
    "leave_csv",
    "scanned_pdf",
    "contacts_redacted_docx",
    "completed",
    "redacted",
    "table_25_rows",
]
NON_PDF = [
    "handbook_docx",
    "handbook_html",
    "pay_txt",
    "leave_csv",
    "contacts_redacted_docx",
    "completed",
]


def load_raw(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def load_a(name: str) -> NormalizedDocument:
    return NormalizedDocument.model_validate(load_raw(name))


def load_manifest(name: str) -> IngestionManifest:
    return IngestionManifest.model_validate_json(
        (FIXTURES / f"{name}.manifest.json").read_text(encoding="utf-8")
    )


def load_fixture(name: str) -> tuple[NormalizedDocument, IngestionManifest]:
    return load_a(name), load_manifest(name)


def enriched_fixture(name: str) -> EnrichedDocument:
    return enrich(*load_fixture(name))


# --- synthetic A records ------------------------------------------------------------------


def H(level: int, title: str):  # noqa: N802
    return ("heading", level, title)


def P(text: str):  # noqa: N802
    return ("paragraph", text)


def L(text: str):  # noqa: N802
    return ("list", text)


def TBL(table_id: str, headers: list[str], rows: list[list[str]], caption: str | None = None):  # noqa: N802
    return ("table", table_id, headers, rows, caption)


def a_record(
    pages: list[list[tuple]],
    source_type: str = "pdf",
    title: str | None = "Test Doc",
    **overrides,
) -> NormalizedDocument:
    """Build a valid A NormalizedDocument from a list of pages of block tuples (H, P, L, TBL)."""
    pdf = source_type == "pdf"
    stack: list[tuple[int, str]] = []
    out_pages: list[Page] = []
    tables: list[Table] = []
    counter = 0
    for n, page_blocks in enumerate(pages, start=1):
        blocks: list[Block] = []
        for j, spec in enumerate(page_blocks, start=1):
            counter += 1
            kind = spec[0]
            location = None if pdf else Location(kind="paragraphs", start=counter, end=counter)
            common = {"block_id": f"p{n}-b{j}", "location": location}
            if kind == "heading":
                _, level, text = spec
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, text))
                blocks.append(
                    Block(
                        type="heading",
                        text=text,
                        heading_path=[t for _, t in stack],
                        level=level,
                        **common,
                    )
                )
            elif kind == "table":
                _, table_id, headers, rows, caption = spec
                path = [t for _, t in stack]
                text = "\n".join(
                    " | ".join(f"{h}: {v}" for h, v in zip(headers, r, strict=True)) for r in rows
                ) or " | ".join(headers)
                blocks.append(
                    Block(type="table", text=text, heading_path=path, table_id=table_id, **common)
                )
                tables.append(
                    Table(
                        table_id=table_id,
                        page_number=n if pdf else None,
                        location=Location(kind="page", start=n, end=n)
                        if pdf
                        else Location(kind="paragraphs", start=counter, end=counter),
                        heading_path=path,
                        caption=caption,
                        headers=headers,
                        rows=rows,
                    )
                )
            else:
                blocks.append(
                    Block(type=kind, text=spec[1], heading_path=[t for _, t in stack], **common)
                )
        page_loc = (
            Location(kind="page", start=n, end=n)
            if pdf
            else Location(kind="paragraphs", start=n, end=n)
        )
        out_pages.append(
            Page(
                page_number=n if pdf else None,
                page_label=str(n) if pdf else None,
                location=page_loc,
                status="ok" if blocks else "blank",
                extraction_method="native" if blocks else "none",
                text="\n\n".join(b.text for b in blocks),
                blocks=blocks,
            )
        )
    fields = {
        "ingestion_id": "ING-TEST",
        "trace_id": "TRACE-TEST",
        "document_id": "D1",
        "document_version": "v1",
        "version_action": "new",
        "content_hash": "sha256:" + "0" * 64,
        "tenant_id": "acme",
        "source_type": source_type,
        "mime_type": "application/octet-stream",
        "title": title,
        "page_count": len(out_pages),
        "provenance": Provenance(
            source_id="test",
            source_ref="test://doc",
            ingested_at=datetime(2026, 1, 1, tzinfo=UTC),
            pipeline_version="test",
            extractors={},
            security_policy_version="s",
            redaction_policy_version="r",
        ),
        "access_context": {"allowed_groups": ["all-employees"]},
        "pages": out_pages,
        "tables": tables,
        "processing_status": "completed",
        "security_status": "passed",
        "redaction_status": "not_required",
    }
    return NormalizedDocument(**(fields | overrides))


def default_manifest(**overrides) -> IngestionManifest:
    fields = {
        "trust_level": "approved",
        "doc_type": "policy",
        "owner_department": "HR",
        "effective_date": date(2026, 1, 1),
    }
    return IngestionManifest(**(fields | overrides))


def build_doc(pages, source_type: str = "pdf", title: str | None = "Test Doc") -> EnrichedDocument:
    """Synthetic A record -> adapter -> M1."""
    return enrich(a_record(pages, source_type=source_type, title=title), default_manifest())


def sentence(i: int, words: int = 12) -> str:
    """A deterministic sentence of `words` words that differs for each i."""
    ws = [VOCAB[(i * 7 + k * 3) % len(VOCAB)] for k in range(words)]
    return f"{ws[0].capitalize()} {' '.join(ws[1:])} item{i}."


def paragraph(start: int, n_sentences: int, words: int = 12) -> str:
    return " ".join(sentence(start + k, words) for k in range(n_sentences))


class FakeModel:
    """Deterministic vectors from a text hash; counts and records every call."""

    def __init__(self, fail_times: int = 0, dim: int = DIMENSION, scale: float = 5.0):
        self.calls: list[list[str]] = []
        self.fail_times, self.dim, self.scale = fail_times, dim, scale

    def encode(self, texts):
        self.calls.append(list(texts))
        if len(self.calls) <= self.fail_times:
            raise RuntimeError("boom")
        rows = []
        for t in texts:
            seed = int.from_bytes(hashlib.sha256(t.encode()).digest()[:8], "big")
            rows.append(np.random.default_rng(seed).normal(size=self.dim) * self.scale)
        return np.array(rows, dtype=np.float32)

    @property
    def texts(self) -> list[str]:
        return [t for call in self.calls for t in call]

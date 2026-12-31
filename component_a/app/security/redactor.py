"""Stage 06 Protect: normalize, mask personal data and secrets everywhere, then re-scan.

Everything B could read is covered: block text, heading paths, table headers and cells, and the title.
Table headers are column labels: they are checked for emails, phones, IDs and secrets, and for names
only when the finding is a full name of two or more capitalised words ("Priya Raman"), because the
name model mistakes single labels such as "Token" for a person. In a column whose header says it
holds names ("Name", "Employee name", "Approved by" ...), every non-empty cell is masked as [PERSON],
so a name the model misses there is still hidden.
Text is normalized first, so the detector sees clean text. Table cells are masked in the context of
their row ("Name: Priya Raman | Leave: 20 days"), and table blocks are rebuilt from the masked cells,
so tables[] and the table blocks always agree. Heading paths reuse the masked heading text, so they
match the heading blocks exactly. Block IDs, types and locations never change.

After masking, a re-scan looks for anything left (every category except PERSON, plus secrets). If
anything is found, the job stops with REDACTION_FAILED and nothing is delivered.
"""
import re
from collections import Counter
from dataclasses import dataclass, field

from app.config import Settings
from app.parsers.base import ParseResult
from app.processing.normalizer import normalize
from app.processing.tables import row_text
from app.schemas.errors import ErrorCode, IngestionError
from app.schemas.output import Block, Page, Table
from app.security.pii_detector import entities_for, load_analyzer, pii_spans
from app.security.secret_scanner import secret_spans

Span = tuple[int, int, str]


@dataclass
class Protected:
    pages: list[Page]
    tables: list[Table]
    title: str | None
    summary: dict[str, int] = field(default_factory=dict)

    @property
    def redaction_status(self) -> str:
        return "applied" if self.summary else "not_required"


# When findings overlap, the most specific label names the merged span: a secret first, then values
# found by exact patterns, then names found by the language model.
LABEL_PRIORITY = {"SECRET": 3, "GOV_ID": 2, "EMAIL": 2, "PHONE": 2, "PERSON": 1}

FULL_NAME = re.compile(r"^[A-Z][\w'’.-]*(?:\s+[A-Z][\w'’.-]*)+$")   # two or more capitalised words
NAME_HEADERS = {
    "name", "full name", "employee name", "person", "person name", "contact name", "contact person",
    "manager name", "reporting manager", "staff name", "candidate name", "approved by", "requested by",
    "submitted by",
}

LABELLED_NAME = re.compile(
    r"\b(?i:approver|approved by|reviewed by|manager|employee name)[ \t]*:[ \t]*"
    r"(?P<name>[A-Z][a-z]+(?:[ \t]+[A-Z][a-z]*\.?)+)")
PLACEHOLDER = re.compile(r"^(?:\[[A-Z_]+\]\s*)+$")


def holds_names(label: str) -> bool:
    return " ".join(normalize(label).lower().strip(" :").split()) in NAME_HEADERS


def merge(spans: list[Span]) -> list[Span]:
    """Overlapping findings become one span, labelled by LABEL_PRIORITY."""
    merged: list[list] = []
    for start, end, label in sorted(spans, key=lambda s: (s[0], -(s[1] - s[0]))):
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
            if LABEL_PRIORITY.get(label, 0) > LABEL_PRIORITY.get(merged[-1][2], 0):
                merged[-1][2] = label
        else:
            merged.append([start, end, label])
    return [tuple(s) for s in merged]


def apply(text: str, spans: list[Span]) -> str:
    for start, end, label in sorted(spans, reverse=True):
        text = text[:start] + f"[{label}]" + text[end:]
    return text


class Masker:
    def __init__(self, settings: Settings):
        self.analyzer = load_analyzer(settings.spacy_model)
        self.entities = entities_for(settings.pii_categories)
        self.rescan_entities = entities_for([c for c in settings.pii_categories if c != "PERSON"])
        self.person_entities = entities_for(["PERSON"]) if "PERSON" in settings.pii_categories else []
        self.min_score = settings.pii_min_score
        self.counts: Counter = Counter()
        self.memo: dict[str, tuple[str, list[str]]] = {}      # clean text -> (masked text, labels found)

    def find(self, text: str, names: bool = True) -> list[Span]:
        entities = self.entities if names else self.rescan_entities
        labelled = [(*m.span("name"), "PERSON") for m in LABELLED_NAME.finditer(text)] \
            if names and self.person_entities else []
        return merge(pii_spans(self.analyzer, text, entities, self.min_score) + secret_spans(text) + labelled)
   
    def text(self, raw: str, count: bool = True) -> str:
        """Normalized and masked; identical text always gives identical output."""
        clean = normalize(raw)
        if clean not in self.memo:
            spans = self.find(clean)
            self.memo[clean] = (apply(clean, spans), [label for _, _, label in spans])
        masked, labels = self.memo[clean]
        if count:
            self.counts.update(labels)
        return masked

    def path(self, heading_path: list[str]) -> list[str]:
        return [self.text(h, count=False) for h in heading_path]

    def cells(self, values: list[str], labels: list[str] | None, names: bool = True) -> list[str]:
        """Masks a row's cells using the whole row as context, then splits the result back per cell.

        Only findings inside a cell value count; a finding on a header label in the context is ignored.
        """
        values = [normalize(v) for v in values]
        parts, bounds, position = [], [], 0
        for i, value in enumerate(values):
            prefix = f"{labels[i]}: " if labels else ""
            start = position + len(prefix)
            parts.append(prefix + value)
            bounds.append((start, start + len(value)))
            position = start + len(value) + 3                   # " | "
        spans = [sp for sp in self.find(" | ".join(parts), names)
                 if any(sp[0] < hi and sp[1] > lo for lo, hi in bounds)]
        self.counts.update(label for _, _, label in spans)
        masked = []
        for i, (value, (lo, hi)) in enumerate(zip(values, bounds)):
            local = [(max(s, lo) - lo, min(e, hi) - lo, label) for s, e, label in spans if s < hi and e > lo]
            cell = apply(value, merge(local))
            if (self.person_entities and names and labels and holds_names(labels[i])
                    and cell.strip() and not PLACEHOLDER.match(cell)):
                cell = "[PERSON]"                               # a names column: hide the whole cell
                if not local:                                   # findings in it were counted already
                    self.counts.update(["PERSON"])
            masked.append(cell)
        return masked

    def header_cells(self, values: list[str]) -> list[str]:
        """Column labels: the usual checks, plus names only when they are a full name."""
        out = []
        for value in values:
            clean = normalize(value)
            spans = self.find(clean, names=False)
            if self.person_entities:
                spans += [sp for sp in pii_spans(self.analyzer, clean, self.person_entities, self.min_score)
                          if FULL_NAME.match(clean[sp[0]:sp[1]])]
            spans = merge(spans)
            self.counts.update(label for _, _, label in spans)
            out.append(apply(clean, spans))
        return out

    def leftovers(self, text: str) -> bool:
        return bool(pii_spans(self.analyzer, text, self.rescan_entities, self.min_score) or secret_spans(text))


def _table_texts(table: Table, rows_per_block: int) -> list[str]:
    if not table.rows:
        return [" | ".join(table.headers)]
    chunks = [table.rows[i:i + rows_per_block] for i in range(0, len(table.rows), rows_per_block)]
    return ["\n".join(t for t in (row_text(table.headers, r) for r in chunk) if t) for chunk in chunks]


def protect(parsed: ParseResult, title: str | None, settings: Settings) -> Protected:
    masker = Masker(settings)

    tables, table_texts = [], {}
    for table in parsed.tables:
        headers = masker.header_cells(table.headers)                # labels; full names only: see notes
        rows = [masker.cells(row, table.headers) for row in table.rows]
        safe = Table.model_validate({**table.model_dump(), "headers": headers, "rows": rows,
                                     "heading_path": masker.path(table.heading_path),
                                     "caption": masker.text(table.caption) if table.caption else None})
        tables.append(safe)
        table_texts[safe.table_id] = [t for t in _table_texts(safe, settings.table_rows_per_block) if t]

    pages = []
    for page in parsed.pages:
        blocks = []
        for block in page.blocks:
            if block.type == "table":
                text = table_texts[block.table_id].pop(0)
            else:
                text = masker.text(block.text)
            if text:
                blocks.append(Block.model_validate({**block.model_dump(), "text": text,
                                                    "heading_path": masker.path(block.heading_path)}))
        status = page.status if page.status == "failed" else ("ok" if blocks else "blank")
        pages.append(Page.model_validate({**page.model_dump(), "status": status, "blocks": blocks,
                                          "extraction_method": page.extraction_method if blocks else "none",
                                          "text": "\n\n".join(b.text for b in blocks)}))

    safe_title = masker.text(title) if title else None

    everything = [b.text for p in pages for b in p.blocks] + [h for p in pages for b in p.blocks for h in b.heading_path]
    everything += [c for t in tables for c in t.headers + [v for row in t.rows for v in row]]
    everything += [safe_title] if safe_title else []
    if any(masker.leftovers(text) for text in set(everything)):
        raise IngestionError(ErrorCode.REDACTION_FAILED)
    return Protected(pages=pages, tables=tables, title=safe_title or None, summary=dict(masker.counts))

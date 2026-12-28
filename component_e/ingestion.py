"""Adapter for a trusted, schema-validated A v1 record and a current registry grant."""

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Literal

from .contracts import HarnessError
from .sources import Anchor, Source


@dataclass(frozen=True)
class Grant:
    subjects: frozenset[str]
    classification: str
    policy_version: str
    representation_id: str
    expires_at: float
    active: bool = True
    authorization_revision: str | None = None
    principal: str | None = None
    origin: str | None = None

    @classmethod
    def mapped(
        cls,
        subjects: frozenset[str],
        policy_version: str,
        representation_id: str,
        expires_at: float,
        label: str,
        mapping: dict[str, str],
    ) -> "Grant":
        if not label.strip() or label not in mapping:
            raise HarnessError("UNKNOWN_CLASSIFICATION")
        return cls(
            subjects, mapping[label], policy_version, representation_id, expires_at
        )


@dataclass(frozen=True)
class TableSchema:
    """Trusted one-based columns. Every remaining field is preserved as context."""

    identity: int
    kind: Literal["text", "number", "quantity", "currency", "percent"] = "text"
    unit: str = ""


def _row(
    table: dict[str, Any],
    row: int,
    column: int,
    block: dict[str, Any],
    schema: TableSchema | None,
) -> tuple[str, str]:
    headers, rows = table["headers"], table["rows"]
    if (
        type(row) is not int
        or type(column) is not int
        or not 1 <= row <= len(rows)
        or not 1 <= column <= len(headers)
        or table.get("merged_cells")
        or table.get("merged")
        or table.get("incomplete")
        or len({h.strip().casefold() for h in headers}) != len(headers)
        or any(not h.strip() for h in headers)
        or any(len(r) != len(headers) for r in rows)
    ):
        raise HarnessError("INVALID_CELL")
    values = rows[row - 1]

    def unique(i: int) -> bool:
        labels = {r[i].strip().casefold() for r in rows}
        return "" not in labels and len(labels) == len(rows)

    if schema:
        if (
            type(schema.identity) is not int
            or not 1 <= schema.identity <= len(headers)
            or schema.identity == column
            or not unique(schema.identity - 1)
        ):
            raise HarnessError("AMBIGUOUS_CELL")
        key = schema.identity - 1
    else:
        candidates = [
            i
            for i in range(len(headers))
            if i != column - 1
            and unique(i)
            and all(re.match(r"[^\W\d_]", r[i].strip()) for r in rows)
        ]
        if len(candidates) != 1:
            raise HarnessError("AMBIGUOUS_CELL")
        key = candidates[0]
    value = values[column - 1]
    if not value.strip() or any(
        any(c in v for c in "|\r\n") for v in [*headers, *values]
    ):
        raise HarnessError("INVALID_CELL")
    if schema:
        number = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
        unit = re.escape(schema.unit)
        patterns = {
            "text": r".+",
            "number": number,
            "percent": number + r"\s*%",
            "quantity": number + r"\s*" + unit,
            "currency": unit + r"\s*" + number,
        }
        if (
            schema.kind not in patterns
            or (schema.kind in ("currency", "quantity") and not schema.unit.strip())
            or not re.fullmatch(patterns[schema.kind], value)
        ):
            raise HarnessError("INVALID_VALUE")
    pairs = list(zip(headers, values, strict=True))
    text = " | ".join(f"{h}: {v}" for h, v in pairs if v)
    if block["text"].split("\n").count(text) != 1:
        raise HarnessError("WRONG_TABLE_BLOCK")
    context = [
        f"{h}: {v}"
        for i, (h, v) in enumerate(pairs)
        if i not in (key, column - 1) and v
    ]
    notes = table.get("footnotes", [])
    if not isinstance(notes, list) or not all(
        isinstance(n, str) and n.strip() for n in notes
    ):
        raise HarnessError("AMBIGUOUS_CELL")
    if table.get("caption"):
        context.append(table["caption"])
    context.extend(notes)
    suffix = " (" + ", ".join(context) + ")" if context else ""
    return (
        text,
        f"For {headers[key]} {values[key]}, {headers[column - 1]} is {value}{suffix}.",
    )


def from_document(
    doc: dict[str, Any],
    grant: Grant,
    chunk_id: str,
    block_ids: tuple[str, ...],
    *,
    cell: tuple[int, int] | None = None,
    schema: TableSchema | None = None,
    chunk_hash: str | None = None,
    approved_spans: tuple[tuple[int, int], ...] = (),
    protected_hash: str | None = None,
) -> Source:
    """Only complete consecutive blocks on one page, or one mapped table row."""
    if (
        doc["schema_version"] != "1.0"
        or doc["security_status"] != "passed"
        or doc["redaction_status"] not in ("applied", "not_required")
        or not doc["content_hash"]
        or not isinstance(grant.expires_at, (int, float))
        or not block_ids
        or len(block_ids) > 64
        or len(set(block_ids)) != len(block_ids)
        or not grant.representation_id.strip()
        or not grant.policy_version.strip()
        or not isinstance(grant.classification, str)
        or not grant.classification.strip()
    ):
        raise HarnessError("INVALID_RECORD")
    matches = [
        (p, i)
        for p in doc["pages"]
        for i, b in enumerate(p["blocks"])
        if b["block_id"] == block_ids[0]
    ]
    if len(matches) != 1:
        raise HarnessError("UNKNOWN_BLOCK")
    page, index = matches[0]
    blocks = page["blocks"][index : index + len(block_ids)]
    if page["status"] != "ok" or tuple(b["block_id"] for b in blocks) != block_ids:
        raise HarnessError("INVALID_BLOCKS")
    number = page["page_number"]
    anchors = tuple(
        Anchor(
            b["block_id"],
            **(b.get("location") or page["location"]),
            heading_path=tuple(b["heading_path"]),
        )
        for b in blocks
    )
    text = "\n\n".join(b["text"] for b in blocks)
    cell_id = None
    table = None
    answer = None
    if cell is not None or any(b["type"] == "table" for b in blocks):
        if not cell or len(blocks) != 1 or blocks[0]["type"] != "table":
            raise HarnessError("CELL_REQUIRED")
        tables = [t for t in doc["tables"] if t["table_id"] == blocks[0]["table_id"]]
        if (
            len(tables) != 1
            or tables[0]["page_number"] != number
            or tables[0]["heading_path"] != blocks[0]["heading_path"]
        ):
            raise HarnessError("WRONG_TABLE")
        table = tables[0]
        if any("MERGED" in w["code"] for w in doc.get("warnings", [])):
            raise HarnessError("AMBIGUOUS_CELL")
        text, answer = _row(table, *cell, blocks[0], schema)
        cell_id = f"{table['table_id']}:r{cell[0]}:c{cell[1]}"
    provenance = hashlib.sha256(
        json.dumps(
            [doc["provenance"], doc["access_context"], table, blocks], sort_keys=True
        ).encode()
    ).hexdigest()
    warnings = tuple(
        w["code"] for w in doc.get("warnings", []) if w["page_number"] in (None, number)
    )
    source = Source(
        chunk_id,
        doc["document_id"],
        doc["document_version"],
        number,
        text,
        doc["tenant_id"],
        grant.subjects,
        grant.classification,
        cell_id,
        doc["source_type"],
        anchors,
        grant.representation_id,
        doc["content_hash"],
        grant.policy_version,
        doc["access_context"].get("visibility"),
        page["extraction_method"],
        warnings,
        doc["processing_status"] == "completed"
        and not doc.get("failed_pages")
        and not doc.get("errors")
        and not any(
            w["code"] == "IMAGE_TEXT_MAY_BE_MISSING" for w in doc.get("warnings", [])
        ),
        grant.active,
        grant.expires_at,
        provenance,
        page_label=page.get("page_label") if number is not None else None,
        principal=grant.principal,
        authorization_revision=grant.authorization_revision,
        origin=grant.origin,
        table_answer=answer,
        approved_spans=approved_spans,
        protected_hash=protected_hash,
    )
    if protected_hash is not None:
        protected = "\n\n".join(p["text"] for p in doc["pages"])
        if hashlib.sha256(
            protected.encode()
        ).hexdigest() != protected_hash.removeprefix("sha256:"):
            raise HarnessError("STALE_REPRESENTATION")
    if chunk_hash is not None and chunk_hash.removeprefix("sha256:") != source.digest:
        raise HarnessError("STALE_CHUNK")
    return source

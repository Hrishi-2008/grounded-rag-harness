"""Adapter for a trusted, schema-validated A v1 record and a current registry grant."""

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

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


def _row(table: dict[str, Any], row: int, column: int, block: dict[str, Any]) -> str:
    headers, rows = table["headers"], table["rows"]
    if (
        type(row) is not int
        or type(column) is not int
        or not 1 <= row <= len(rows)
        or not 2 <= column <= len(headers)
        or table.get("merged_cells")
        or table.get("incomplete")
        or len({h.strip().casefold() for h in headers}) != len(headers)
        or any(len(r) != len(headers) for r in rows)
    ):
        raise HarnessError("INVALID_CELL")
    values = rows[row - 1]
    if (
        not values[0].strip()
        or not values[column - 1].strip()
        or sum(r[0].strip().casefold() == values[0].strip().casefold() for r in rows)
        != 1
        or any(not h.strip() for h in headers)
        or any(any(c in v for c in "|\r\n") for v in [*headers, *values])
    ):
        raise HarnessError("AMBIGUOUS_CELL")
    text = " | ".join(f"{h}: {v}" for h, v in zip(headers, values, strict=True) if v)
    if text not in block["text"].split("\n"):
        raise HarnessError("WRONG_TABLE_BLOCK")
    return text


def from_document(
    doc: dict[str, Any],
    grant: Grant,
    chunk_id: str,
    block_ids: tuple[str, ...],
    *,
    cell: tuple[int, int] | None = None,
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
        text = _row(table, *cell, blocks[0])
        headers = table["headers"]
        values = table["rows"][cell[0] - 1]
        attr = headers[cell[1] - 1]
        value = values[cell[1] - 1]
        if (
            table.get("footnotes")
            or table.get("caption")
            or table.get("merged")
            or any("MERGED" in w["code"] for w in doc.get("warnings", []))
        ):
            raise HarnessError("AMBIGUOUS_CELL")
        if (
            headers[0].casefold() == "employee type"
            and attr.casefold() in ("sick leave", "annual leave")
            and all(h.casefold() in {"annual leave", "sick leave"} for h in headers[1:])
            and re.fullmatch(r"\d+(?:\.\d+)? days?", value)
        ):
            answer = f"{values[0]} employees receive {value} of {attr.lower()}."
        elif len(headers) == 2:
            answer = f"For {headers[0]} {values[0]}, {attr} is {value}."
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

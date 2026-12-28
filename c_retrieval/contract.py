"""Minimal schema check used by contract tests. Replace with the team's shared schema when approved.

Contract status note:
- `query_id`, `retrieval_strategy` ("hybrid" | "keyword"), `results`, and `status` align with the
  Team Guide Section 7.3 example.
- `page_number` is `int >= 1` for PDFs and `None` (`null`) for non-paginated formats (DOCX, TXT, CSV,
  HTML), aligned with Component A v1.0 (`NormalizedDocument`).
- `block_id` and `location` carry Component A v1.0 block/segment positions through Component B to D.
- Extended fields (`original_query`, `status_reason`, `warnings`, `sub_query_ids`, `section_path`,
  `error`, `document_version`, `parent_id`, `block_id`, `location`) are PROPOSALS pending joint
  approval by Components B, D, E, and Role 6. They are NOT final team contracts yet.
"""
import math

TOP = {"query_id": str, "original_query": str, "retrieval_strategy": str, "status": str,
       "status_reason": (str, type(None)), "warnings": list, "results": list, "error": (dict, type(None)),
       "trace_id": (str, type(None)), "permission_scope_hash": (str, type(None)),
       "schema_version": str, "attempt": int}
ITEM = {"chunk_id": str, "document_id": str, "document_version": str, "text": str,
        "page_number": (int, type(None)), "parent_id": (str, type(None)), "section_path": list,
        "sub_query_ids": list, "vector_score": (float, type(None)), "keyword_score": (float, type(None)),
        "fused_rank": int, "provenance": dict, "metadata": dict,
        "block_id": (str, type(None)), "location": (dict, type(None)),
        "generation_id": (str, type(None)), "representation_id": (str, type(None)),
        "exact_digest": (str, type(None)), "text_hash": (str, type(None)),
        "page_start": (int, type(None)), "page_end": (int, type(None)),
        "char_start": (int, type(None)), "char_end": (int, type(None)),
        "source_block_ids": list, "segments": list}
STATUSES = {"completed", "empty", "exhausted", "error"}
STRATEGIES = {"hybrid", "keyword"}
LOCATION_KINDS = {"page", "lines", "paragraphs", "rows", "html_element"}

# Fields proposed by Component C beyond the Team Guide's minimal illustrative snippet
# (pending approval by Components B, D, E, and Role 6 — not final).
PROPOSED_TOP_FIELDS = frozenset({"original_query", "status_reason", "warnings", "error"})
PROPOSED_ITEM_FIELDS = frozenset({
    "sub_query_ids", "section_path", "document_version", "parent_id", "block_id", "location"
})


def _validate_location(loc: dict, idx: int, problems: list) -> None:
    if "kind" not in loc:
        return
    kind = loc.get("kind")
    if kind not in LOCATION_KINDS:
        problems.append(f"result {idx}: unknown location.kind {kind!r}")
        return
    if kind == "html_element":
        ref = loc.get("ref")
        if not isinstance(ref, str) or not ref.strip():
            problems.append(f"result {idx}: html_element location requires non-empty 'ref'")
    else:
        start, end = loc.get("start"), loc.get("end")
        if (isinstance(start, bool) or isinstance(end, bool)
                or not isinstance(start, int) or not isinstance(end, int)
                or start < 1 or end < start):
            problems.append(f"result {idx}: {kind} location requires integer 1 <= start <= end")


def validate_result_dict(d: dict) -> list:
    problems = []
    for name, spec in ((("top"), TOP),):
        if set(d) != set(spec):
            problems.append(f"top-level keys differ: {sorted(set(d) ^ set(spec))}")
        for k, t in spec.items():
            if k in d and not isinstance(d[k], t):
                problems.append(f"{k} has wrong type")
    if not isinstance(d.get("query_id"), str) or not d["query_id"].strip():
        problems.append("query_id must be a non-empty string")
    if d.get("status") not in STATUSES:
        problems.append("unknown status")
    if d.get("retrieval_strategy") not in STRATEGIES:
        problems.append("unknown retrieval_strategy (expected lowercase 'hybrid' or 'keyword')")
    for i, it in enumerate(d.get("results", [])):
        if set(it) != set(ITEM):
            problems.append(f"result {i} keys differ: {sorted(set(it) ^ set(ITEM))}")
        for k, t in ITEM.items():
            if k in it and not isinstance(it[k], t):
                problems.append(f"result {i}: {k} has wrong type")
        fr = it.get("fused_rank")
        if isinstance(fr, bool) or not isinstance(fr, int) or fr < 1:
            problems.append(f"result {i}: fused_rank must be int >= 1")
        for score_key in ("vector_score", "keyword_score"):
            sv = it.get(score_key)
            if sv is not None and (isinstance(sv, bool) or not isinstance(sv, float) or not math.isfinite(sv)):
                problems.append(f"result {i}: {score_key} must be a finite float or None")
        pg = it.get("page_number")
        if pg is not None and (isinstance(pg, bool) or not isinstance(pg, int) or pg < 1):
            problems.append(f"result {i}: page_number must be int >= 1 or None")
        bid = it.get("block_id")
        if isinstance(bid, str) and not bid.strip():
            problems.append(f"result {i}: block_id cannot be blank when set")
        loc = it.get("location")
        if isinstance(loc, dict):
            _validate_location(loc, i, problems)
    return problems

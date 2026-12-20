"""Minimal schema check used by contract tests. Replace with the team's shared schema when approved.

Contract status note:
- `query_id`, `retrieval_strategy` ("hybrid" | "keyword"), `results`, and `status` align with the
  Team Guide Section 7.3 example.
- Extended fields (`original_query`, `status_reason`, `warnings`, `sub_query_ids`, `section_path`, `error`,
  plus item-level `document_version` and `parent_id`) are PROPOSALS pending review and approval by
  Components B, D, E, and Role 6. They are NOT final team contracts yet.
"""
TOP = {"query_id": str, "original_query": str, "retrieval_strategy": str, "status": str,
       "status_reason": (str, type(None)), "warnings": list, "results": list, "error": (dict, type(None))}
ITEM = {"chunk_id": str, "document_id": str, "document_version": str, "text": str, "page_number": int,
        "parent_id": (str, type(None)), "section_path": list, "sub_query_ids": list,
        "vector_score": (float, type(None)), "keyword_score": (float, type(None)), "fused_rank": int,
        "provenance": dict, "metadata": dict}
STATUSES = {"completed", "empty", "exhausted", "error"}
STRATEGIES = {"hybrid", "keyword"}

# Fields proposed by Component C beyond the Team Guide's minimal illustrative snippet
# (pending approval by Components B, D, E, and Role 6 — not final).
PROPOSED_TOP_FIELDS = frozenset({"original_query", "status_reason", "warnings", "error"})
PROPOSED_ITEM_FIELDS = frozenset({"sub_query_ids", "section_path", "document_version", "parent_id"})


def validate_result_dict(d: dict) -> list:
    problems = []
    for name, spec in ((("top"), TOP),):
        if set(d) != set(spec):
            problems.append(f"top-level keys differ: {sorted(set(d) ^ set(spec))}")
        for k, t in spec.items():
            if k in d and not isinstance(d[k], t):
                problems.append(f"{k} has wrong type")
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
    return problems

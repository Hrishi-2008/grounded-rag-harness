"""Hand-authored synthetic evaluation cases, version 1.

Labels are illustrative and have not been independently reviewed.
"""
DATASET_ID = "component-d-synthetic-v1"
LEAVE_HASH = "6aa4b5ffc25506c099f9f781527badace48d613932467aeddd4e484295950f56"


def doc(id, text, *, version="v1", effective="2020-01-01", expires=None):
    return {"chunk_id": id, "document_id": "doc-" + id, "document_version": version, "text": text,
            "_effective": effective, "_expires": expires}


def case(id, query, docs, requirements, support, sufficient, *, conflicts=False, valid=None, current=False, duplicates=0):
    return {"id": id, "query": query, "docs": docs, "requirements": requirements, "support": support,
            "sufficient": sufficient, "conflicts": conflicts, "current": current, "duplicates": duplicates,
            "valid_ids": valid if valid is not None else [d["chunk_id"] for d in docs]}


CASES = (
    case("simple", "leave days", [dict(doc("a", "Employees receive 20 days of leave."), _hash=LEAVE_HASH)],
         ["leave days"], {"q1": ["a"]}, True),
    case("integrity_mismatch", "leave", [dict(doc("a", "Employees receive 25 days of leave."), _hash=LEAVE_HASH)],
         ["leave"], {"q1": ["a"]}, False),
    case("multipart", "leave; travel", [doc("a", "Employees receive 20 days of leave."),
         doc("b", "Travel requires approval.")], ["leave", "travel"], {"q1": ["a"], "q2": ["b"]}, True),
    case("missing", "leave; travel", [doc("a", "Employees receive 20 days of leave.")],
         ["leave", "travel"], {"q1": ["a"]}, False),
    case("numeric_conflict", "leave", [doc("a", "Employees receive 20 days of leave."),
         doc("b", "Employees receive 25 days of leave.")], ["leave"], {"q1": ["a", "b"]}, False, conflicts=True),
    case("expired", "leave", [doc("a", "Employees receive 20 days of leave.", expires="2021-01-01")],
         ["leave"], {"q1": ["a"]}, False, current=True),
    case("unregistered", "leave", [dict(doc("a", "Employees receive 20 days of leave."), _registered=False)],
         ["leave"], {"q1": ["a"]}, False),
    case("invalid", "leave", [doc("a", "Employees receive 20 days of leave."),
         {"chunk_id": "bad", "text": "Employees receive 25 days of leave."}],
         ["leave"], {"q1": ["a"]}, False, valid=["a"]),
    case("duplicate", "leave", [doc("a", "Employees receive 20 days of leave."),
         doc("a", "Employees receive 20 days of leave.")],
         ["leave"], {"q1": ["a"]}, True, valid=["a"], duplicates=1),
    case("versions", "leave", [doc("a", "Employees receive 20 days of leave."),
         dict(doc("b", "Employees receive 20 days of leave.", version="v2"), document_id="doc-a")],
         ["leave"], {"q1": ["a", "b"]}, True),
    case("comparison", "employee leave; contractor leave", [
         doc("a", "Employees receive 20 days of leave."), doc("b", "Contractors receive 10 days of leave.")],
         ["employee leave", "contractor leave"], {"q1": ["a"], "q2": ["b"]}, True),
    case("conditional", "approved travel", [doc("a", "Travel requires approval if international.")],
         ["approved travel"], {"q1": ["a"]}, True),
    case("conditional_conflict", "travel", [doc("a", "Travel is allowed if approved."),
         doc("b", "Travel is not allowed if approved.")], ["travel"], {"q1": ["a", "b"]}, False, conflicts=True),
    case("multihop_missing", "policy owner; owner contact", [doc("a", "The policy owner is Operations.")],
         ["policy owner", "owner contact"], {"q1": ["a"]}, False),
    case("temporal", "leave", [doc("a", "Employees receive 20 days of leave.", expires="2021-01-01"),
         doc("b", "Employees receive 25 days of leave.", effective="2022-01-01")],
         ["leave"], {"q1": ["b"]}, True, conflicts=True, current=True),
    case("empty", "leave", [], ["leave"], {}, False),
)

# Expected gate failures for the subset with explicit gate labels.
GATE_LABELS = {
    "simple": (), "missing": ("missing_mandatory_requirements",),
    "numeric_conflict": ("material_conflict",), "expired": ("source_requirements_unmet",),
    "unregistered": ("source_requirements_unmet",),
    "conditional_conflict": ("material_conflict",), "multihop_missing": ("missing_mandatory_requirements",),
    "empty": ("no_supported_evidence", "missing_mandatory_requirements"),
}

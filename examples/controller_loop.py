"""Sketch of how Component E drives C's bounded refinement. E owns the loop and the budget; C only answers.
Run from the project root:  python examples/controller_loop.py"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from c_retrieval import Budget, Identity, MockKB, Refinement, RetrievalRequest, load_chunks, retrieve  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "mocks")
QUERY = "What are the eligibility requirements, application procedure, and approval timeline for reimbursement?"


def evidence_is_sufficient(results) -> bool:
    """Stand-in for Component D: the answer needs a sentence stating an approval time. None exists in the mock KB."""
    return any("approved within" in r.text for r in results)


def main():
    raw = json.load(open(os.path.join(ROOT, "identities.json")))["alice"]
    who = Identity(raw["user_id"], raw["tenant_id"], frozenset(raw["subjects"]))
    kb = MockKB(load_chunks(os.path.join(ROOT, "mock_kb.json")))
    seen, all_results, attempt = set(), [], 0
    while True:
        ref = Refinement(attempt, ("approval timeline",), frozenset(seen)) if attempt else None
        res = retrieve(RetrievalRequest("req-1", "trace-1", QUERY, who, Budget(1500, 30), ref), kb)
        print(f"attempt {attempt}: status={res.status} reason={res.status_reason} new={[r.chunk_id for r in res.results]}")
        if res.status in ("exhausted", "error"):
            print("E decision: abstain and tell the user what is missing")
            return
        seen |= {r.chunk_id for r in res.results}
        all_results += res.results
        if evidence_is_sufficient(all_results):
            print("E decision: generate and verify")
            return
        attempt += 1


if __name__ == "__main__":
    main()

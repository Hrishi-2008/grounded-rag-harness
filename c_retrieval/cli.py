"""Try Component C from the terminal:
   python -m c_retrieval.cli --user alice --query "How many leave days do contract staff get?"
"""
import argparse
import json
import logging
import os
import sys
import uuid

from .kb import MockKB, load_chunks
from .models import Budget, Identity, Refinement, RetrievalRequest
from .pipeline import retrieve

ROOT = os.path.join(os.path.dirname(__file__), "..", "mocks")


def main(argv=None):
    p = argparse.ArgumentParser(prog="c_retrieval.cli")
    p.add_argument("--user", required=True, help="name from mocks/identities.json")
    p.add_argument("--query", required=True)
    p.add_argument("--attempt", type=int, help="refinement attempt number (1, 2, ...)")
    p.add_argument("--missing", action="append", default=[], help="missing information item (repeatable)")
    p.add_argument("--seen", action="append", default=[], help="chunk id already seen (repeatable)")
    p.add_argument("--deadline-ms", type=int, default=1500)
    p.add_argument("--json", action="store_true", help="print the full RetrievalResultSet as JSON")
    p.add_argument("--trace", action="store_true", help="print the trace log line to stderr")
    a = p.parse_args(argv)
    if a.trace:
        logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="TRACE %(message)s")

    ids = json.load(open(os.path.join(ROOT, "identities.json")))
    i = ids[a.user]
    ident = Identity(i["user_id"], i["tenant_id"], frozenset(i["subjects"]))
    ref = Refinement(a.attempt, tuple(a.missing), frozenset(a.seen)) if a.attempt else None
    req = RetrievalRequest(f"req-{uuid.uuid4().hex[:6]}", f"trace-{uuid.uuid4().hex[:6]}", a.query, ident,
                           Budget(a.deadline_ms, 30), ref)
    kb = MockKB(load_chunks(os.path.join(ROOT, "mock_kb.json")))
    res = retrieve(req, kb)

    if a.json:
        print(json.dumps(res.to_dict(), indent=2))
        return
    print(f"status: {res.status}  reason: {res.status_reason or '-'}  strategy: {res.retrieval_strategy}  "
          f"warnings: {','.join(res.warnings) or '-'}")
    if res.error:
        print(f"error: {res.error.code} (retryable={res.error.retryable}) {res.error.message}")
    print(f"{'#':>2}  {'chunk_id':<10} {'doc/ver':<10} {'pg':>2}  {'section path':<40} {'kw':>6} {'vec':>6}  sub")
    for r in res.results:
        path = " > ".join(r.section_path)
        path = path if len(path) <= 40 else path[:37] + "..."
        pg = "-" if r.page_number is None else str(r.page_number)
        kw = "-" if r.keyword_score is None else f"{r.keyword_score:.2f}"
        vc = "-" if r.vector_score is None else f"{r.vector_score:.2f}"
        print(f"{r.fused_rank:>2}  {r.chunk_id:<10} {r.document_id + '/' + r.document_version:<10} {pg:>2}  "
              f"{path:<40} {kw:>6} {vc:>6}  {','.join(r.sub_query_ids)}")


if __name__ == "__main__":
    main()

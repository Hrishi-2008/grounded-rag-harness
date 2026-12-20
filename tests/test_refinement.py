from c_retrieval import Config, Refinement, retrieve

Q = "What are the eligibility requirements, application procedure, and approval timeline for reimbursement?"


def first_ids(kb, make_request):
    return frozenset(r.chunk_id for r in retrieve(make_request(Q), kb).results)


def test_R1_attempt_one_doubles_top_k(kb, make_request):
    retrieve(make_request(Q), kb)
    base = {c[2] for c in kb.calls}
    kb.calls.clear()
    retrieve(make_request(Q, refinement=Refinement(1, ("approval timeline",), frozenset())), kb)
    assert {c[2] for c in kb.calls} == {min(b * 2, 100) for b in base} == {60}


def test_R1_attempt_two_searches_the_missing_part(kb, make_request):
    retrieve(make_request(Q, refinement=Refinement(2, ("approval timeline",), frozenset())), kb)
    queries = {c[1] for c in kb.calls}
    assert any(q.startswith("approval timeline") for q in queries) and Q not in queries


def test_R2_attempt_above_limit_is_exhausted(kb, make_request):
    res = retrieve(make_request(Q, refinement=Refinement(3, (), frozenset())), kb)
    assert (res.status, res.status_reason, res.results) == ("exhausted", "attempt_limit", [])
    assert kb.calls == []


def test_R2_deadline_too_short_is_exhausted(kb, make_request):
    res = retrieve(make_request(Q, deadline_ms=100, refinement=Refinement(1, (), frozenset())), kb)
    assert (res.status, res.status_reason) == ("exhausted", "deadline") and kb.calls == []


def test_R3_only_seen_chunks_means_no_new_evidence(kb, make_request):
    seen = first_ids(kb, make_request)
    res = retrieve(make_request(Q, refinement=Refinement(1, ("approval timeline",), seen)), kb)
    assert (res.status, res.status_reason) == ("exhausted", "no_new_evidence")


def test_refinement_returns_only_unseen_chunks(kb, make_request):
    first = list(first_ids(kb, make_request))
    seen = frozenset(first[:3])
    res = retrieve(make_request(Q, refinement=Refinement(1, ("approval timeline",), seen)), kb)
    assert res.status == "completed" and not seen & {r.chunk_id for r in res.results}


def test_tree_rung_not_available_when_disabled(kb, make_request):
    cfg = Config(max_refinement_attempts=3)
    res = retrieve(make_request(Q, refinement=Refinement(3, (), frozenset())), kb, cfg)
    assert res.status_reason == "rung_unavailable"

from c_retrieval import Config, MockKB, retrieve
from c_retrieval.contract import validate_result_dict


def test_E1_missing_identity(kb, make_request):
    res = retrieve(make_request("annual leave", identity=None), kb)
    assert res.status == "error" and res.error.code == "missing_identity" and not res.error.retryable
    assert kb.calls == []


def test_E2_oversized_query_rejected_not_truncated(kb, make_request):
    res = retrieve(make_request("a" * 2001), kb)
    assert res.error.code == "invalid_query" and kb.calls == []


def test_E2_empty_query_rejected(kb, make_request):
    assert retrieve(make_request("   "), kb).error.code == "invalid_query"


def test_E2_bad_budget_rejected(kb, make_request):
    assert retrieve(make_request("annual leave", deadline_ms=0), kb).error.code == "invalid_budget"


def test_E3_keyword_down_vector_up_is_degraded(chunks, make_request):
    res = retrieve(make_request("annual leave days"), MockKB(chunks, fail={"keyword"}))
    assert res.status == "completed" and "degraded:vector_only" in res.warnings
    assert all(r.keyword_score is None for r in res.results)


def test_E3_vector_down_keyword_up_is_degraded(chunks, make_request):
    res = retrieve(make_request("annual leave days"), MockKB(chunks, fail={"vector"}))
    assert res.status == "completed" and "degraded:keyword_only" in res.warnings
    assert all(r.vector_score is None for r in res.results)


def test_E4_both_down_is_retryable_failure(chunks, make_request):
    res = retrieve(make_request("annual leave days"), MockKB(chunks, fail={"keyword", "vector"}))
    assert res.status == "error" and res.error.code == "backend_failure" and res.error.retryable


def test_E4_slow_backend_times_out(chunks, make_request):
    slow = MockKB(chunks, delay_ms={"keyword": 400, "vector": 400})
    res = retrieve(make_request("annual leave days"), slow, Config(per_search_timeout_ms=50))
    assert res.error.code == "backend_timeout" and res.error.retryable


def test_E5_no_match_is_empty_not_invented(kb, make_request):
    res = retrieve(make_request("quantum computing qubits"), kb)
    assert res.status == "empty" and res.results == []


def test_C1_output_matches_contract(kb, make_request):
    for q in ("annual leave days", "quantum computing", "POL-2024-07"):
        assert validate_result_dict(retrieve(make_request(q), kb).to_dict()) == []


def test_C1_error_output_matches_contract(kb, make_request):
    assert validate_result_dict(retrieve(make_request("x", identity=None), kb).to_dict()) == []


def test_trace_contains_no_query_text(kb, make_request, caplog):
    import logging
    with caplog.at_level(logging.INFO, logger="c_retrieval"):
        retrieve(make_request("secret salary question"), kb)
    assert caplog.records and "secret salary" not in caplog.text


def test_C2_output_strategy_is_lowercase_while_internal_plan_stays_uppercase(kb, make_request):
    from c_retrieval.planning import make_plan
    from c_retrieval.query import classify, normalize

    for raw_q, expected_internal, expected_output in (
        ("annual leave days", "HYBRID", "hybrid"),
        ("POL-2024-07", "KEYWORD", "keyword"),
    ):
        norm = normalize(raw_q)
        plan = make_plan(norm, classify(norm), Config())
        assert plan.strategy == expected_internal
        res = retrieve(make_request(raw_q), kb)
        assert res.retrieval_strategy == expected_output
        assert res.to_dict()["retrieval_strategy"] == expected_output
        assert validate_result_dict(res.to_dict()) == []


def test_C2_output_strategy_is_lowercase_across_empty_exhausted_and_error(chunks, kb, make_request):
    from c_retrieval import Refinement

    empty_res = retrieve(make_request("quantum computing qubits"), kb)
    assert empty_res.status == "empty" and empty_res.retrieval_strategy == "hybrid"

    exhausted_deadline = retrieve(
        make_request("POL-2024-07", deadline_ms=100, refinement=Refinement(1, (), frozenset())), kb
    )
    assert exhausted_deadline.status == "exhausted" and exhausted_deadline.retrieval_strategy == "keyword"

    seen_kw = frozenset(r.chunk_id for r in retrieve(make_request("POL-2024-07"), kb).results)
    exhausted_no_new = retrieve(
        make_request("POL-2024-07", refinement=Refinement(1, (), seen_kw)), kb
    )
    assert exhausted_no_new.status == "exhausted" and exhausted_no_new.retrieval_strategy == "keyword"

    err_validation = retrieve(make_request("annual leave", identity=None), kb)
    assert err_validation.status == "error" and err_validation.retrieval_strategy == "hybrid"

    err_backend_kw = retrieve(make_request("POL-2024-07"), MockKB(chunks, fail={"keyword"}))
    assert err_backend_kw.status == "error" and err_backend_kw.retrieval_strategy == "keyword"

    for r in (empty_res, exhausted_deadline, exhausted_no_new, err_validation, err_backend_kw):
        assert validate_result_dict(r.to_dict()) == []


def test_C2_contract_rejects_uppercase_or_unknown_retrieval_strategy(kb, make_request):
    payload = retrieve(make_request("annual leave days"), kb).to_dict()
    for bad in ("HYBRID", "KEYWORD", "vector", ""):
        mutated = dict(payload, retrieval_strategy=bad)
        problems = validate_result_dict(mutated)
        assert any("retrieval_strategy" in p for p in problems)

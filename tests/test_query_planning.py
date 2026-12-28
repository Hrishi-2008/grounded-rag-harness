from c_retrieval import retrieve
from c_retrieval.config import Config
from c_retrieval.planning import make_plan
from c_retrieval.query import classify, normalize


def plan_for(q, cfg=Config()):
    q = normalize(q)
    return classify(q), make_plan(q, classify(q), cfg)


def test_Q1_identifier_only_uses_keyword():
    profile, plan = plan_for("POL-2024-07")
    assert profile.type == "EXACT_TERM" and plan.strategy == "KEYWORD"


def test_Q1_identifier_inside_sentence_still_hybrid():
    _, plan = plan_for("What does POL-2024-07 say about equipment?")
    assert plan.strategy == "HYBRID"


def test_Q2_list_question_splits_into_parts():
    profile, plan = plan_for("What are the eligibility requirements, application procedure, and approval timeline for reimbursement?")
    assert profile.type == "MULTI_PART"
    assert [s.text for s in plan.sub_queries] == ["eligibility requirements for reimbursement",
                                                  "application procedure for reimbursement",
                                                  "approval timeline for reimbursement"]


def test_Q2_two_questions_split():
    profile, plan = plan_for("How many sick days do I get? When does probation end?")
    assert profile.type == "MULTI_PART" and len(plan.sub_queries) == 2


def test_Q2_parts_are_capped_with_warning():
    _, plan = plan_for("What are the a, b, c, d, e, and f for leave?", Config(max_sub_queries=4))
    assert len(plan.sub_queries) == 4 and "parts_truncated" in plan.warnings


def test_Q3_comparison_gets_one_query_per_side_plus_original():
    profile, plan = plan_for("What is the difference between annual leave and sick leave?")
    assert profile.type == "COMPARISON"
    assert [s.text for s in plan.sub_queries][:2] == ["annual leave", "sick leave"] and len(plan.sub_queries) == 3


def test_multi_part_results_cover_each_part(kb, make_request):
    res = retrieve(make_request("What are the eligibility requirements, application procedure, and approval timeline for reimbursement?"), kb)
    by_sub = {s for r in res.results for s in r.sub_query_ids}
    assert {"q1", "q2"} <= by_sub
    assert {"R-ELIG", "R-PROC"} <= {r.chunk_id for r in res.results}


def test_temporal_hint_detected():
    assert classify("What is the current leave policy?").temporal_hint is True

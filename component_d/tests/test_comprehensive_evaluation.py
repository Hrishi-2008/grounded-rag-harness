import json

import pytest

from component_d.evaluate_comprehensive import evaluate, ranking


def test_ranking_metrics_include_unretrieved_relevant_items():
    result = ranking(["b", "a"], {"a", "c"})
    assert result["MRR"] == .5
    assert result["MAP"] == .25
    assert result["Recall@3"] == .5
    assert 0 < result["NDCG@3"] < 1


def test_evaluation_is_reproducible_and_covers_all_stages():
    first, second = evaluate(), evaluate()
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert first["cases"] == len(first["case_results"])
    assert all(f"stage{i}" in first for i in range(1, 9))
    assert first["stage8"]["schema_valid"] == first["cases"]
    assert first["stage1"]["duplicate_count_accuracy"] == 1

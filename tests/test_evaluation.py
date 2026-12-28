"""Phase 4 unit & CLI tests for `evaluation/run_eval.py`."""
from __future__ import annotations

import json
import os

from c_retrieval import load_chunks
from evaluation.run_eval import (
    SMOKE_BANNER,
    build_fixed_size_chunks,
    evaluate_variants,
    format_report,
    load_dataset,
    load_identities,
    main,
    percentile,
    recall_at_k,
    reciprocal_rank,
)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SMOKE_PATH = os.path.join(ROOT, "evaluation", "smoke_dataset.json")
KB_PATH = os.path.join(ROOT, "mocks", "mock_kb.json")
IDS_PATH = os.path.join(ROOT, "mocks", "identities.json")


def test_metrics_recall_mrr_and_percentiles_match_hand_calculations():
    assert recall_at_k(["A", "B", "C", "D", "E", "F"], ["B", "F"], k=5) == 0.5
    assert recall_at_k(["A", "B", "F"], ["B", "F"], k=5) == 1.0
    assert reciprocal_rank(["X", "Y", "GOLD", "Z"], ["GOLD"]) == 1.0 / 3.0
    assert reciprocal_rank(["X", "Y"], ["GOLD"]) == 0.0
    assert percentile([10.0, 20.0, 30.0, 40.0, 100.0], 50.0) == 30.0
    assert round(percentile([10.0, 20.0, 30.0, 40.0, 100.0], 95.0), 3) == 88.0


def test_fixed_size_chunking_never_crosses_tenant_or_access_control_boundaries():
    section_chunks = load_chunks(KB_PATH)
    by_id = {c.chunk_id: c for c in section_chunks}
    fixed_chunks, origin_map = build_fixed_size_chunks(section_chunks, window_chars=80, overlap_chars=15)
    assert fixed_chunks

    for fc in fixed_chunks:
        origins = origin_map[fc.chunk_id]
        assert origins
        for oid in origins:
            orig = by_id[oid]
            assert orig.tenant_id == fc.tenant_id
            assert orig.access_control == fc.access_control
            assert orig.document_id == fc.document_id


def test_role7_plain_array_dataset_schema_and_variants_execute(tmp_path):
    role7_sample = [
        {"query": "How many sick days do I get?", "user": "alice", "gold_chunk_ids": ["L2-SICK"]},
        {"query": "POL-2024-07", "user": "alice", "gold_chunk_ids": ["W-1"]},
    ]
    ds_file = tmp_path / "labelled_queries.json"
    ds_file.write_text(json.dumps(role7_sample), encoding="utf-8")

    cases, is_smoke = load_dataset(str(ds_file))
    assert len(cases) == 2 and not is_smoke

    metrics = evaluate_variants(cases, load_chunks(KB_PATH), load_identities(IDS_PATH))
    assert [m.variant for m in metrics] == ["A", "B", "C"]
    for m in metrics:
        assert 0.0 <= m.recall_at_5 <= 1.0
        assert 0.0 <= m.mrr <= 1.0
        assert m.p50_ms >= 0.0 and m.p95_ms >= m.p50_ms


def test_smoke_dataset_stamps_smoke_test_only_in_stdout_and_json(tmp_path, capsys):
    json_out = tmp_path / "report.json"
    rc = main(["--dataset", SMOKE_PATH, "--json-out", str(json_out)])
    assert rc == 0
    captured = capsys.readouterr().out
    assert "SMOKE TEST ONLY" in captured
    assert SMOKE_BANNER in captured

    saved = json.loads(json_out.read_text(encoding="utf-8"))
    assert saved["smoke_test_only"] is True
    assert "SMOKE TEST ONLY" in saved["warning"]
    assert [v["variant"] for v in saved["variants"]] == ["A", "B", "C"]


def test_format_report_includes_banner_when_smoke_flag_enabled():
    cases, _ = load_dataset(SMOKE_PATH)
    metrics = evaluate_variants(cases, load_chunks(KB_PATH), load_identities(IDS_PATH))
    txt = format_report(metrics, "custom_file.json", is_smoke=True)
    assert txt.startswith(SMOKE_BANNER) and txt.endswith(SMOKE_BANNER)

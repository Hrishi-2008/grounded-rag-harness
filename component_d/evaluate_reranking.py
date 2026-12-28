"""Synthetic Stage 2 evaluation. Run with python -m component_d.evaluate_reranking."""
from dataclasses import replace
import json
import time

from .config import ComponentDConfig
from .evaluate_semantics import ranking_metrics
from .semantic_eval_data import ALIASES, DATASET_VERSION
from .stages.stage1_validation import validate_candidates
from .stages.stage2_reranking import GlossaryReranker, lexical_relevance, rerank


def main():
    cfg = replace(ComponentDConfig(), max_similarity_pairs=0)
    rows = [dict(chunk_id=f"c{i:05}", document_id=f"d{i % 10}", document_version="v1",
                 text=f"Employees receive {i} days of annual leave.") for i in range(1000)]
    candidates = validate_candidates(rows, cfg).accepted
    def identities(pool):
        return [(e.chunk.document_id, e.chunk.document_version, e.chunk.chunk_id, e.relevance)
                for e in pool]
    first = identities(rerank("How many annual leave days?", candidates, cfg))
    reversed_order = identities(rerank("How many annual leave days?", candidates[::-1], cfg))
    started = time.perf_counter()
    for _ in range(5):
        rerank("How many annual leave days?", candidates, cfg)
    elapsed = time.perf_counter() - started
    print(json.dumps({"dataset": DATASET_VERSION, "labels": "hand-authored synthetic",
        "lexical": ranking_metrics(lambda q, ps: [lexical_relevance(q, p) for p in ps]),
        "glossary": ranking_metrics(GlossaryReranker(ALIASES).score_batch),
        "stability_under_reversal": first == reversed_order,
        "synthetic_benchmark": {"candidates": len(candidates), "iterations": 5,
            "seconds": elapsed, "candidates_per_second": len(candidates) * 5 / elapsed},
        "real_model_inference": "not executed"}, indent=2))


if __name__ == "__main__":
    main()

# Stage 2 — Reranking

## A09 follow-up

The local cross-encoder checks single-logit shape and count. The optional
glossary reranker normalizes caller-supplied aliases as a lexical baseline.
The default remains lexical. Real model loading and inference were blocked by
missing model libraries. See [semantic evaluation](SEMANTIC_EVALUATION.md) for
synthetic metrics and the local-model evaluation procedure.

## Earlier stage review

Decision — **Partially verified**. Local algorithm and provider contracts pass
tests. Real cross-encoder and LLM inference remain unverified.

Architecture references — Component D revised design, pages 8 and 16, and
optimization integration, pages 2 and 4. Team ownership guide, page 14.

| Technique and purpose | Existing / correction | Configuration and dependencies | Tests and evidence | Status |
|---|---|---|---|---|
| Retrieval hand-off — reuse C signals | Preserves signals; no retrieval repeated | CandidateChunk | test_stage2_reranking.py | Verified |
| Cross-encoder — score query/passage jointly | Added local model adapter and sigmoid of single logits | cross_encoder_model_path, device; sentence-transformers, torch, local model | Real model unavailable | Interface implemented |
| LLM alternative — score pairs through caller service | Added batch adapter; one primary path per run | use_llm_reranker; caller-provided service | Batch fake and missing-provider tests | Interface and fake verified |
| Score fusion — combine comparable signals | Added weighted reciprocal rank, cosine conversion and pool-min/max keyword scaling | score_fusion_alpha and signal weights | Fusion and missing-signal tests | Verified |
| Adaptive Top-K — stop at a score gap | Added configurable gap and minimum size within pool cap | adaptive_top_k, min_rerank_k, rerank_score_gap, rerank_pool_size | Gap and fixed-cap tests | Verified |
| Batching and ordering — retain score alignment | Added ordered batches and output validation | rerank_batch_size | Batch sizes and invalid output tests | Verified |
| Failure and fallback — expose alternate scoring | Opt-in lexical fallback on runtime failure; invalid outputs fail | allow_lexical_rerank_fallback | Failure and fallback tests | Verified |
| Model loading and latency | Local-only loading with bounded model reuse | Existing local model required | Real loading and latency not executed | Blocked |

Files — `stages/stage2_reranking.py`, `stages/evidence_models.py`,
`config.py`, `pipeline.py`, `tests/test_stage2_reranking.py`.
Stage tests — 9 passed. Full suite — 80 passed.
The default without a configured model is explicitly labeled lexical baseline.
Model quality and latency require representative evaluation data.

# Component D

Component D turns Component C retrieval results into a cited evidence package
for Component E. The pipeline does not retrieve documents or generate answers.

## Entry points

```python
from component_d.contracts import CandidateChunk, EvidenceInput
from component_d.pipeline import assess

request = EvidenceInput(
    request_id="example",
    original_query="How many sick days?",
    candidates=(CandidateChunk(
        chunk_id="c1", document_id="policy", document_version="v1",
        text="Employees receive ten sick days per year.",
    ),),
)
result = assess(request)
print(result.evidence_status, result.assessment_reason)
```

The example returns insufficient evidence. A source registry and a support
verifier are required by the default decision policy. This prevents topic
mentions from being treated as verified answers.

Use `assess_component_c` for a C result or dictionary. Use
`to_component_e_assessment_dict` from `component_d.adapters` for the current
compact E interface. Read [INTEGRATION_REVIEW.md](INTEGRATION_REVIEW.md) for
the explicit lossy-conversion policy.

## Providers

Pass version-specific `SourceRecord` values in `source_registry`, keyed by
`(document_id, document_version)`. Supply `as_of` to evaluate effective
dates. Authority rankings and scoring thresholds are configurable.

The default reranker is a labeled lexical baseline. Set
`cross_encoder_model_path` to an existing local Sentence Transformers model
directory for the optional cross-encoder provider. This requires
`sentence-transformers` and `torch`. `LLMReranker` accepts a caller-provided
batch scoring function as an alternative.

`LocalNLI` accepts a local Transformers model directory and explicit label
indices. Supply it as `nli` for claim comparison. `NLISupportVerifier` needs
an appropriate task-specific hypothesis builder and can be passed as
`support_verifier`. A question cannot automatically be treated as an
entailed statement. Without a verifier, coverage remains unknown.

Parent expansion requires a resolver. Abstractive compression requires a
compressor and a validation callback. A model tokenizer can be supplied using
`TokenizerCounter`. The default counter estimates words and punctuation.

Provider operations should be idempotent and enforce their own I/O timeouts.
An assessment-local runtime bounds retries, batches, cache size and parallel
work. Share an `ExecutionLimits` instance across calls to coordinate provider
rates and concurrency. Metrics appear in `decision_details.execution_metrics`.

## Verification

Run `python -m pytest component_d/tests` from the repository root.
Stage reviews, the optimization review and the integration review describe
tested behavior and outstanding model and policy decisions. Local fixtures
do not establish production model quality or calibrated thresholds.

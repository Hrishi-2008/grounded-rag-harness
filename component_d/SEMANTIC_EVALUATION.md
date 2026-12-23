# A09 semantic evaluation

## Decision

**A09 partially improved, semantic correctness remains unverified.** The
deterministic changes improve results on a small synthetic fixture. They do not
establish production semantic accuracy. No real model was loaded or run.

## What changed

Stage 2 retains the existing local cross-encoder and LLM alternatives. The
cross-encoder now checks for one output logit per pair and the expected output
count. An optional caller-supplied glossary normalizes domain aliases for a
transparent lexical baseline. It cannot resolve word sense or prove support.
The default remains the lexical baseline unless a scorer is configured.
Fusion, batching, stable tie order and opt-in fallback remain in place.

Stage 5 retains the A10 scheduler, comparison cap, skipped counts, source
references and temporal classification. A narrow literal-negation check now
accompanies numeric checks. Optional NLI can explicitly compare unmatched
subjects using `nli_compare_unmatched_subjects=True`. This can help aliases
reach the model and can also increase false positives. The default keeps the
previous subject filter. Unmatched claims are not passed to the literal scorer.
The local NLI adapter checks that the supplied label indices cover 0–2 and
that the model has three outputs.

Stage 6 separates explicit repeated questions joined by “and”. Other
unquoted coordination is marked for decomposition and cannot count as fully
supported. Callers can provide reviewed `query_requirements` to resolve it.
The optional local extractive QA adapter checks answer offsets, exact source
text and a caller-selected score threshold. An answer span can still be wrong.
Existing NLI and caller-verifier paths remain available. No keyword match proves
support and absent verification still produces unknown coverage.

## Dataset and measurement

`semantic_eval_data.py` contains version `a09-synthetic-v1` with four ranking
queries and 16 graded passages, ten labeled relation pairs, and six coverage
queries with nine labeled requirements. Cases include distractors, paraphrases,
literal and paraphrased contradictions, a disjoint-period pair, neutral and
entailing pairs, optional and multi-part questions, and unsupported mentions.
Labels were hand-authored separately from the algorithms. They have **not**
been independently reviewed by a second annotator. The glossary was curated
for this fixture and can overfit it. The coverage fixture uses explicit
answer-bearing regular expressions, not a semantic verifier.

Run from the repository root

    python -m component_d.evaluate_semantics

Ranking metrics use raw scorer outputs with stable input-order ties, before
pipeline score fusion. MRR is over all four passages, NDCG uses graded gains
at 3, recall uses positive labels at 3, and pairwise accuracy gives ties half
credit. Relation rows are gold labels and columns are predictions. The single
disjoint-period case is also checked for nonmateriality. Coverage compares
planned, supported requirement text with labeled requirements. False sufficiency
is false sufficient cases divided by predicted sufficient cases. False coverage
is false supported requirements divided by predicted supported requirements.
Zero denominators are reported as zero. Coverage metrics use a fixture
verifier for both planners and therefore measure planner behavior only.

| Stage 2 metric | Lexical | Glossary fixture |
|---|---:|---:|
| MRR | 0.500 | 0.625 |
| NDCG@3 | 0.693 | 0.750 |
| Recall@3 | 1.000 | 1.000 |
| Pairwise accuracy | 0.500 | 0.750 |

| Stage 5 metric | Numeric baseline | Literal rules |
|---|---:|---:|
| Contradiction precision | 1.000 | 1.000 |
| Contradiction recall | 0.333 | 0.667 |
| Contradiction F1 | 0.500 | 0.800 |
| Temporal materiality accuracy | 1.000 (1 case) | 1.000 (1 case) |

Confusion matrices in entailment, contradiction, neutral column order

| Gold | Baseline | Literal rules |
|---|---|---|
| Entailment | 1, 0, 1 | 1, 0, 1 |
| Contradiction | 0, 2, 4 | 0, 4, 2 |
| Neutral | 0, 0, 2 | 0, 0, 2 |

| Stage 6 metric | Original planner | Revised planner |
|---|---:|---:|
| Requirement precision | 1.000 | 1.000 |
| Requirement recall | 0.500 | 0.750 |
| Coverage accuracy | 0.778 | 0.889 |
| False-sufficiency rate | 0/2 | 0/2 |
| False-coverage rate | 0/2 | 0/3 |

These small counts cannot estimate real-world precision or recall. Two
paraphrased contradictions and one entailment remain missed by the literal
rules. Unresolved coordinated questions remain incomplete until reviewed.

## Local model evaluation

The following are candidate models for a future local evaluation, with no
model revisions installed or validated in this run.

| Task | Candidate | Reason |
|---|---|---|
| Reranking | [ms-marco-MiniLM-L6-v2](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) | Trained for query-passage ranking, single relevance logit. |
| NLI | [nli-deberta-v3-small](https://huggingface.co/cross-encoder/nli-deberta-v3-small) | Three-way sentence-pair classification. Verify label indices from the actual model configuration. |
| Extractive QA | [roberta-base-squad2](https://huggingface.co/deepset/roberta-base-squad2) | Extractive question answering with unanswerable examples. Scores need domain calibration. |

The project environment used Python 3.12.10 and lacked torch, transformers
and sentence-transformers. The local cache contained a MiniLM bi-encoder and
T5 files, which are not the selected task models. A package-index probe did
not find a torch distribution. No packages or model weights were installed.
Interfaces are implemented and fixture-tested. Real models were not loaded,
real inference was not executed, and model quality was not evaluated.

For a separate evaluation environment, install mutually compatible PyTorch,
Transformers 4.x and Sentence Transformers versions. Obtain approved local
model snapshots, record their exact revisions and package versions, and verify
the cross-encoder prediction API and NLI label mapping. The QA adapter uses
the Transformers 4.x question-answering pipeline. Choose the QA threshold on
a held-out domain set. The CLI accepts local directories and never downloads
models.

    python -m component_d.evaluate_semantics --cross-encoder C:/models/reranker
    python -m component_d.evaluate_semantics --nli C:/models/nli --nli-labels '{"entailment":0,"contradiction":1,"neutral":2}'
    python -m component_d.evaluate_semantics --qa C:/models/qa --qa-threshold 0.8

The indices above are illustrative. Read the selected snapshot's
`config.json` and replace them with its actual indices. Shell quoting varies.
The CLI reports installed package versions, local paths and supplied settings.
Run model evaluation on a separately reviewed, representative dataset before
enabling any model or setting thresholds for production.

## Verification levels

| Capability | Interface | Fixture tests | Model loaded | Inference | Quality evaluated |
|---|---|---|---|---|---|
| Cross-encoder | Yes | Existing reranker tests | No | No | No |
| NLI | Yes | Yes | No | No | No |
| Extractive QA | Yes | Yes | No | No | No |
| Glossary and literal rules | Yes | Yes | Not applicable | Not applicable | Synthetic only |

The full local suite passed 151 tests. The fixture tests cover span validation,
abstention, explicit and ambiguous coordination, literal negation, optional
unmatched-subject NLI and metric reproducibility. Existing A10 and hard-gate
regressions remain in the suite.

## Remaining limitations

The planner cannot reliably decompose arbitrary language. Alias glossaries
and literal negation miss paraphrases and can misread context. Model confidence
is uncalibrated, and an extracted span may not answer the question. The A10
budget can still omit relevant pairs. Obtain independent labels, compare
models on held-out domain data, measure false sufficiency and false coverage
on adversarial cases, and calibrate thresholds before closing A09.

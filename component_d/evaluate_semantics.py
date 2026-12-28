"""Reproduce A09 synthetic metrics. Optional models must be local directories."""
from __future__ import annotations

import argparse
import json
import math
import re
import platform
from importlib.metadata import PackageNotFoundError, version
from datetime import date
from itertools import combinations

from .contracts import CandidateChunk
from .semantic_eval_data import ALIASES, COVERAGE, DATASET_VERSION, RANKING, RELATIONS, SUPPORT_PATTERNS
from .stages.evidence_models import QueryAspect, RankedEvidence, SourceRecord, SupportJudgment
from .stages.stage2_reranking import CrossEncoderReranker, GlossaryReranker, lexical_relevance
from .stages.stage4_authority import assess_authority
from .stages.stage5_conflicts import LocalNLI, analyze_evidence, literal_conflict, numeric_conflict
from .stages.stage6_coverage import LocalQASupportVerifier, assess_coverage, plan_coverage

LABELS = ("entailment", "contradiction", "neutral")


def ratio(a, b):
    return a / b if b else 0.0


def ranked(doc, text):
    return RankedEvidence(chunk=CandidateChunk(chunk_id=doc, document_id=doc, document_version="v1", text=text),
                          relevance=1, reranker_score=1, upstream_score=1)


def ranking_metrics(scorer, k=3):
    if type(k) is not int or k <= 0:
        raise ValueError("k must be a positive integer")
    reciprocal, ndcg, recall, precision, accuracy = [], [], [], [], []
    for case in RANKING:
        passages = [p for p, _ in case["passages"]]
        labels = [label for _, label in case["passages"]]
        scores = list(scorer(case["query"], passages))
        if len(scores) != len(labels) or any(isinstance(v, bool) or not isinstance(v, (int, float))
                                             or not math.isfinite(v) for v in scores):
            raise ValueError("Invalid ranking scores")
        order = sorted(range(len(scores)), key=lambda i: -scores[i])
        relevant = [rank for rank, i in enumerate(order, 1) if labels[i] > 0]
        reciprocal.append(1 / relevant[0] if relevant else 0)
        def dcg(values):
            return sum((2**v - 1) / math.log2(i + 2) for i, v in enumerate(values[:k]))
        ndcg.append(ratio(dcg([labels[i] for i in order]), dcg(sorted(labels, reverse=True))))
        recall.append(ratio(sum(labels[i] > 0 for i in order[:k]), sum(v > 0 for v in labels)))
        precision.append(ratio(sum(labels[i] > 0 for i in order[:k]), len(order[:k])))
        pairs = [(i, j) for i, j in combinations(range(len(labels)), 2) if labels[i] != labels[j]]
        accuracy.append(ratio(sum(0.5 if scores[i] == scores[j] else
                                  float((scores[i] > scores[j]) == (labels[i] > labels[j]))
                                  for i, j in pairs), len(pairs)))
    mean = lambda xs: ratio(sum(xs), len(xs))
    return {"MRR": mean(reciprocal), f"NDCG@{k}": mean(ndcg), f"Recall@{k}": mean(recall),
            f"Precision@{k}": mean(precision),
            "pairwise_accuracy": mean(accuracy)}


def relation_metrics(scorer, nli=None, resolver=None):
    matrix = {a: {b: 0 for b in LABELS} for a in LABELS}
    material_correct, temporal_cases = 0, 0
    for case in RELATIONS:
        registry = None
        if case.get("disjoint_periods"):
            registry = {
                ("a", "v1"): SourceRecord(document_id="a", document_version="v1", authority_level="approved",
                                           expires_on=date(2020, 12, 31)),
                ("b", "v1"): SourceRecord(document_id="b", document_version="v1", authority_level="approved",
                                           effective_from=date(2021, 1, 1))}
        report = analyze_evidence([ranked("a", case["a"]), ranked("b", case["b"])],
                                  scorer=scorer, nli=nli, entity_resolver=resolver, registry=registry,
                                  nli_compare_unmatched_subjects=nli is not None)
        matrix[case["label"]][report.comparisons[0].relation] += 1
        if registry:
            temporal_cases += 1
            material_correct += int(bool(report.conflicts) and not report.conflicts[0].material)
    tp = matrix["contradiction"]["contradiction"]
    fp = sum(matrix[a]["contradiction"] for a in LABELS if a != "contradiction")
    fn = sum(matrix["contradiction"][b] for b in LABELS if b != "contradiction")
    precision, recall = ratio(tp, tp + fp), ratio(tp, tp + fn)
    return {"contradiction_precision": precision, "contradiction_recall": recall,
            "contradiction_F1": ratio(2 * precision * recall, precision + recall),
            "confusion_matrix_gold_rows": matrix, "temporal_materiality_accuracy": ratio(material_correct, temporal_cases)}


def old_plan(query):
    parts = [p.strip() for p in re.split(r"[?;]+", query) if p.strip()]
    return tuple(QueryAspect(id=f"q{i}", text=re.sub(r"^optional\s*:\s*", "", p, flags=re.I),
                             mandatory=not bool(re.match(r"^optional\s*:", p, re.I)))
                 for i, p in enumerate(parts, 1))


def fixture_support(aspect, chunk):
    pattern = SUPPORT_PATTERNS.get(aspect.text.casefold().strip(" ?"))
    match = re.search(pattern, chunk.text) if pattern else None
    return (SupportJudgment(status="supported", confidence=1, quote=match.group())
            if match else SupportJudgment(status="unknown", confidence=0))


def coverage_metrics(planner, verifier):
    tp = fp = fn = tn = false_suff = predicted_suff = 0
    for case in COVERAGE:
        aspects = planner(case["query"])
        evidence = assess_authority([ranked("a", case["text"])])
        coverage = assess_coverage(aspects, evidence, verifier=verifier)
        normalize = lambda s: s.casefold().strip(" ?")
        gold = {normalize(r["text"]): r["supported"] for r in case["requirements"]}
        predicted = {normalize(a.text) for a in aspects if a.id in coverage.covered}
        truth = {k for k, v in gold.items() if v}
        tp += len(predicted & truth)
        fp += len(predicted - truth)
        fn += len(truth - predicted)
        tn += sum(not v and k not in predicted for k, v in gold.items())
        mandatory = [a for a in aspects if a.mandatory]
        sufficient = bool(mandatory) and all(a.id in coverage.covered for a in mandatory)
        gold_suff = all(r["supported"] for r in case["requirements"] if r["mandatory"])
        predicted_suff += int(sufficient)
        false_suff += int(sufficient and not gold_suff)
    return {"requirement_precision": ratio(tp, tp + fp), "requirement_recall": ratio(tp, tp + fn),
            "coverage_accuracy": ratio(tp + tn, tp + tn + fp + fn),
            "false_sufficiency_rate": ratio(false_suff, predicted_suff),
            "false_coverage_rate": ratio(fp, tp + fp), "counts": {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
                "false_sufficient": false_suff, "predicted_sufficient": predicted_suff}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cross-encoder", help="Local single-logit cross-encoder directory")
    parser.add_argument("--nli", help="Local three-label NLI directory")
    parser.add_argument("--nli-labels", help="Explicit JSON mapping of entailment, contradiction, neutral to indices")
    parser.add_argument("--qa", help="Local extractive QA model directory with no-answer support")
    parser.add_argument("--qa-threshold", type=float, help="Explicit QA answer score threshold")
    args = parser.parse_args()
    if bool(args.nli) != bool(args.nli_labels) or bool(args.qa) != (args.qa_threshold is not None):
        parser.error("--nli requires --nli-labels and --qa requires --qa-threshold")
    baseline = {"ranking": ranking_metrics(lambda q, ps: [lexical_relevance(q, p) for p in ps]),
                "relations": relation_metrics(numeric_conflict),
                "coverage": coverage_metrics(old_plan, fixture_support)}
    glossary = GlossaryReranker(ALIASES)
    improved = {"ranking_glossary": ranking_metrics(glossary.score_batch),
                "relations_literal": relation_metrics(literal_conflict),
                "coverage_planner_with_fixture_verifier": coverage_metrics(plan_coverage, fixture_support)}
    models = {}
    if args.cross_encoder:
        models["ranking"] = ranking_metrics(CrossEncoderReranker(args.cross_encoder).score_batch)
    if args.nli:
        models["relations"] = relation_metrics(literal_conflict, LocalNLI(args.nli, json.loads(args.nli_labels)))
    if args.qa:
        models["coverage"] = coverage_metrics(plan_coverage, LocalQASupportVerifier(args.qa, threshold=args.qa_threshold))
    def installed(name):
        try:
            return version(name)
        except PackageNotFoundError:
            return None

    print(json.dumps({"dataset": DATASET_VERSION, "environment": {
        "python": platform.python_version(), "torch": installed("torch"),
        "transformers": installed("transformers"), "sentence-transformers": installed("sentence-transformers")},
        "model_configuration": {"cross_encoder": args.cross_encoder, "nli": args.nli,
                                "nli_labels": args.nli_labels, "qa": args.qa,
                                "qa_threshold": args.qa_threshold},
        "baseline": baseline, "rules_and_fixtures": improved,
                      "local_model_results": models or "not executed"}, indent=2))


if __name__ == "__main__":
    main()

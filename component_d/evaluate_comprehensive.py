"""Run the fixed synthetic evaluation with python -m component_d.evaluate_comprehensive."""
from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping
from dataclasses import fields, replace
from datetime import date
from pathlib import Path

from .config import ComponentDConfig
from .contracts import CandidateChunk, EvidenceInput, EvidencePackage
from .evaluation_cases import CASES, DATASET_ID, GATE_LABELS
from .pipeline import assess
from .stages.evidence_models import QueryAspect, RankedEvidence, SourceRecord, SupportJudgment
from .stages.stage1_validation import validate_candidates
from .stages.stage2_reranking import rerank
from .stages.stage3_selection import select_evidence_with_report
from .stages.stage4_authority import assess_authority
from .stages.stage5_conflicts import analyze_evidence
from .stages.stage6_coverage import assess_coverage
from .stages.stage6_coverage import plan_coverage
from .stages.stage7_context import count_tokens, pack_context


def ratio(a, b):
    return a / b if b else None


def ranking(order, relevant, k=3):
    labels = [int(id in relevant) for id in order]
    hits, precision_sum = 0, 0.0
    for i, label in enumerate(labels, 1):
        hits += label
        if label:
            precision_sum += hits / i
    dcg = lambda xs: sum(v / math.log2(i + 2) for i, v in enumerate(xs[:k]))
    ideal = dcg([1] * len(relevant))
    return {"MRR": next((1 / i for i, v in enumerate(labels, 1) if v), 0),
            "MAP": precision_sum / len(relevant) if relevant else 0,
            "NDCG@3": dcg(labels) / ideal if ideal else 0,
            "Precision@3": sum(labels[:k]) / min(k, len(labels)) if labels else 0,
            "Recall@3": sum(labels[:k]) / len(relevant) if relevant else 0}


def run_case(case, config):
    docs = [{k: v for k, v in d.items() if not k.startswith("_")} for d in case["docs"]]
    registry = {}
    for d in case["docs"]:
        if "document_id" in d and d.get("_registered", True):
            def parsed(key):
                return date.fromisoformat(d[key]) if d.get(key) else None
            registry[(d["document_id"], d["document_version"])] = SourceRecord(
                document_id=d["document_id"], document_version=d["document_version"], authority_level="approved",
                effective_from=parsed("_effective"), expires_on=parsed("_expires"),
                chunk_fingerprints={d["chunk_id"]: d["_hash"]} if d.get("_hash") else {})
    aspects = tuple(QueryAspect(id=f"q{i}", text=text,
                    dependencies=("q1",) if case["id"] == "multihop_missing" and i == 2 else ())
                    for i, text in enumerate(case["requirements"], 1))
    def verify(a, c):
        if c.chunk_id in case["support"].get(a.id, ()):
            return SupportJudgment(status="supported", confidence=1, quote=c.text)
        return SupportJudgment(status="unknown", confidence=0)
    validation = validate_candidates(docs, config)
    ranked = rerank(case["query"], validation.accepted, config, apply_adaptive=False)
    selection = select_evidence_with_report(ranked, config, aspects=aspects, source_registry=registry)
    authority = assess_authority(selection.selected, config, registry=registry, as_of=date(2024, 1, 1),
                                 temporal_mode="current" if case["current"] else "unspecified")
    conflicts = analyze_evidence(ranked, config, registry=registry)
    coverage = assess_coverage(aspects, authority, report=conflicts, verifier=verify, config=config)
    context = pack_context(authority, config, query=case["query"], coverage=coverage, report=conflicts)
    result = assess(EvidenceInput(request_id=case["id"], original_query=case["query"]), config,
        raw_candidates=docs, query_requirements=aspects, support_verifier=verify, source_registry=registry,
        as_of=date(2024, 1, 1), temporal_mode="current" if case["current"] else "unspecified")
    EvidencePackage.model_validate(result.model_dump())
    valid_gold = set(case["valid_ids"])
    valid_pred = {c.chunk.chunk_id for c in validation.accepted}
    all_ids = {d["chunk_id"] for d in docs}
    relevant = {id for ids in case["support"].values() for id in ids}
    selected_ids = {e.ranked.chunk.chunk_id for e in authority}
    predicted_pairs = {(c.requirement_id, c.chunk_id) for c in coverage.matrix if c.status == "supported"}
    gold_pairs = {(q, id) for q, ids in case["support"].items() for id in ids}
    delivered = {(c.document_id, c.document_version, c.chunk_id) for c in result.citations}
    supported_delivered = {c["requirement_id"] for c in result.coverage_summary.get("matrix", ())
                           if c["status"] == "supported" and c["quote"] and
                           c["quote"] in result.packed_context}
    mandatory = {a.id for a in aspects}
    planned = {a.text.casefold().strip(" ?") for a in plan_coverage(case["query"])}
    gold_requirements = {s.casefold().strip(" ?") for s in case["requirements"]}
    authority_correct = sum(
        (e.registry_status == "registered") == ((e.ranked.chunk.document_id, e.ranked.chunk.document_version) in registry)
        for e in authority)
    temporal_correct = 0
    for e in authority:
        c = e.ranked.chunk
        record = registry.get((c.document_id, c.document_version))
        expected = ("unknown" if record is None else "expired" if record.expires_on and record.expires_on < date(2024, 1, 1)
                    else "current" if record.effective_from and record.effective_from <= date(2024, 1, 1) else "unknown")
        temporal_correct += e.recency == expected
    return {
        "id": case["id"], "validation": {"tp": len(valid_pred & valid_gold),
            "fp": len(valid_pred - valid_gold), "fn": len(valid_gold - valid_pred),
            "tn": len(all_ids - valid_gold - valid_pred),
            "duplicate_count_correct": len(validation.exact_duplicates) == case["duplicates"]},
        "ranking_original": ranking(list(dict.fromkeys(d["chunk_id"] for d in docs
                                                       if d["chunk_id"] in valid_pred)), relevant),
        "ranking_reranked": ranking([e.chunk.chunk_id for e in ranked], relevant),
        "selection": {"relevant_retained": len(selected_ids & relevant), "relevant_total": len(relevant),
            "mandatory_retained": sum(bool(set(ids) & selected_ids) for ids in case["support"].values()),
            "mandatory_total": len(case["support"]), "documents": len({e.ranked.chunk.document_id for e in authority}),
            "versions": len({(e.ranked.chunk.document_id, e.ranked.chunk.document_version) for e in authority}),
            "input_count": len(ranked), "selected_count": len(authority),
            "selected_tokens": selection.estimated_tokens},
        "authority": {"registered": sum(e.registry_status == "registered" for e in authority),
            "unregistered": sum(e.registry_status == "unregistered" for e in authority),
            "expired": sum(e.recency == "expired" for e in authority),
            "provenance_correct": authority_correct, "temporal_correct": temporal_correct,
            "fingerprint_matches": sum(e.content_verification == "matched" for e in authority),
            "fingerprint_mismatches": sum(e.content_verification == "mismatch" for e in authority),
            "assessed": len(authority)},
        "conflict": {"expected": case["conflicts"], "predicted": bool(conflicts.conflicts),
                     "skipped": conflicts.comparisons_skipped,
                     "temporal_nonmaterial": sum(not c.material for c in conflicts.conflicts)},
        "coverage": {"mapping_tp": len(predicted_pairs & gold_pairs),
            "mapping_fp": len(predicted_pairs - gold_pairs), "mapping_fn": len(gold_pairs - predicted_pairs),
            "mandatory_gold": len(mandatory), "mandatory_covered": len(mandatory & set(coverage.covered)),
            "unresolved": len(coverage.missing), "skipped": coverage.pairs_skipped,
            "extraction_tp": len(planned & gold_requirements), "extraction_fp": len(planned - gold_requirements),
            "extraction_fn": len(gold_requirements - planned)},
        "context": {"budget_ok": count_tokens(context.text) <= context.token_usage["budget"],
            "citations": len(delivered), "citation_count": len(result.citations),
            "mandatory_delivered": len(mandatory & supported_delivered),
            "source_spans_preserved": all(s in next(e.ranked.chunk.text for e in authority
                if e.ranked.chunk.chunk_id == i.citation.chunk_id) for i in context.items for s in i.source_spans),
            "compressed": sum(i.truncated for i in context.items), "excluded": len(context.exclusions)},
        "expected_sufficient": case["sufficient"],
        "actual_status": result.evidence_status.value if result.evidence_status else "processing_error",
        "decision_reasons": result.decision_details.get("hard_gate_failures", []),
        "gate_labels_match": ((set(GATE_LABELS[case["id"]]) <= set(result.decision_details.get("hard_gate_failures", ()))
                               if GATE_LABELS[case["id"]] else not result.decision_details.get("hard_gate_failures"))
                              if case["id"] in GATE_LABELS else None),
        "schema_valid": True,
    }


def evaluate():
    config = ComponentDConfig()
    rows = [run_case(case, config) for case in CASES]
    n = len(rows)
    total = lambda section, field: sum(r[section][field] for r in rows)
    tp, fp, fn, tn = (total("validation", k) for k in ("tp", "fp", "fn", "tn"))
    ctp = sum(r["conflict"]["expected"] and r["conflict"]["predicted"] for r in rows)
    cfp = sum(not r["conflict"]["expected"] and r["conflict"]["predicted"] for r in rows)
    cfn = sum(r["conflict"]["expected"] and not r["conflict"]["predicted"] for r in rows)
    false_sufficient = [r["id"] for r in rows if r["actual_status"] == "sufficient" and not r["expected_sufficient"]]
    false_insufficient = [r["id"] for r in rows if r["actual_status"] != "sufficient" and r["expected_sufficient"]]
    configuration = {f.name: dict(v) if isinstance(v := getattr(config, f.name), Mapping) else v
                     for f in fields(config)}
    negative = sum(not r["conflict"]["expected"] for r in rows)
    return {"dataset": DATASET_ID, "provenance": "hand-authored synthetic; not independently reviewed",
        "configuration": configuration, "evaluation_options": {
            "support": "fixture lookup", "registry": "synthetic fixture", "as_of": "2024-01-01"},
        "cases": n, "stage1": {"false_acceptance_rate": ratio(fp, fp + tn),
            "false_rejection_rate": ratio(fn, tp + fn), "counts": [tp, fp, fn, tn],
            "duplicate_count_accuracy": sum(r["validation"]["duplicate_count_correct"] for r in rows) / n},
        "stage2": {key: {metric: sum(r[key][metric] for r in rows) / n for metric in rows[0][key]}
                   for key in ("ranking_original", "ranking_reranked")},
        "stage3": {"evidence_recall": ratio(total("selection", "relevant_retained"), total("selection", "relevant_total")),
            "selected_fraction": ratio(total("selection", "selected_count"), total("selection", "input_count")),
            "mandatory_retention": ratio(total("selection", "mandatory_retained"), total("selection", "mandatory_total"))},
        "stage4": {**{k: total("authority", k) for k in ("registered", "unregistered", "expired", "assessed",
                                                         "fingerprint_matches", "fingerprint_mismatches")},
            "provenance_accuracy": ratio(total("authority", "provenance_correct"), total("authority", "assessed")),
            "temporal_accuracy": ratio(total("authority", "temporal_correct"), total("authority", "assessed"))},
        "stage5": {"precision": ratio(ctp, ctp + cfp), "recall": ratio(ctp, ctp + cfn),
            "F1": ratio(2 * ctp, 2 * ctp + cfp + cfn), "false_positives": cfp, "false_negatives": cfn,
            "false_positive_rate": ratio(cfp, negative), "false_negative_rate": ratio(cfn, ctp + cfn),
            "labelled_subsets": {r["id"]: {"correct": r["conflict"]["expected"] == r["conflict"]["predicted"],
                "cases": 1} for r in rows if r["id"] in ("numeric_conflict", "conditional_conflict", "temporal")}},
        "stage6": {"mapping_precision": ratio(total("coverage", "mapping_tp"),
                    total("coverage", "mapping_tp") + total("coverage", "mapping_fp")),
            "mapping_recall": ratio(total("coverage", "mapping_tp"),
                    total("coverage", "mapping_tp") + total("coverage", "mapping_fn")),
            "mandatory_coverage": ratio(total("coverage", "mandatory_covered"), total("coverage", "mandatory_gold")),
            "requirement_extraction_recall": ratio(total("coverage", "extraction_tp"),
                total("coverage", "extraction_tp") + total("coverage", "extraction_fn"))},
        "stage7": {"budget_accuracy": sum(r["context"]["budget_ok"] for r in rows) / n,
            "source_span_preservation": sum(r["context"]["source_spans_preserved"] for r in rows) / n,
            "compression_probe": compression_probe(),
            "citations": total("context", "citations"), "citation_count": total("context", "citation_count"),
            "mandatory_delivered": total("context", "mandatory_delivered")},
        "stage8": {"binary_accuracy": (n - len(false_sufficient) - len(false_insufficient)) / n,
            "false_sufficient_cases": false_sufficient, "false_insufficient_cases": false_insufficient,
            "gate_label_accuracy": ratio(sum(r["gate_labels_match"] is True for r in rows),
                sum(r["gate_labels_match"] is not None for r in rows)),
            "schema_valid": sum(r["schema_valid"] for r in rows)}, "case_results": rows}


def compression_probe():
    """Surface fidelity probe, not a human judgment of semantic fidelity."""
    text = ("Background information applies to the policy. "
            "Employees receive 20 days of leave unless a different agreement applies.")
    evidence = assess_authority([RankedEvidence(chunk=CandidateChunk(chunk_id="probe", document_id="probe",
        text=text), relevance=1, reranker_score=1, upstream_score=1)])
    config = replace(ComponentDConfig(), max_context_tokens=24, reserved_tokens_for_instructions=0,
                     reserved_tokens_for_generation=0)
    small = pack_context(evidence, config, query="leave")
    large = pack_context(evidence, replace(config, max_context_tokens=100), query="leave")
    return {"cases": 1, "uncompressed_tokens": large.token_usage["context"],
            "constrained_tokens": small.token_usage["context"],
            "protected_sentence_retained": "Employees receive 20 days of leave unless a different agreement applies." in small.text,
            "compression_used": any(i.truncated for i in small.items)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = json.dumps(evaluate(), indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    else:
        print(output, end="")


if __name__ == "__main__":
    main()

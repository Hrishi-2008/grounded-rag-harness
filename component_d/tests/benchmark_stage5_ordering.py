"""Synthetic A10 benchmark. Run with python -m component_d.tests.benchmark_stage5_ordering."""
from dataclasses import replace
from itertools import combinations, islice

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk
from component_d.stages.evidence_models import RankedEvidence
from component_d.stages.stage5_conflicts import analyze_evidence, extract_claims, numeric_conflict


def pool():
    def item(doc, text):
        chunk = CandidateChunk(chunk_id=doc, document_id=doc, document_version="v1", text=text)
        return RankedEvidence(chunk=chunk, relevance=1, reranker_score=1, upstream_score=1)

    subjects = [f"PolicyGroup{i}" for i in range(6)]
    early = " ".join([f"UnrelatedGroup{i} receives 5 days." for i in range(12)] +
                     [f"{subject} receives 10 days." for subject in subjects])
    return [item("early", early)] + [item(f"later{i}", f"{s} receives 12 days.")
                                    for i, s in enumerate(subjects)]


def benchmark(budgets=(1, 3, 6, 12)):
    results = []
    candidates = pool()
    for budget in budgets:
        config = replace(ComponentDConfig(), max_claim_comparisons=budget)
        claims, _ = extract_claims(candidates, config)
        old = list(islice(combinations(claims, 2), budget))
        old_found = sum(numeric_conflict(a.text, b.text) >= config.nli_confidence_threshold for a, b in old)
        report = analyze_evidence(candidates, config)
        results.append((budget, old_found, len(report.conflicts), 6, len(report.comparisons)))
    return results


if __name__ == "__main__":
    print("budget old_found new_found labeled_total comparisons")
    for row in benchmark():
        print(*row)

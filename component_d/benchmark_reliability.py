"""Local synthetic reliability benchmark. No model or external service is used."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from statistics import mean, median, stdev
from time import perf_counter
import json
import math
import tracemalloc

from .config import ComponentDConfig
from .contracts import CandidateChunk, EvidenceInput
from .optimization import ExecutionControl
from .pipeline import assess
from .stages.evidence_models import SupportJudgment


def run(count, samples=30, workers=1):
    request = EvidenceInput(request_id="bench", original_query="employee leave", candidates=tuple(
        CandidateChunk(chunk_id=str(i), document_id=f"d{i}", text=f"Employees receive {i + 10} days of leave.")
        for i in range(count)))
    config = replace(ComponentDConfig(), require_registered_sources=False)
    def once(_):
        start = perf_counter()
        result = assess(request, config, execution_control=ExecutionControl(timeout_seconds=30),
                        support_verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote=c.text))
        assert result.processing_status.value == "ok"
        return perf_counter() - start, result.decision_details["execution_metrics"], result.token_usage.get("context", 0)
    start = perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(once, range(samples)))
    elapsed = perf_counter() - start
    tracemalloc.start()
    once(0)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    times = sorted(t for t, _, _ in results)
    stages = {key: round(median(m[key]["stage_seconds"] for _, m, _ in results
                                 if key in m and "stage_seconds" in m[key]), 6)
              for key in results[0][1] if "stage_seconds" in results[0][1][key]}
    return {"candidates": count, "samples": samples, "workers": workers,
            "median_seconds": round(median(times), 6),
            "mean_seconds": round(mean(times), 6),
            "stdev_seconds": round(stdev(times), 6) if samples > 1 else None,
            "mean_context_tokens": round(mean(tokens for _, _, tokens in results), 2),
            "p95_seconds": round(times[math.ceil(.95 * samples) - 1], 6),
            "throughput_per_second": round(samples / elapsed, 2),
            "single_run_peak_mib": round(peak / 1048576, 3), "stage_medians": stages}


if __name__ == "__main__":
    for count, workers in ((1, 1), (20, 1), (100, 1), (20, 4)):
        print(json.dumps(run(count, workers=workers)))

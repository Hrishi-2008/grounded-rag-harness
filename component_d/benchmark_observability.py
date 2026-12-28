"""Synthetic pipeline timing benchmark. No external model is used."""
from dataclasses import replace
from statistics import median
from time import perf_counter
import json
import math
import tracemalloc

from .config import ComponentDConfig
from .contracts import CandidateChunk, EvidenceInput
from .pipeline import assess
from .stages.evidence_models import SupportJudgment


def run_case(count, enabled, samples=40):
    request = EvidenceInput(request_id="benchmark", original_query="employees leave", candidates=tuple(
        CandidateChunk(chunk_id=str(i), document_id=f"d{i}", text=f"Employees receive {i + 10} days of leave.")
        for i in range(count)))
    config = replace(ComponentDConfig(), enable_observability=enabled, require_registered_sources=False)
    def support(a, c):
        return SupportJudgment(status="supported", confidence=1, quote=c.text)
    times = []
    tracemalloc.start()
    for _ in range(samples):
        started = perf_counter()
        result = assess(request, config, support_verifier=support, trace_sink=lambda _: None)
        times.append(perf_counter() - started)
        assert result.processing_status.value == "ok"
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {"candidates": count, "observability": enabled, "samples": samples,
            "median_seconds": round(median(times), 6),
            "p95_seconds": round(sorted(times)[math.ceil(.95 * samples) - 1], 6),
            "throughput_per_second": round(samples / sum(times), 2),
            "peak_mib": round(peak / 1048576, 3)}


if __name__ == "__main__":
    for count in (1, 20):
        for enabled in (False, True):
            print(json.dumps(run_case(count, enabled)))

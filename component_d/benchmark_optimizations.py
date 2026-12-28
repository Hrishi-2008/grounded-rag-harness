"""Synthetic runtime benchmark. Run with python -m component_d.benchmark_optimizations."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from time import perf_counter, sleep
import tracemalloc

from .config import ComponentDConfig
from .optimization import OptimizationRuntime, TransientProviderError


def run_case(*, cache, parallel, repeated):
    runtime = OptimizationRuntime(replace(ComponentDConfig(), enable_cache=cache, max_parallel_workers=4))
    keys = [i % 4 if repeated else i for i in range(24)]
    def operation(key):
        def provider():
            sleep(.005)
            return key * 2
        return runtime.call("synthetic", provider, cache_key=("v1", key))
    tracemalloc.start()
    started = perf_counter()
    if parallel:
        with ThreadPoolExecutor(max_workers=4) as executor:
            values = list(executor.map(operation, keys))
    else:
        values = [operation(key) for key in keys]
    elapsed = perf_counter() - started
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert values == [key * 2 for key in keys]
    return {"cache": cache, "parallel": parallel, "repeated": repeated,
            "seconds": round(elapsed, 4), "peak_mib": round(peak / 1048576, 3),
            "metrics": runtime.metrics()}


if __name__ == "__main__":
    import json
    for repeated in (False, True):
        for parallel in (False, True):
            for cache in (False, True):
                print(json.dumps(run_case(cache=cache, parallel=parallel, repeated=repeated)))

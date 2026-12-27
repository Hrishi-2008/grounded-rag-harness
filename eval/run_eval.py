"""Retrieval eval: Recall@5, Recall@20 and MRR for vector_search and keyword_search, for several
child chunk sizes (docs/component_b.md section 13). The default chunk size is never changed.

    python eval/run_eval.py                      # starts a throw-away Postgres (Docker)
    python eval/run_eval.py --dsn postgresql://...   # use an existing, migrated database
    python eval/run_eval.py --sizes 256          # one size only
    python eval/run_eval.py --fake-model         # deterministic fake vectors (no download; the
                                                 # vector numbers are then meaningless)
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eval import harness  # noqa: E402


def start_postgres():
    try:
        from testcontainers.community.postgres import PostgresContainer
    except ImportError:
        from testcontainers.postgres import PostgresContainer
    import psycopg

    from component_b.store import migrate

    container = PostgresContainer(
        "paradedb/paradedb:0.28.4-pg17", username="postgres", password="pw", dbname="b_eval"
    )
    container.start()
    dsn = (
        f"postgresql://postgres:pw@{container.get_container_host_ip()}"
        f":{container.get_exposed_port(5432)}/b_eval"
    )
    deadline = time.time() + 90
    while True:
        try:
            psycopg.connect(dsn, connect_timeout=3).close()
            break
        except psycopg.OperationalError:
            if time.time() > deadline:
                raise
            time.sleep(1)
    migrate(dsn)
    return container, dsn


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--dsn", help="migrated database to use (default: start a container)")
    ap.add_argument("--sizes", type=int, nargs="+", default=[128, 256, 384])
    ap.add_argument("--fake-model", action="store_true")
    ap.add_argument("--out", default=str(Path(__file__).parent / "results" / "chunk_size.json"))
    args = ap.parse_args(argv)

    from component_b import facade
    from component_b.embedder import InMemoryEmbeddingCache, embed_query, get_model
    from tests.component_b.helpers import FakeModel

    model = FakeModel() if args.fake_model else get_model()
    questions = harness.load_golden()
    container = None
    dsn = args.dsn
    if dsn is None:
        container, dsn = start_postgres()
    try:
        facade.configure(dsn)
        cache = InMemoryEmbeddingCache()
        rows, raw = [], {}
        for size in args.sizes:
            with harness.chunk_size(size):
                n = harness.build_index(dsn, model, cache)
            metrics = harness.evaluate(
                questions, lambda text: embed_query(text, model=model), request_prefix=f"eval{size}"
            )
            default = " (default)" if size == 256 else ""
            rows.append((f"{size} tokens{default}", n, metrics))
            raw[str(size)] = {
                "chunks": n,
                **{
                    k: {"recall@5": m.recall5, "recall@20": m.recall20, "mrr": m.mrr}
                    for k, m in metrics.items()
                },
            }
        print(
            harness.format_table(
                rows,
                f"Retrieval eval: {len(questions)} questions, k=20, model="
                f"{'fake' if args.fake_model else 'bge-small-en-v1.5'}",
            )
        )
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
        print(f"\nwritten: {out}")
        return 0
    finally:
        facade.configure(None)
        if container is not None:
            container.stop()


if __name__ == "__main__":
    raise SystemExit(main())

"""Re-embedding dry run (docs/component_b.md 9.5, blue-green model upgrade).

    python scripts/reembed.py --model BAAI/bge-base-en-v1.5 [--revision <sha>] [--dsn ...]
    python scripts/reembed.py --model ... --apply      # flip only if the eval says it is not worse
    python scripts/reembed.py --rollback               # go back to the built-in embedding

What it does, in order:
 1. Backfills `chunks.embedding_next` for every non-deleted chunk with the new model, in a
    background thread. The current model keeps serving searches the whole time.
 2. Builds the HNSW index on `embedding_next`.
 3. Runs the golden eval (eval/golden.jsonl) twice through the facade: the current embedding and
    the new one (`facade.active.serving`, nothing is switched), and prints both.
 4. Only with --apply, and only if the new model is not worse (Recall@5 and MRR for vector search)
    and nothing is missing: writes index_config['active_embedding']. Facades pick it up within
    a few seconds and `facade.embed_query` switches to the new model at the same moment.

Without --apply nothing the facade reads is changed: the dry run only fills the next column.
Known limits: documents ingested after the flip still write the current model's vector (re-run
this script as a catch-up, or pause ingestion for the switch); `embedding_next` is vector(768).
"""

import argparse
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg.types.json import Jsonb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from component_b import facade  # noqa: E402
from component_b.embedder import PREFIX_SCHEME, EmbeddingModel, embed_query  # noqa: E402
from component_b.embedder.embedder import l2_normalize  # noqa: E402
from component_b.facade.active import COLUMN_NEXT, ActiveEmbedding, serving  # noqa: E402
from component_b.store.db import default_dsn  # noqa: E402

NEXT_DIM = 768
NEXT_INDEX = "chunks_embedding_next_hnsw"
BATCH = 32


def version_for(model: str, revision: str) -> str:
    return f"{model}@{revision}|norm=l2|prefix={PREFIX_SCHEME}"


def next_active(model: str, revision: str, dim: int = NEXT_DIM) -> ActiveEmbedding:
    return ActiveEmbedding(version_for(model, revision), model, revision, dim, COLUMN_NEXT)


def missing_count(dsn: str, version: str) -> int:
    with psycopg.connect(dsn) as conn:
        return conn.execute(
            "SELECT count(*) FROM chunks WHERE status <> 'DELETED' "
            "AND embedding_next_version IS DISTINCT FROM %s",
            (version,),
        ).fetchone()[0]


class Backfill(threading.Thread):
    """Embeds `context_header + "\\n" + text` of every chunk that lacks a vector for `version`."""

    def __init__(
        self,
        dsn: str,
        model: EmbeddingModel,
        version: str,
        batch: int = BATCH,
        on_progress: Callable[[int, int], None] | None = None,
    ):
        super().__init__(name="reembed-backfill", daemon=True)
        self.dsn, self.model, self.version, self.batch = dsn, model, version, batch
        self.on_progress = on_progress
        self.done_count = 0
        self.total = missing_count(dsn, version)
        self.error: BaseException | None = None
        self.stop_event = threading.Event()

    def run(self) -> None:
        try:
            with psycopg.connect(self.dsn, autocommit=True) as conn:
                register_vector(conn)
                while not self.stop_event.is_set():
                    rows = conn.execute(
                        "SELECT chunk_id, context_header, text FROM chunks "
                        "WHERE status <> 'DELETED' AND embedding_next_version IS DISTINCT FROM %s "
                        "ORDER BY chunk_id LIMIT %s",
                        (self.version, self.batch),
                    ).fetchall()
                    if not rows:
                        return
                    vectors = l2_normalize(
                        self.model.encode([f"{h}\n{t}" for _, h, t in rows])  # no passage prefix
                    )
                    with conn.transaction():
                        for (chunk_id, _, _), vec in zip(rows, vectors, strict=True):
                            conn.execute(
                                "UPDATE chunks SET embedding_next = %s, "
                                "embedding_next_version = %s WHERE chunk_id = %s",
                                (Vector([float(x) for x in vec]), self.version, chunk_id),
                            )
                    self.done_count += len(rows)
                    if self.on_progress:
                        self.on_progress(self.done_count, self.total)
        except BaseException as exc:  # noqa: BLE001 - reported by the caller
            self.error = exc


def build_next_index(dsn: str) -> None:
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS {NEXT_INDEX} ON chunks "
            "USING hnsw (embedding_next vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
        )


def set_pending(dsn: str, active: ActiveEmbedding | None) -> None:
    """While a backfill runs, ingestion writes the new vector too (`write_targets`), so a
    document ingested during the backfill is not missing from the new index. None clears it."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        if active is None:
            conn.execute("DELETE FROM index_config WHERE key = 'pending_embedding'")
            return
        conn.execute(
            "INSERT INTO index_config (key, value) VALUES ('pending_embedding', %s) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
            (Jsonb(_value(active)),),
        )


def _value(active: ActiveEmbedding) -> dict:
    return {
        "version": active.version,
        "model": active.model,
        "revision": active.revision,
        "dim": active.dim,
        "column": active.column,
    }


def set_active(dsn: str, active: ActiveEmbedding) -> None:
    value = {
        "version": active.version,
        "model": active.model,
        "revision": active.revision,
        "dim": active.dim,
        "column": active.column,
    }
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO index_config (key, value) VALUES ('active_embedding', %s) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
            (Jsonb(value),),
        )


def rollback(dsn: str, *, force: bool = False) -> None:
    """Back to the built-in embedding. Refuses when chunks ingested since the switch have no
    built-in vector (they would vanish from search); --force overrides."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        if not force:
            n = conn.execute(
                "SELECT count(*) FROM chunks WHERE status <> 'DELETED' AND embedding IS NULL"
            ).fetchone()[0]
            if n:
                raise SystemExit(
                    f"refusing to roll back: {n} chunks have no built-in vector (ingested after "
                    "the switch). Backfill them first or pass --force."
                )
        conn.execute("DELETE FROM index_config WHERE key = 'active_embedding'")


def decide(base, nxt, *, min_gain: float = 0.0) -> tuple[bool, str]:
    """The new model must not be worse for vector search: Recall@5 and MRR >= current."""
    b, n = base["vector"], nxt["vector"]
    ok = n.recall5 >= b.recall5 - 1e-9 and n.mrr >= b.mrr + min_gain - 1e-9
    verdict = f"vector R@5 {b.recall5:.3f} -> {n.recall5:.3f}, MRR {b.mrr:.3f} -> {n.mrr:.3f}: " + (
        "not worse" if ok else "WORSE"
    )
    return ok, verdict


def run(
    dsn: str,
    model_name: str,
    revision: str,
    *,
    next_model: EmbeddingModel,
    current_model: EmbeddingModel | None = None,
    apply: bool = False,
    dim: int = NEXT_DIM,
    with_eval_corpus: bool = False,
    log: Callable[[str], None] = print,
    batch: int = BATCH,
) -> dict:
    """The whole dry run. Returns {"applied": bool, "missing": int, "verdict": str, ...}."""
    from eval import harness

    active = next_active(model_name, revision, dim)
    facade.configure(dsn)
    try:
        if with_eval_corpus:
            from component_b.embedder import InMemoryEmbeddingCache

            n = harness.build_index(dsn, current_model, InMemoryEmbeddingCache())
            log(f"ingested the eval corpus: {n} chunks")

        log(f"next embedding: {active.version} ({dim} dims)")
        set_pending(dsn, active)  # ingestion now writes both versions
        job = Backfill(
            dsn,
            next_model,
            active.version,
            batch,
            on_progress=lambda d, t: log(f"  backfill {d}/{t}"),
        )
        job.start()  # background: searches keep using the current model meanwhile
        job.join()
        if job.error:
            raise job.error
        build_next_index(dsn)
        missing = missing_count(dsn, active.version)
        log(f"backfilled {job.done_count} chunks, missing now: {missing}")

        questions = harness.load_golden()
        base = harness.evaluate(
            questions,
            lambda t: (
                embed_query(t, model=current_model) if current_model else facade.embed_query(t)
            ),
            request_prefix="reembed-current",
        )
        with serving(active):
            nxt = harness.evaluate(
                questions,
                lambda t: embed_query(t, model=next_model, dimension=dim),
                request_prefix="reembed-next",
            )
        ok, verdict = decide(base, nxt)
        log(
            harness.format_table(
                [("current", 0, base), (model_name.split("/")[-1], 0, nxt)],
                f"Golden eval ({len(questions)} questions)",
            )
        )
        log(verdict)
        applied = False
        if apply and missing == 0 and ok:
            set_active(dsn, active)
            applied = True
            log(f"APPLIED: active_embedding_version is now {active.version}")
        elif apply:
            log("NOT applied: " + ("chunks are missing a vector" if missing else "eval is worse"))
        else:
            log("dry run: nothing switched (pass --apply to switch)")
        return {"applied": applied, "missing": missing, "ok": ok, "verdict": verdict,
                "baseline": base, "next": nxt}  # fmt: skip
    finally:
        set_pending(dsn, None)
        facade.configure(None)


def resolve_revision(model: str, revision: str | None) -> str:
    if revision:
        return revision
    from huggingface_hub import model_info

    return model_info(model).sha


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--model", default="BAAI/bge-base-en-v1.5")
    ap.add_argument("--revision", help="model commit; default: the model repo's current commit")
    ap.add_argument("--dsn", default=None, help="default: B_DATABASE_URL or the compose database")
    ap.add_argument("--apply", action="store_true", help="switch active_embedding_version")
    ap.add_argument("--rollback", action="store_true", help="switch back to the built-in model")
    ap.add_argument("--force", action="store_true", help="with --rollback: skip the safety check")
    ap.add_argument(
        "--with-eval-corpus",
        action="store_true",
        help="first empty the index and ingest the eval corpus (scratch databases only)",
    )
    args = ap.parse_args(argv)
    dsn = args.dsn or default_dsn()
    if args.rollback:
        rollback(dsn, force=args.force)
        print("active_embedding_version is back to the built-in model")
        return 0

    from component_b.embedder import get_model
    from component_b.embedder.model import SentenceTransformerModel

    revision = resolve_revision(args.model, args.revision)
    t0 = time.time()
    result = run(
        dsn,
        args.model,
        revision,
        next_model=SentenceTransformerModel(args.model, revision),
        current_model=get_model(),
        apply=args.apply,
        with_eval_corpus=args.with_eval_corpus,
    )
    print(f"({time.time() - t0:.0f}s)")
    return 0 if (result["ok"] or not args.apply) else 2


if __name__ == "__main__":
    raise SystemExit(main())

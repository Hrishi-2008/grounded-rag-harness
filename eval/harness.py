"""Retrieval eval harness (docs/component_b.md section 13, "Retrieval quality eval").

A question is answered by a chunk whose text contains every `must_contain` phrase (whitespace and
case ignored). Labelling by text instead of by chunk id keeps the golden set valid when the chunk
size changes, because chunk ids change with it. `chunk_ids` in golden.jsonl are the ids at the
default chunk size (written by `eval/label.py`), kept for people and for the id check in the tests.

Metrics per question, over the ranked list a search returns (k = 20):
  Recall@5 / Recall@20  1 if an answering chunk is among the first 5 / 20 results, else 0
                        (a hit rate: each question has one fact, so recall and hit rate agree)
  MRR                   1 / rank of the first answering chunk, 0 if none in the list
"""

import json
import re
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from component_b import facade  # noqa: E402
from component_b.chunker import chunker as chunker_module  # noqa: E402
from component_b.contracts import IngestionManifest, SearchContext  # noqa: E402
from component_b.embedder import EmbeddingModel, InMemoryEmbeddingCache  # noqa: E402
from component_b.store import ingest  # noqa: E402
from tests.component_b.helpers import load_a, load_manifest  # noqa: E402

GOLDEN = Path(__file__).parent / "golden.jsonl"
TENANT = "TENANT_ACME"
PRINCIPALS = ["group:all-employees"]
K = 20

# The corpus: A's fixtures that carry facts, plus the four longer policies (scripts/eval_corpus.py).
CORPUS = [
    "handbook_pdf",
    "handbook_pdf_v2",  # v1 becomes SUPERSEDED, so only v2's facts are searchable
    "handbook_docx",
    "handbook_html",
    "leave_csv",
    "pay_txt",
    "eval_leave_policy",
    "eval_travel_policy",
    "eval_security_policy",
    "eval_remote_policy",
]

# child chunk target size -> hard maximum (the default is 256 / 400)
SIZES = {128: 192, 256: 400, 384: 400}


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    must_contain: tuple[str, ...]
    chunk_ids: tuple[str, ...] = ()


def load_golden(path: Path = GOLDEN) -> list[Question]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            out.append(
                Question(
                    d["id"], d["question"], tuple(d["must_contain"]), tuple(d.get("chunk_ids", ()))
                )
            )
    return out


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def answers(question: Question, chunk_text: str) -> bool:
    t = norm(chunk_text)
    return all(norm(p) in t for p in question.must_contain)


@contextmanager
def chunk_size(target: int, maximum: int | None = None) -> Iterator[None]:
    """Run the chunker with another child size. The default (256 / 400) is never changed."""
    maximum = maximum or SIZES.get(target, 400)
    old = chunker_module.CHILD_TARGET_TOKENS, chunker_module.CHILD_MAX_TOKENS
    chunker_module.CHILD_TARGET_TOKENS, chunker_module.CHILD_MAX_TOKENS = target, maximum
    try:
        yield
    finally:
        chunker_module.CHILD_TARGET_TOKENS, chunker_module.CHILD_MAX_TOKENS = old


def load_corpus() -> list[tuple]:
    return [(load_a(n), load_manifest(n)) for n in CORPUS]


def build_index(
    dsn: str,
    model: EmbeddingModel | None,
    cache=None,
    corpus: Sequence[tuple] | None = None,
) -> int:
    """Empty the index and ingest the corpus with the current chunker settings. Returns chunks."""
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("TRUNCATE chunk_origins, chunks, parent_chunks, documents, search_audit")
    cache = cache if cache is not None else InMemoryEmbeddingCache()
    for record, manifest in corpus or load_corpus():
        assert isinstance(manifest, IngestionManifest)
        ingest(record, manifest, dsn, model=model, cache=cache)
    with psycopg.connect(dsn) as conn:
        return conn.execute("SELECT count(*) FROM chunks WHERE is_latest").fetchone()[0]


@dataclass
class Metrics:
    recall5: float
    recall20: float
    mrr: float
    questions: int

    def row(self) -> str:
        return f"{self.recall5:.3f}  {self.recall20:.3f}  {self.mrr:.3f}"


def score(ranks: Sequence[int | None]) -> Metrics:
    """`ranks` = rank of the first answering chunk per question (1-based), None if absent."""
    n = len(ranks)
    return Metrics(
        recall5=sum(1 for r in ranks if r is not None and r <= 5) / n,
        recall20=sum(1 for r in ranks if r is not None and r <= 20) / n,
        mrr=sum(1 / r for r in ranks if r is not None) / n,
        questions=n,
    )


def first_rank(question: Question, texts: Sequence[str]) -> int | None:
    for i, text in enumerate(texts, start=1):
        if answers(question, text):
            return i
    return None


def evaluate(
    questions: Sequence[Question],
    embed: Callable[[str], list[float]],
    *,
    request_prefix: str = "eval",
) -> dict[str, Metrics]:
    """Run every question through the facade (the only read path) as an all-employees user."""
    ranks: dict[str, list[int | None]] = {"vector": [], "keyword": []}
    for i, q in enumerate(questions):
        ctx = SearchContext(
            tenant_id=TENANT,
            principals=PRINCIPALS,
            request_id=f"{request_prefix}-{i}",
            deadline_ms=30_000,
        )
        v = facade.vector_search(ctx, embed(q.question), k=K)
        kw = facade.keyword_search(ctx, q.question, k=K)
        ranks["vector"].append(first_rank(q, [r.chunk.text for r in v.results]))
        ranks["keyword"].append(first_rank(q, [r.chunk.text for r in kw.results]))
    return {name: score(r) for name, r in ranks.items()}


def format_table(rows: list[tuple[str, int, dict[str, Metrics]]], title: str) -> str:
    head = (
        f"{title}\n"
        f"{'':>20} | {'vector_search':^22} | {'keyword_search (BM25)':^22}\n"
        f"{'':>20} | {'R@5':>6} {'R@20':>6} {'MRR':>6} | {'R@5':>6} {'R@20':>6} {'MRR':>6}"
    )
    lines = [head, "-" * 76]
    for label, chunks, m in rows:
        v, k = m["vector"], m["keyword"]
        lines.append(
            f"{label:>20} | {v.recall5:6.3f} {v.recall20:6.3f} {v.mrr:6.3f} | "
            f"{k.recall5:6.3f} {k.recall20:6.3f} {k.mrr:6.3f}"
            + (f"   ({chunks} chunks)" if chunks else "")
        )
    return "\n".join(lines)


__all__ = [
    "CORPUS",
    "SIZES",
    "Metrics",
    "Question",
    "answers",
    "build_index",
    "chunk_size",
    "evaluate",
    "facade",
    "format_table",
    "load_corpus",
    "load_golden",
]

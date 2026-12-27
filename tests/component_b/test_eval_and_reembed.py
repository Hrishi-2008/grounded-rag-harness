"""The retrieval eval harness, the golden set, and the re-embedding dry run (fake models)."""

import hashlib
import re
import threading
import time

import numpy as np
import psycopg
import pytest

from component_b import facade
from component_b.chunker import chunk
from component_b.chunker import chunker as chunker_module
from component_b.contracts import SearchContext
from component_b.embedder import DIMENSION, EMBEDDING_VERSION, InMemoryEmbeddingCache, embed_query
from component_b.facade.active import serving
from component_b.metadata import enrich
from eval import harness
from scripts import reembed
from tests.component_b.helpers import FakeModel


class BowModel:
    """Bag-of-words hashing embedder: lexical overlap = similarity. Good enough to be 'better'
    than random vectors without downloading a model."""

    def __init__(self, dim: int, scale: float = 1.0):
        self.dim, self.scale = dim, scale

    def encode(self, texts):
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, text in enumerate(texts):
            for tok in re.findall(r"[a-z0-9]+", text.lower()):
                out[i, int(hashlib.sha1(tok.encode()).hexdigest(), 16) % self.dim] += self.scale
        return out


class SlowModel(BowModel):
    def encode(self, texts):
        time.sleep(0.05)
        return super().encode(texts)


# --- the golden set -------------------------------------------------------------------------------


def default_chunks():
    chunks = []
    for record, manifest in harness.load_corpus():
        if record.document_id == "DOC001" and record.document_version == "v1":
            continue  # superseded by v2 in the index
        chunks += chunk(enrich(record, manifest))[1]
    return chunks


def test_golden_set_has_at_least_30_questions_with_labelled_chunks_that_exist():
    questions = harness.load_golden()
    assert len(questions) >= 30 and len({q.id for q in questions}) == len(questions)
    by_id = {c.chunk_id: c for c in default_chunks()}
    for q in questions:
        assert q.chunk_ids, f"{q.id} has no chunk_ids (run eval/label.py)"
        for cid in q.chunk_ids:
            assert cid in by_id, f"{q.id}: stale chunk id {cid} (run eval/label.py)"
            assert harness.answers(q, by_id[cid].text)
        # and the labels are complete: no other chunk answers it
        assert set(q.chunk_ids) == {
            c.chunk_id for c in by_id.values() if harness.answers(q, c.text)
        }


def test_every_golden_question_names_a_fact_that_only_a_few_chunks_contain():
    chunks = default_chunks()
    for q in harness.load_golden():
        hits = [c for c in chunks if harness.answers(q, c.text)]
        assert 1 <= len(hits) <= 4, q.id


def test_metrics_math():
    m = harness.score([1, 5, 6, 20, None])
    assert m.questions == 5
    assert m.recall5 == pytest.approx(2 / 5) and m.recall20 == pytest.approx(4 / 5)
    assert m.mrr == pytest.approx((1 + 1 / 5 + 1 / 6 + 1 / 20) / 5)
    q = harness.Question("q", "?", ("Foo  Bar",))
    assert harness.first_rank(q, ["nothing", "has foo\nbar in it"]) == 2
    assert harness.first_rank(q, ["nothing"]) is None


def test_chunk_size_override_is_temporary_and_the_default_is_untouched():
    before = chunker_module.CHILD_TARGET_TOKENS, chunker_module.CHILD_MAX_TOKENS
    assert before == (256, 400)
    counts = {}
    with harness.chunk_size(128):
        assert chunker_module.CHILD_TARGET_TOKENS == 128
        counts[128] = len(default_chunks())
    assert (chunker_module.CHILD_TARGET_TOKENS, chunker_module.CHILD_MAX_TOKENS) == before
    counts[256] = len(default_chunks())
    with harness.chunk_size(384):
        counts[384] = len(default_chunks())
    assert counts[128] > counts[256] >= counts[384]


# --- the eval end to end --------------------------------------------------------------------------


def test_keyword_search_finds_the_answer_for_nearly_every_golden_question(db):
    facade.configure(db)
    try:
        harness.build_index(db, BowModel(DIMENSION), InMemoryEmbeddingCache())
        model = BowModel(DIMENSION)
        m = harness.evaluate(
            harness.load_golden(), lambda t: embed_query(t, model=model), request_prefix="t"
        )
        assert m["keyword"].recall20 >= 0.9 and m["keyword"].mrr > 0.5
        assert m["vector"].recall20 >= 0.8  # lexical vectors: a sanity floor, not a quality claim
    finally:
        facade.configure(None)


# --- re-embedding dry run -------------------------------------------------------------------------

NEXT_MODEL, NEXT_REV = "test/next-model", "rev1"


def test_decide_rule():
    good = {"vector": harness.Metrics(1.0, 1.0, 0.9, 10)}
    same = {"vector": harness.Metrics(1.0, 1.0, 0.9, 10)}
    worse = {"vector": harness.Metrics(0.8, 1.0, 0.9, 10)}
    lower_mrr = {"vector": harness.Metrics(1.0, 1.0, 0.5, 10)}
    assert reembed.decide(good, same)[0]
    assert not reembed.decide(good, worse)[0]
    assert not reembed.decide(good, lower_mrr)[0]


def test_dry_run_fills_the_next_column_but_switches_nothing(db):
    logs = []
    result = reembed.run(
        db, NEXT_MODEL, NEXT_REV,
        next_model=BowModel(768), current_model=FakeModel(), with_eval_corpus=True,
        log=logs.append,
    )  # fmt: skip
    version = reembed.version_for(NEXT_MODEL, NEXT_REV)
    assert result["applied"] is False and result["missing"] == 0
    assert any("dry run: nothing switched" in line for line in logs)
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM index_config").fetchone()[0] == 0
        n, with_next, dims = conn.execute(
            "SELECT count(*), "
            "count(embedding_next_version) FILTER (WHERE embedding_next_version = %s), "
            "max(vector_dims(embedding_next)) FROM chunks",
            (version,),
        ).fetchone()
        assert n == with_next > 0 and dims == 768
        old = conn.execute("SELECT DISTINCT embedding_version FROM chunks").fetchall()
    assert old == [(EMBEDDING_VERSION,)]
    facade.configure(db)
    try:
        assert facade.active_embedding_version() == EMBEDDING_VERSION  # still the old model
        assert facade.health().embedding_version == EMBEDDING_VERSION
    finally:
        facade.configure(None)


def test_backfill_runs_in_the_background_while_the_old_model_keeps_serving(db):
    facade.configure(db)
    try:
        harness.build_index(db, FakeModel(), InMemoryEmbeddingCache())
        version = reembed.version_for(NEXT_MODEL, NEXT_REV)
        job = reembed.Backfill(db, SlowModel(768), version, batch=4)
        assert job.total > 0
        job.start()
        served = []
        ctx = SearchContext(
            tenant_id=harness.TENANT,
            principals=harness.PRINCIPALS,
            request_id="r",
            deadline_ms=5000,
        )
        while job.is_alive():
            r = facade.keyword_search(ctx, "annual leave", k=3)
            served.append((r.embedding_version, r.returned))
        job.join()
        assert job.error is None and job.done_count == job.total
        assert len(served) >= 2 and {v for v, _ in served} == {EMBEDDING_VERSION}
        assert all(n > 0 for _, n in served)
        # a second run has nothing left to do
        assert reembed.missing_count(db, version) == 0
    finally:
        facade.configure(None)


def test_apply_switches_the_facade_to_the_new_embedding_only_if_the_eval_is_not_worse(db):
    # current model = random vectors, next model = lexical vectors: clearly better
    result = reembed.run(
        db, NEXT_MODEL, NEXT_REV,
        next_model=BowModel(768), current_model=FakeModel(), with_eval_corpus=True, apply=True,
        log=lambda _m: None,
    )  # fmt: skip
    assert result["ok"] and result["applied"]
    version = reembed.version_for(NEXT_MODEL, NEXT_REV)
    facade.configure(db)
    try:
        assert facade.active_embedding_version() == version
        ctx = SearchContext(
            tenant_id=harness.TENANT,
            principals=harness.PRINCIPALS,
            request_id="r",
            deadline_ms=5000,
        )
        vec = embed_query("How many public holidays are there?", model=BowModel(768), dimension=768)
        resp = facade.vector_search(ctx, vec, k=5)
        assert resp.embedding_version == version and resp.returned == 5
        assert {r.chunk.embedding_version for r in resp.results} == {version}
        kw = facade.keyword_search(ctx, "public holidays", k=5)
        assert kw.returned > 0 and {r.chunk.embedding_version for r in kw.results} == {version}
        # a 384-dim query vector (the old model) is now a version mismatch
        with pytest.raises(Exception) as exc:
            facade.vector_search(ctx, [0.1] * DIMENSION, k=5)
        assert "B_EMBEDDING_VERSION_MISMATCH" in str(exc.value)
        h = facade.health()
        assert h.status == "ok" and h.embedding_version == version and h.stale_embedding_chunks == 0
        assert "chunks_embedding_next_hnsw" in h.indexes

        reembed.rollback(db)
        facade.configure(db)  # drops the cached config
        assert facade.active_embedding_version() == EMBEDDING_VERSION
    finally:
        facade.configure(None)


def test_apply_is_refused_when_the_new_model_is_worse(db):
    result = reembed.run(
        db, NEXT_MODEL, NEXT_REV,
        next_model=FakeModel(dim=768), current_model=BowModel(DIMENSION), with_eval_corpus=True,
        apply=True, log=lambda _m: None,
    )  # fmt: skip
    assert result["ok"] is False and result["applied"] is False
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM index_config").fetchone()[0] == 0


def test_serving_override_is_scoped_to_the_block(db):
    facade.configure(db)
    try:
        harness.build_index(db, FakeModel(), InMemoryEmbeddingCache())
        active = reembed.next_active(NEXT_MODEL, NEXT_REV)
        with serving(active):
            assert facade.health().embedding_version == active.version
        assert facade.health().embedding_version == EMBEDDING_VERSION
        seen = []
        t = threading.Thread(target=lambda: seen.append(facade.health().embedding_version))
        with serving(active):
            t.start()
            t.join()
        assert seen == [EMBEDDING_VERSION]  # other threads are not affected
    finally:
        facade.configure(None)

"""M3 tests. Most use a fake model that counts calls; the `slow` ones load the real model."""

import hashlib
import math

import numpy as np
import pytest

from component_b.chunker import chunk
from component_b.contracts import DocumentState, ErrorCode
from component_b.embedder import (
    DIMENSION,
    EMBEDDING_VERSION,
    MODEL_NAME,
    MODEL_REVISION,
    EmbedderConfig,
    EmbeddingCache,
    EmbedStats,
    InMemoryEmbeddingCache,
    cache_key,
    embed_chunks,
    embed_query,
)
from component_b.embedder import embedder as embedder_module
from component_b.embedder import model as model_module
from component_b.embedder.config import PASSAGE_PREFIX, QUERY_PREFIX
from component_b.errors import BException
from tests.component_b.helpers import FakeModel, enriched_fixture

NO_SLEEP = {"sleep": lambda _s: None}


@pytest.fixture(scope="module")
def children():
    return chunk(enriched_fixture("handbook_pdf"))[1] + chunk(enriched_fixture("handbook_html"))[1]


# ---- config and version ----------------------------------------------------------------


def test_embedding_version_records_model_revision_norm_and_prefix_scheme():
    assert MODEL_NAME == "BAAI/bge-small-en-v1.5" and DIMENSION == 384
    assert len(MODEL_REVISION) == 40 and set(MODEL_REVISION) <= set("0123456789abcdef")
    assert EMBEDDING_VERSION == f"{MODEL_NAME}@{MODEL_REVISION}|norm=l2|prefix=query-instr-v1"
    assert QUERY_PREFIX == "Represent this sentence for searching relevant passages: "
    assert PASSAGE_PREFIX == ""


def test_batch_size_is_configurable_and_defaults_to_32():
    assert EmbedderConfig().batch_size == 32
    with pytest.raises(ValueError):
        EmbedderConfig(batch_size=0)


# ---- cache behaviour -------------------------------------------------------------------


def test_second_call_on_the_same_chunks_makes_zero_model_calls(children):
    model, cache, s1, s2 = FakeModel(), InMemoryEmbeddingCache(), EmbedStats(), EmbedStats()
    first = embed_chunks(children, model=model, cache=cache, stats=s1)
    calls_after_first = len(model.calls)
    assert calls_after_first >= 1 and s1.cache_hits == 0 and s1.cache_misses == s1.unique_texts
    second = embed_chunks(children, model=model, cache=cache, stats=s2)
    assert len(model.calls) == calls_after_first  # zero new calls
    assert (s2.cache_hits, s2.cache_misses, s2.model_calls, s2.hit_rate) == (
        s2.unique_texts,
        0,
        0,
        1.0,
    )
    assert [c.vector for c in first] == [c.vector for c in second]


def test_only_the_changed_chunk_is_embedded_again():
    v1 = chunk(enriched_fixture("handbook_pdf"))[1]
    v2 = chunk(enriched_fixture("handbook_pdf_v2"))[1]
    model, cache, stats = FakeModel(), InMemoryEmbeddingCache(), EmbedStats()
    embed_chunks(v1, model=model, cache=cache)
    n_before = len(model.texts)
    embed_chunks(v2, model=model, cache=cache, stats=stats)
    changed = [c for c in v1 if "20 days" in c.text]
    assert len(model.texts) - n_before == len(changed) == stats.cache_misses
    assert stats.cache_hits == len(v2) - len(changed)


def test_changing_the_embedding_version_changes_cache_keys_and_forces_reembedding(children):
    c = children[0]
    assert (
        cache_key(c.embed_text)
        == hashlib.sha256((EMBEDDING_VERSION + c.embed_text).encode()).hexdigest()
    )
    assert cache_key(c.embed_text, "other-version") != cache_key(c.embed_text)
    model, cache = FakeModel(), InMemoryEmbeddingCache()
    embed_chunks(children, model=model, cache=cache)
    n = len(model.calls)
    out = embed_chunks(children, model=model, cache=cache, version="v2-test")
    assert len(model.calls) > n  # nothing from the old version is reused
    assert all(e.embedding_version == "v2-test" for e in out)
    assert len(cache) == 2 * len({cache_key(c.embed_text) for c in children})


def test_default_version_is_read_at_call_time_via_the_module(children, monkeypatch):
    monkeypatch.setattr(embedder_module, "EMBEDDING_VERSION", "patched")
    assert (
        embed_chunks(children[:1], model=FakeModel(), cache=InMemoryEmbeddingCache())[
            0
        ].embedding_version
        == "patched"
    )


def test_identical_texts_in_one_call_are_embedded_once(children):
    model = FakeModel()
    out = embed_chunks(
        [children[0], children[0], children[0]], model=model, cache=InMemoryEmbeddingCache()
    )
    assert len(model.texts) == 1 and len(out) == 3
    assert out[0].vector == out[2].vector


def test_misses_are_sorted_by_length_and_batched(children):
    model = FakeModel()
    stats = EmbedStats()
    embed_chunks(
        children, model=model, cache=InMemoryEmbeddingCache(), config=EmbedderConfig(batch_size=2),
        stats=stats,
    )  # fmt: skip
    assert all(len(call) <= 2 for call in model.calls) and stats.model_calls == len(model.calls)
    lengths = [len(t) for t in model.texts]
    assert lengths == sorted(lengths)


def test_embed_text_is_header_newline_text_with_no_passage_prefix(children):
    model = FakeModel()
    embed_chunks(children[:2], model=model, cache=InMemoryEmbeddingCache())
    expected = {c.context_header + "\n" + c.text for c in children[:2]}
    assert set(model.texts) == expected


def test_results_keep_input_order_and_chunk_fields(children):
    out = embed_chunks(children, model=FakeModel(), cache=InMemoryEmbeddingCache())
    assert [e.chunk_id for e in out] == [c.chunk_id for c in children]
    assert out[0].text == children[0].text and out[0].embedding_version == EMBEDDING_VERSION
    assert out[0].metadata.source_block_ids == children[0].metadata.source_block_ids


def test_in_memory_cache_follows_the_protocol():
    cache = InMemoryEmbeddingCache()
    assert isinstance(cache, EmbeddingCache)
    cache.put_many({"a": [1.0, 2.0]})
    assert cache.get_many(["a", "missing"]) == {"a": [1.0, 2.0]}


def test_empty_input_needs_no_model():
    assert embed_chunks([], model=None, cache=InMemoryEmbeddingCache()) == []


# ---- vectors ---------------------------------------------------------------------------


def test_vectors_have_384_dimensions_and_unit_length(children):
    out = embed_chunks(children, model=FakeModel(scale=37.0), cache=InMemoryEmbeddingCache())
    for e in out:
        assert len(e.vector) == 384
        assert abs(math.sqrt(sum(x * x for x in e.vector)) - 1.0) < 1e-5


def test_cached_vectors_are_the_normalised_ones(children):
    cache = InMemoryEmbeddingCache()
    embed_chunks(children[:1], model=FakeModel(scale=100.0), cache=cache)
    (vec,) = cache.get_many([cache_key(children[0].embed_text)]).values()
    assert abs(np.linalg.norm(vec) - 1.0) < 1e-5


# ---- query side ------------------------------------------------------------------------


def test_query_uses_the_query_prefix_and_is_normalised():
    model = FakeModel(scale=9.0)
    vec = embed_query("annual leave days", model=model)
    assert model.texts == [QUERY_PREFIX + "annual leave days"]
    assert len(vec) == 384 and abs(np.linalg.norm(vec) - 1.0) < 1e-5


def test_query_and_passage_prefixes_differ_for_the_same_words(children):
    model = FakeModel()
    embed_query(children[0].text, model=model)
    embed_chunks(children[:1], model=model, cache=InMemoryEmbeddingCache())
    assert model.texts[0].startswith(QUERY_PREFIX) and not model.texts[1].startswith(QUERY_PREFIX)


# ---- failures --------------------------------------------------------------------------


def test_transient_failures_are_retried_with_backoff(children):
    sleeps: list[float] = []
    model = FakeModel(fail_times=2)
    out = embed_chunks(
        children[:1], model=model, cache=InMemoryEmbeddingCache(), sleep=sleeps.append
    )
    assert len(model.calls) == 3 and len(out) == 1
    assert sleeps == [0.5, 1.0]


def test_failure_after_three_attempts_raises_embed_failed(children):
    sleeps: list[float] = []
    model = FakeModel(fail_times=99)
    with pytest.raises(BException) as exc:
        embed_chunks(children, model=model, cache=InMemoryEmbeddingCache(), sleep=sleeps.append)
    err = exc.value.error
    assert err.error_code is ErrorCode.B_EMBED_FAILED and err.retryable is True
    assert err.stage == "M3_embedder" and err.resulting_state is DocumentState.EMBED_FAILED
    assert err.document_id == children[0].document_id
    assert len(model.calls) == 3 and sleeps == [0.5, 1.0]


def test_failed_batch_leaves_no_partial_cache_entries(children):
    cache = InMemoryEmbeddingCache()
    with pytest.raises(BException):
        embed_chunks(children, model=FakeModel(fail_times=99), cache=cache, **NO_SLEEP)
    assert len(cache) == 0


def test_wrong_dimension_counts_as_a_failure(children):
    with pytest.raises(BException) as exc:
        embed_chunks(
            children[:1], model=FakeModel(dim=8), cache=InMemoryEmbeddingCache(), **NO_SLEEP
        )
    assert exc.value.error.error_code is ErrorCode.B_EMBED_FAILED


def test_query_failure_raises_embed_failed_without_document_state():
    with pytest.raises(BException) as exc:
        embed_query("x", model=FakeModel(fail_times=99), **NO_SLEEP)
    assert exc.value.error.error_code is ErrorCode.B_EMBED_FAILED
    assert exc.value.error.resulting_state is None and exc.value.error.retryable is True


# ---- singleton -------------------------------------------------------------------------


def test_model_is_loaded_once(monkeypatch):
    loads = []

    class Loader:
        def __init__(self):
            loads.append(1)

    monkeypatch.setattr(model_module, "_model", None)
    monkeypatch.setattr(model_module, "SentenceTransformerModel", Loader)
    a, b = model_module.get_model(), model_module.get_model()
    assert a is b and len(loads) == 1


# ---- real model (slow) -----------------------------------------------------------------


@pytest.mark.slow
def test_real_model_is_pinned_in_eval_mode_and_gives_unit_384_vectors():
    model = model_module.get_model()
    assert model is model_module.get_model() and model.training is False
    (vec,) = embed_chunks(
        chunk(enriched_fixture("handbook_pdf"))[1][:1], cache=InMemoryEmbeddingCache()
    )[0:1]
    assert len(vec.vector) == 384 and abs(np.linalg.norm(vec.vector) - 1.0) < 1e-5


@pytest.mark.slow
def test_real_model_same_text_twice_has_cosine_above_0_9999():
    kids = chunk(enriched_fixture("handbook_pdf"))[1][:2]
    a = embed_chunks(kids, cache=InMemoryEmbeddingCache())  # separate caches: two real runs
    b = embed_chunks(kids, cache=InMemoryEmbeddingCache())
    for x, y in zip(a, b, strict=True):
        assert float(np.dot(x.vector, y.vector)) > 0.9999


@pytest.mark.slow
def test_real_model_annual_leave_query_is_closer_to_the_leave_chunk_than_the_table_chunk():
    leave = next(
        c for c in chunk(enriched_fixture("handbook_pdf"))[1] if "Paid leave is 20 days" in c.text
    )
    table = chunk(enriched_fixture("table_25_rows"))[1][-1]  # a chunk of the 25-row employee table
    assert table.chunk_type.value == "table"
    cache = InMemoryEmbeddingCache()
    leave_vec, table_vec = (e.vector for e in embed_chunks([leave, table], cache=cache))
    query = embed_query("annual leave days")
    assert float(np.dot(query, leave_vec)) > float(np.dot(query, table_vec))

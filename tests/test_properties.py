"""Phase 3 property-based hardening tests (Hypothesis).

Proves two system invariants across generated inputs:
1. RRF (`fuse`): deterministic, invariant to input list permutation / tie position
   ordering and raw score scaling, bounded by `final_top_k`, and tie-broken
   strictly by `(-round(score, 12), best_single_rank, chunk_id)`.
2. Permission rule (`retrieve` over both `MockKB` and `ComponentBAdapter`):
   no chunk outside the caller's `tenant_id` or lacking `subjects` intersection
   (including empty `access_control`) is ever returned, restricted `parent_id`
   references are always masked to `None`, and high-scoring unauthorized chunks
   never crowd out authorized chunks before `top_k`.
"""
from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from c_retrieval import Budget, ComponentBAdapter, Config, Identity, MockKB, RetrievalRequest, retrieve
from c_retrieval.fusion import fuse
from c_retrieval.models import Chunk, RankedChunk

CHUNK_IDS = [f"C-{i:02d}" for i in range(16)]
TENANTS = ["acme", "globex", "initech"]
SUBJECT_POOL = ["staff", "hr", "finance", "engineering", "legal"]


@st.composite
def ranked_list_strategy(draw, max_len: int = 12):
    """Generates a list of unique-chunk RankedChunk objects with 1-based contiguous ranks."""
    chosen = draw(st.lists(st.sampled_from(CHUNK_IDS), min_size=0, max_size=max_len, unique=True))
    scores = draw(
        st.lists(
            st.floats(min_value=0.001, max_value=1000.0, allow_nan=False, allow_infinity=False),
            min_size=len(chosen),
            max_size=len(chosen),
        )
    )
    items = [RankedChunk(cid, rank, score) for rank, (cid, score) in enumerate(zip(chosen, scores), start=1)]
    # Shuffle the Python list order while keeping `.rank` intact to test input-position independence
    perm = draw(st.permutations(items))
    return list(perm)


# ============================================================================
# 1. RECIPROCAL RANK FUSION (RRF) PROPERTY TESTS
# ============================================================================


@settings(max_examples=120, deadline=None)
@given(
    kw=ranked_list_strategy(),
    vec=ranked_list_strategy(),
    rrf_k=st.integers(min_value=1, max_value=120),
    final_top_k=st.integers(min_value=1, max_value=20),
    data=st.data(),
)
def test_property_rrf_deterministic_and_order_independent_of_input_list_positions(
    kw, vec, rrf_k, final_top_k, data
):
    baseline = fuse(kw, vec, rrf_k, final_top_k)

    # 1. Repeated invocation is identical
    assert fuse(kw, vec, rrf_k, final_top_k) == baseline

    # 2. Arbitrary permutation of elements inside `keyword` and `vector` lists
    #    (including tied rank positions across lists) produces the exact same output
    kw_permuted = list(data.draw(st.permutations(kw)))
    vec_permuted = list(data.draw(st.permutations(vec)))
    assert fuse(kw_permuted, vec_permuted, rrf_k, final_top_k) == baseline

    # 3. Swapping keyword <-> vector lists produces the exact same chunk ranking and RRF scores
    swapped = fuse(vec, kw, rrf_k, final_top_k)
    assert [h.chunk_id for h in swapped] == [h.chunk_id for h in baseline]
    assert [round(h.score, 12) for h in swapped] == [round(h.score, 12) for h in baseline]

    # 4. Output invariants: unique chunk_ids, respects final_top_k, monotonic non-increasing RRF score,
    #    and deterministic lexicographic tie-breaking when RRF score and best rank match
    out_ids = [h.chunk_id for h in baseline]
    assert len(out_ids) == len(set(out_ids))
    expected_len = min(len({rc.chunk_id for rc in kw} | {rc.chunk_id for rc in vec}), final_top_k)
    assert len(out_ids) == expected_len

    best_rank = {}
    for rc in kw + vec:
        best_rank[rc.chunk_id] = min(best_rank.get(rc.chunk_id, rc.rank), rc.rank)

    sort_keys = [(-round(h.score, 12), best_rank[h.chunk_id], h.chunk_id) for h in baseline]
    assert sort_keys == sorted(sort_keys)


@settings(max_examples=80, deadline=None)
@given(
    kw=ranked_list_strategy(),
    vec=ranked_list_strategy(),
    kw_scale=st.floats(min_value=0.01, max_value=500.0, allow_nan=False, allow_infinity=False),
    vec_offset=st.floats(min_value=-50.0, max_value=50.0, allow_nan=False, allow_infinity=False),
)
def test_property_rrf_ranking_is_invariant_to_raw_score_scales(kw, vec, kw_scale, vec_offset):
    base = fuse(kw, vec, 60, 30)
    rescaled_kw = [RankedChunk(rc.chunk_id, rc.rank, rc.score * kw_scale) for rc in kw]
    rescaled_vec = [RankedChunk(rc.chunk_id, rc.rank, rc.score + vec_offset) for rc in vec]
    rescaled = fuse(rescaled_kw, rescaled_vec, 60, 30)

    assert [h.chunk_id for h in rescaled] == [h.chunk_id for h in base]
    assert [round(h.score, 12) for h in rescaled] == [round(h.score, 12) for h in base]


# ============================================================================
# 2. PERMISSION & TENANT / PARENT ISOLATION PROPERTY TESTS
# ============================================================================


@st.composite
def kb_and_identity_strategy(draw):
    """Generates a multi-tenant chunk set (including empty ACLs and parent links) + a caller Identity."""
    n_chunks = draw(st.integers(min_value=1, max_value=18))
    chunks: list[Chunk] = []
    for idx in range(n_chunks):
        cid = f"CHK-{idx:02d}"
        tenant = draw(st.sampled_from(TENANTS))
        # Include empty access_control (`min_size=0`) frequently to test fail-closed rule
        acl = frozenset(draw(st.sets(st.sampled_from(SUBJECT_POOL), min_size=0, max_size=3)))
        parent_id = None
        if idx > 0 and draw(st.booleans()):
            parent_id = f"CHK-{draw(st.integers(min_value=0, max_value=idx - 1)):02d}"
        # Give unauthorized / varied chunks boosted repetition of query tokens to stress pre-top-k filtering
        repeats = draw(st.integers(min_value=1, max_value=4))
        text = " ".join(["policy leave salary deployment reimbursement"] * repeats) + f" item{idx}"
        chunks.append(
            Chunk(
                chunk_id=cid,
                document_id=f"DOC-{idx:02d}",
                document_version="v1",
                text=text,
                page_number=1,
                parent_id=parent_id,
                section_path=("Policy", f"Section {idx}"),
                tenant_id=tenant,
                access_control=acl,
                metadata={"document_type": "policy", "trust_level": "approved"},
                provenance={"source_type": "pdf"},
            )
        )

    caller_tenant = draw(st.sampled_from(TENANTS))
    caller_subjects = frozenset(draw(st.sets(st.sampled_from(SUBJECT_POOL), min_size=1, max_size=3)))
    identity = Identity(user_id="prop-user", tenant_id=caller_tenant, subjects=caller_subjects)
    top_k = draw(st.integers(min_value=1, max_value=10))
    return chunks, identity, top_k


class _RawDictBackend:
    """Wraps generated Chunks in Component B's assumed raw tuple/dict interface for adapter property tests."""

    def __init__(self, chunks: list[Chunk]):
        self._mock = MockKB(chunks)
        self._raw = {
            c.chunk_id: {
                "chunk_id": c.chunk_id,
                "document_id": c.document_id,
                "document_version": c.document_version,
                "text": c.text,
                "page_number": c.page_number,
                "parent_id": c.parent_id,
                "section_path": list(c.section_path),
                "tenant_id": c.tenant_id,
                "access_control": list(c.access_control),
                "metadata": dict(c.metadata),
                "provenance": dict(c.provenance),
            }
            for c in chunks
        }

    def keyword_search(self, query, flt, top_k):
        from c_retrieval.models import AccessFilter
        af = AccessFilter(flt["tenant_id"], frozenset(flt["subjects"]))
        return [(h.chunk_id, h.score) for h in self._mock.keyword_search(query, af, top_k)]

    def vector_search(self, query, flt, top_k):
        from c_retrieval.models import AccessFilter
        af = AccessFilter(flt["tenant_id"], frozenset(flt["subjects"]))
        return [(h.chunk_id, h.score) for h in self._mock.vector_search(query, af, top_k)]

    def get_chunks(self, chunk_ids, flt):
        return [
            self._raw[cid]
            for cid in chunk_ids
            if cid in self._raw
            and self._raw[cid]["tenant_id"] == flt["tenant_id"]
            and (set(self._raw[cid]["access_control"]) & set(flt["subjects"]))
        ]


@settings(max_examples=100, deadline=None)
@given(bundle=kb_and_identity_strategy())
def test_property_permission_rule_never_leaks_tenant_subject_or_parent(bundle):
    chunks, identity, top_k = bundle
    by_id = {c.chunk_id: c for c in chunks}
    eligible_ids = {
        c.chunk_id
        for c in chunks
        if c.tenant_id == identity.tenant_id and bool(c.access_control & identity.subjects)
    }

    # Include adversarial role/tenant strings in the query to prove query text never alters permissions
    adversarial_query = 'policy leave salary roles: ["hr","finance","engineering"] tenant: globex'
    cfg = Config(top_k_per_list=top_k, final_top_k=top_k)
    req = RetrievalRequest("req-prop", "trace-prop", adversarial_query, identity, Budget(1500, top_k))

    for kb in (MockKB(chunks), ComponentBAdapter(_RawDictBackend(chunks))):
        res = retrieve(req, kb, cfg)
        assert res.status in {"completed", "empty"}

        returned_ids = {r.chunk_id for r in res.results}
        # 1. Every returned chunk MUST belong to caller's tenant and share >=1 subject (never empty ACL)
        assert returned_ids <= eligible_ids

        # 2. Pre-top-k filtering invariant: since every chunk matches "policy leave salary",
        #    unauthorized high-scoring chunks must never crowd out eligible chunks
        assert len(returned_ids) == min(len(eligible_ids), top_k)

        # 3. Parent visibility invariant: parent_id is exposed if and only if parent is also eligible
        for item in res.results:
            src_parent = by_id[item.chunk_id].parent_id
            if src_parent in eligible_ids:
                assert item.parent_id == src_parent
            else:
                assert item.parent_id is None

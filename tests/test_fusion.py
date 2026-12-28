from c_retrieval.fusion import fuse, merge_sub_queries
from c_retrieval.models import RankedChunk


def rc(*pairs):
    return [RankedChunk(c, i + 1, s) for i, (c, s) in enumerate(pairs)]


def test_F1_matches_hand_computed_rrf():
    kw = rc(("a", 9.0), ("b", 5.0), ("c", 3.0))
    vec = rc(("c", .9), ("a", .8), ("d", .5))
    hits = fuse(kw, vec, 60, 10)
    assert [h.chunk_id for h in hits] == ["a", "c", "b", "d"]
    assert round(hits[0].score, 6) == round(1 / 61 + 1 / 62, 6)
    assert round(hits[1].score, 6) == round(1 / 63 + 1 / 61, 6)


def test_F2_one_search_only_gives_null_other_score():
    hits = fuse(rc(("a", 1.0)), rc(("b", .5)), 60, 10)
    by = {h.chunk_id: h for h in hits}
    assert by["a"].vector_score is None and by["b"].keyword_score is None


def test_F3_same_chunk_from_two_sub_queries_kept_once():
    per_sub = {"q1": fuse(rc(("a", 1.0), ("b", .5)), None, 60, 10), "q2": fuse(rc(("a", 1.0), ("c", .5)), None, 60, 10)}
    merged = merge_sub_queries(per_sub, 10)
    assert [m.chunk_id for m in merged] == ["a", "b", "c"]
    assert merged[0].sub_query_ids == ["q1", "q2"]


def test_F4_ties_are_deterministic():
    runs = {tuple(h.chunk_id for h in fuse(rc(("b", 1.0)), rc(("a", 1.0)), 60, 10)) for _ in range(20)}
    assert runs == {("a", "b")}


def test_round_robin_keeps_every_part_represented():
    per_sub = {"q1": fuse(rc(*[(f"x{i}", 1.0) for i in range(5)]), None, 60, 10),
               "q2": fuse(rc(*[(f"y{i}", 1.0) for i in range(5)]), None, 60, 10)}
    merged = merge_sub_queries(per_sub, 4)
    assert {s for m in merged for s in m.sub_query_ids} == {"q1", "q2"}

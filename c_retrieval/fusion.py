from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    score: float
    keyword_score: Optional[float]
    vector_score: Optional[float]


@dataclass
class Merged:
    chunk_id: str
    sub_query_ids: list
    hit: Hit
    fused_rank: int = 0


def fuse(keyword, vector, k: int, final_top_k: int) -> list:
    """Reciprocal Rank Fusion. score = sum(1 / (k + rank)), rank starts at 1.
    Ties: best single rank, then chunk_id, so order is identical on every run."""
    score, best, kw, vec = {}, {}, {}, {}
    for lst, store in ((keyword or [], kw), (vector or [], vec)):
        for rc in lst:
            score[rc.chunk_id] = score.get(rc.chunk_id, 0.0) + 1.0 / (k + rc.rank)
            best[rc.chunk_id] = min(best.get(rc.chunk_id, rc.rank), rc.rank)
            store[rc.chunk_id] = rc.score
    order = sorted(score, key=lambda c: (-round(score[c], 12), best[c], c))
    return [Hit(c, score[c], kw.get(c), vec.get(c)) for c in order[:final_top_k]]


def merge_sub_queries(per_sub: dict, max_chunks: int) -> list:
    """Round-robin across sub-queries by position so every part stays represented.
    A chunk found by several sub-queries is kept once with all their ids."""
    merged, index = [], {}
    depth = max((len(v) for v in per_sub.values()), default=0)
    for pos in range(depth):
        for sid, hits in per_sub.items():
            if pos >= len(hits):
                continue
            h = hits[pos]
            if h.chunk_id in index:
                index[h.chunk_id].sub_query_ids.append(sid)
            elif len(merged) < max_chunks:
                m = Merged(h.chunk_id, [sid], h)
                index[h.chunk_id] = m
                merged.append(m)
    for i, m in enumerate(merged):
        m.fused_rank = i + 1
    return merged

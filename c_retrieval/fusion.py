from dataclasses import dataclass
from typing import Optional

from .kb import KBBackendError


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    score: float
    keyword_score: Optional[float]
    vector_score: Optional[float]
    document_id: Optional[str] = None
    document_version: Optional[str] = None
    generation_id: Optional[str] = None


@dataclass
class Merged:
    chunk_id: str
    sub_query_ids: list
    hit: Hit
    fused_rank: int = 0


def _merge_identity(prev: Optional[tuple], rc) -> Optional[tuple]:
    curr = (
        getattr(rc, "document_id", None),
        getattr(rc, "document_version", None),
        getattr(rc, "generation_id", None),
    )
    if not any(v is not None for v in curr):
        return prev
    if prev is None:
        return curr
    for p_val, c_val, name in zip(prev, curr, ("document_id", "document_version", "generation_id")):
        if p_val is not None and c_val is not None and p_val != c_val:
            raise KBBackendError(
                f"Conflicting {name} for chunk {rc.chunk_id} across search lists",
                code="version_mismatch",
                retryable=True,
            )
    return tuple(c_val if c_val is not None else p_val for p_val, c_val in zip(prev, curr))


def fuse(keyword, vector, k: int, final_top_k: int) -> list:
    """Reciprocal Rank Fusion. score = sum(1 / (k + rank)), rank starts at 1.
    Ties: best single rank, then chunk_id, so order is identical on every run."""
    score, best, kw, vec, ident = {}, {}, {}, {}, {}
    for lst, store in ((keyword or [], kw), (vector or [], vec)):
        for rc in lst:
            score[rc.chunk_id] = score.get(rc.chunk_id, 0.0) + 1.0 / (k + rc.rank)
            best[rc.chunk_id] = min(best.get(rc.chunk_id, rc.rank), rc.rank)
            store[rc.chunk_id] = rc.score
            ident[rc.chunk_id] = _merge_identity(ident.get(rc.chunk_id), rc)
    order = sorted(score, key=lambda c: (-round(score[c], 12), best[c], c))
    out = []
    for c in order[:final_top_k]:
        doc_id, doc_ver, gen_id = ident.get(c) or (None, None, None)
        out.append(Hit(c, score[c], kw.get(c), vec.get(c), doc_id, doc_ver, gen_id))
    return out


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

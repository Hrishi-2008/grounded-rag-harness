"""Interface expected from Component B, plus a pure-Python mock used until B is ready."""
from __future__ import annotations

import json
import math
import re
import time
from collections import Counter
from typing import Protocol

from .models import AccessFilter, Chunk, RankedChunk
from .query import STOP
from .security import is_visible


class KBBackendError(Exception):
    """Backend failure preserving safe structured error code, retryability, and channel."""

    def __init__(
        self,
        message: str = "",
        *,
        code: str = "backend_failure",
        retryable: bool = True,
        channel: str | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.channel = channel


class SearchableKB(Protocol):
    def keyword_search(self, query: str, filt: AccessFilter, top_k: int) -> list: ...
    def vector_search(self, query: str, filt: AccessFilter, top_k: int) -> list: ...
    def get_chunks(self, chunk_ids: list, filt: AccessFilter) -> dict: ...


def load_chunks(path: str) -> list:
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    return [Chunk(chunk_id=r["chunk_id"], document_id=r["document_id"], document_version=r["document_version"],
                  text=r["text"], page_number=r.get("page_number"), parent_id=r.get("parent_id"),
                  section_path=tuple(r.get("section_path", ())), tenant_id=r["tenant_id"],
                  access_control=frozenset(r["access_control"]), metadata=r.get("metadata", {}),
                  provenance=r.get("provenance", {"source_type": "pdf"}),
                  block_id=r.get("block_id"),
                  location=dict(r["location"]) if r.get("location") is not None else None) for r in raw]


SYNONYMS = {"holiday": "leave", "holidays": "leave", "vacation": "leave", "wage": "salary", "pay": "salary"}


def _stem(tok: str) -> str:
    return tok[:-1] if len(tok) > 3 and tok.endswith("s") else tok


def _tokens(text: str, synonyms: bool) -> list:
    out = []
    for tok in re.findall(r"[a-z0-9]+", text.lower()):
        if tok in STOP:
            continue
        if synonyms:
            tok = SYNONYMS.get(tok, tok)
        out.append(_stem(tok))
    return out


class MockKB:
    """Stand-in for B. Keyword = BM25. 'Vector' = tf-idf cosine with a tiny synonym map (no ML model).
    Visibility is enforced inside the search, before top-k, as B must do."""

    def __init__(self, chunks, fail=(), delay_ms=None):
        self.chunks = {c.chunk_id: c for c in chunks}
        self.fail = set(fail)
        self.delay_ms = delay_ms or {}
        self.calls = []
        self._kw = {c.chunk_id: _tokens(c.text, False) for c in chunks}
        self._vec = {c.chunk_id: _tokens(c.text, True) for c in chunks}
        n = len(chunks)
        self._avg = sum(len(t) for t in self._kw.values()) / n
        self._df_kw = Counter(t for toks in self._kw.values() for t in set(toks))
        self._df_vec = Counter(t for toks in self._vec.values() for t in set(toks))
        self._n = n

    def _enter(self, method, query, top_k):
        self.calls.append((method, query, top_k))
        if self.delay_ms.get(method):
            time.sleep(self.delay_ms[method] / 1000)
        if method in self.fail:
            raise KBBackendError(f"{method} backend unavailable")

    def keyword_search(self, query, filt, top_k):
        self._enter("keyword", query, top_k)
        q = _tokens(query, False)
        scored = []
        for cid, toks in self._kw.items():
            if not is_visible(self.chunks[cid], filt):
                continue
            tf, s = Counter(toks), 0.0
            for t in set(q):
                if t in tf:
                    idf = math.log(1 + (self._n - self._df_kw[t] + .5) / (self._df_kw[t] + .5))
                    s += idf * tf[t] * 2.5 / (tf[t] + 1.5 * (.25 + .75 * len(toks) / self._avg))
            if s > 0:
                scored.append((cid, s))
        return self._rank(scored, top_k)

    def vector_search(self, query, filt, top_k):
        self._enter("vector", query, top_k)
        q = Counter(_tokens(query, True))

        def vec(c):
            return {t: n * math.log(1 + self._n / self._df_vec[t]) for t, n in c.items() if t in self._df_vec}
        qv = vec(q)
        qn = math.sqrt(sum(v * v for v in qv.values())) or 1.0
        scored = []
        for cid, toks in self._vec.items():
            if not is_visible(self.chunks[cid], filt):
                continue
            dv = vec(Counter(toks))
            dn = math.sqrt(sum(v * v for v in dv.values())) or 1.0
            s = sum(w * dv.get(t, 0.0) for t, w in qv.items()) / (qn * dn)
            if s > 0:
                scored.append((cid, s))
        return self._rank(scored, top_k)

    def get_chunks(self, chunk_ids, filt):
        return {cid: self.chunks[cid] for cid in chunk_ids if cid in self.chunks and is_visible(self.chunks[cid], filt)}

    @staticmethod
    def _rank(scored, top_k):
        scored.sort(key=lambda x: (-x[1], x[0]))
        return [RankedChunk(cid, i + 1, round(s, 4)) for i, (cid, s) in enumerate(scored[:top_k])]

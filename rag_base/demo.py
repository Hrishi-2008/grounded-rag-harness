"""Offline, single-policy demonstration. Run with python -m rag_base.demo."""
from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from component_b.contracts import (
    ChunkOrigin, ChunkRecord, DocumentState, LookupChunk, LookupItem, ParentChunk,
    RevisionLookupResponse, SearchResponse, SearchResult,
)
from component_d.stages.evidence_models import QueryAspect, SourceRecord, SupportJudgment
from component_e.b_registry import lookup_chunk_to_source
from component_e.contracts import Config, Identity, Outcome, Request
from component_e.ingestion import Grant
from component_e.store import Store

from .harness import BaseHarness, ComponentDAssessor

QUESTION = "How many paid leave days per year?"
TEXT = "Paid leave is 20 days per year."


class FixtureFacade:
    """A single synthetic B record for the demo. No database or model calls."""

    def __init__(self):
        digest = "sha256:" + hashlib.sha256(TEXT.encode()).hexdigest()
        self.chunk = ChunkRecord(
            chunk_id="c1", parent_id="p1", document_id="DOC001",
            document_version="v1", tenant_id="acme", text=TEXT,
            context_header="Leave Policy", chunk_type="text", section_path=["Leave Policy"],
            page_start=2, page_end=2, locator={"kind": "page", "start": 2, "end": 2},
            char_start=120, char_end=120 + len(TEXT), ordinal=0, token_count=len(TEXT.split()),
            text_hash=digest, chunker_version="demo", generation_id="gen-1",
            status=DocumentState.ACTIVE, is_latest=True, embedding_version="demo",
            metadata={"doc_type": "policy", "title": "Demo handbook", "trust_level": "approved",
                      "access_control": ["group:staff"], "acl_version": 1,
                      "trace_id": "demo", "source_block_ids": ["p2-b2"]},
        )
        self.origin = ChunkOrigin(
            chunk_id="c1", generation_id="gen-1", representation_id="rep-demo",
            exact_digest=digest, text_hash=digest, source_block_ids=["p2-b2"],
            page_start=2, page_end=2, heading_path=["Leave Policy"],
            segments=[{"kind": "text", "chunk_start": 0, "chunk_end": len(TEXT),
                       "block_id": "p2-b2", "page_index": 1, "page_number": 2,
                       "locator": {"kind": "page", "start": 2, "end": 2},
                       "block_start": 120, "block_end": 120 + len(TEXT)}],
        )

    def visible(self, ctx):
        return ctx.tenant_id == self.chunk.tenant_id and bool(
            set(ctx.principals).intersection(self.chunk.metadata.access_control)
        )

    def search(self, ctx, query_text, k, kind):
        found = self.visible(ctx) and "leave" in query_text.casefold() and k > 0
        results = [SearchResult(rank=1, score=1, chunk=self.chunk)] if found else []
        return SearchResponse(
            request_id=ctx.request_id, search_type=kind, index_version="demo",
            embedding_version="demo", results=results, returned=len(results), took_ms=0,
            status="ok",
        )

    def keyword_search(self, ctx, query_text, k=30, filters=None):
        return self.search(ctx, query_text, k, "keyword")

    def vector_search_text(self, ctx, query_text, k=30, filters=None, **_):
        return self.search(ctx, query_text, k, "vector")

    def get_chunks(self, ctx, chunk_ids, **_):
        return [self.chunk] if self.visible(ctx) and self.chunk.chunk_id in chunk_ids else []

    def get_parent(self, ctx, chunk_id, **_):
        if not self.visible(ctx) or chunk_id != self.chunk.chunk_id:
            return None
        return ParentChunk(parent_id=self.chunk.parent_id, document_id=self.chunk.document_id,
                           document_version=self.chunk.document_version, text=self.chunk.text,
                           section_path=self.chunk.section_path, page_start=2, page_end=2,
                           locator=self.chunk.locator)

    def lookup_by_revision(self, ctx, refs, **_):
        items = []
        for ref in refs:
            if (self.visible(ctx) and (ref.document_id, ref.document_version, ref.generation_id)
                == (self.chunk.document_id, self.chunk.document_version, self.chunk.generation_id)
                and (ref.chunk_ids is None or self.chunk.chunk_id in ref.chunk_ids)):
                items.append(LookupItem(
                    document_id=ref.document_id, document_version=ref.document_version,
                    generation_id=ref.generation_id, chunks=[LookupChunk(chunk=self.chunk, origin=self.origin)],
                ))
        return RevisionLookupResponse(request_id=ctx.request_id, index_version="demo",
                                      embedding_version="demo", items=items, took_ms=0)


def main() -> None:
    facade = FixtureFacade()
    identity = Identity("alice", "acme", frozenset({"group:staff"}))
    grant = Grant(identity.subjects, "public", "demo-policy", "rep-demo", time() + 3600)

    def lookup(user, chunk_id):
        if user != identity or chunk_id != facade.chunk.chunk_id:
            return None
        return lookup_chunk_to_source(facade.chunk, facade.origin, grant, user)

    aspect = QueryAspect(id="leave", text=QUESTION, entities=("paid leave",))
    record = SourceRecord(document_id="DOC001", document_version="v1", authority_level="approved",
                          effective_from=date(2025, 1, 1))

    def verify(requirement, candidate):
        if requirement == aspect and candidate.text == TEXT:
            return SupportJudgment(status="supported", confidence=1, quote=TEXT)
        return SupportJudgment(status="unknown", confidence=0)

    assessment = ComponentDAssessor(
        lookup=lookup, registry=lambda _: {("DOC001", "v1"): record},
        plan=lambda ctx: (aspect,) if ctx.request.query == QUESTION else (),
        verifier=verify,
    )
    with TemporaryDirectory() as directory:
        store = Store(Config(Path(directory) / "runs.sqlite3"), lookup=lookup)
        harness = BaseHarness.from_facade(
            facade=facade, store=store, assessment=assessment,
            judge=lambda *_: "unknown", relevant=lambda q, *_: q == QUESTION,
        )
        request = Request("demo-1", QUESTION)
        events = []
        run = harness.run(identity, request, sink=events.append)
        print("Outcome:", run.outcome)
        if run.outcome in (Outcome.VERIFIED, Outcome.PARTIAL):
            print(json.dumps(json.loads(store.committed(identity, request, run.run_id)), indent=2))
        else:
            print("Steps:", [event.reason for event in events if event.reason])
            raise SystemExit(1)


if __name__ == "__main__":
    main()

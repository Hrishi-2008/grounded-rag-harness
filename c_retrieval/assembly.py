from .models import ResultItem


def build_items(merged: list, chunks: dict, visible_parents: set) -> list:
    items = []
    for m in merged:
        c = chunks.get(m.chunk_id)
        if c is None:          # disappeared between search and fetch (e.g. permission change): drop it
            continue
        items.append(ResultItem(
            chunk_id=c.chunk_id,
            document_id=c.document_id,
            document_version=c.document_version,
            text=c.text,
            page_number=c.page_number,
            parent_id=c.parent_id if c.parent_id in visible_parents else None,
            section_path=list(c.section_path),
            sub_query_ids=m.sub_query_ids,
            vector_score=m.hit.vector_score,
            keyword_score=m.hit.keyword_score,
            fused_rank=0,
            provenance=dict(c.provenance),
            metadata=dict(c.metadata),
            block_id=c.block_id,
            location=dict(c.location) if c.location is not None else None,
        ))
    for i, it in enumerate(items):
        it.fused_rank = i + 1
    return items

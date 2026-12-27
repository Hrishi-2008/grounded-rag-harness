"""Pack traceable, sentence-aware evidence within the context budget."""
from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable, Sequence
from itertools import groupby

from ..config import ComponentDConfig
from ..contracts import CitationRef
from .evidence_models import AuthorityEvidence, ContextItem, ConflictReport, Coverage, PackedContext
from .stage2_reranking import terms

_TOKENS = re.compile(r"\w+|[^\w\s]", re.UNICODE)
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")
_PROTECTED = re.compile(r"\d|\b(?:not|no|never|unless|except|if|only|must|may|before|after|"
                        r"until|however|provided|subject to)\b", re.I)
ContextCompressor = Callable[[str, int], str]
CompressionValidator = Callable[[str, str], bool]
TokenCounter = Callable[[str], int]
PromptRenderer = Callable[[str, str], str]


class TokenizerCounter:
    """Adapter for a model tokenizer exposing encode()."""

    def __init__(self, tokenizer, *, add_special_tokens: bool | None = False) -> None:
        self.tokenizer = tokenizer
        self.add_special_tokens = add_special_tokens

    def __call__(self, text: str) -> int:
        if self.add_special_tokens is None:
            return len(self.tokenizer.encode(text))
        return len(self.tokenizer.encode(text, add_special_tokens=self.add_special_tokens))


def count_tokens(text: str) -> int:
    """Approximate token count using words and punctuation."""
    return len(_TOKENS.findall(text))


def _merge_overlap(previous: str, current: str, minimum: int) -> str:
    """Remove exact repeated boundary words from a rendered adjacent chunk."""
    left, right = list(re.finditer(r"\S+", previous)), list(re.finditer(r"\S+", current))
    for size in range(min(len(left), len(right)), minimum - 1, -1):
        if [m.group() for m in left[-size:]] == [m.group() for m in right[:size]]:
            return current[right[size - 1].end():].lstrip()
    return current


def pack_context(
    evidence: Sequence[AuthorityEvidence],
    config: ComponentDConfig = ComponentDConfig(),
    *,
    compressor: ContextCompressor | None = None,
    compression_validator: CompressionValidator | None = None,
    token_counter: TokenCounter = count_tokens,
    query: str = "",
    coverage: Coverage | None = None,
    report: ConflictReport | None = None,
    prompt_renderer: PromptRenderer | None = None,
    token_count_mode: str | None = None,
    verification_token_counter: TokenCounter | None = None,
) -> PackedContext:
    if config.enable_abstractive_compression and compressor is None:
        raise ValueError("Abstractive compression requires a compressor")

    def count(text: str) -> int:
        value = token_counter(text)
        if type(value) is not int or value < 0:
            raise ValueError("Token counter must return a non-negative integer")
        if verification_token_counter is not None:
            reference = verification_token_counter(text)
            if type(reference) is not int or reference != value:
                raise ValueError("Tokenizer mismatch")
        return value

    query_tokens = count(query)
    def prompt_count(context: str) -> int:
        rendered = prompt_renderer(query, context)
        if not isinstance(rendered, str):
            raise ValueError("Prompt renderer must return text")
        if context and context not in rendered:
            raise ValueError("Prompt renderer must preserve the context text")
        return count(rendered)

    overhead = prompt_count("") if prompt_renderer else 0
    budget = (config.max_context_tokens - config.reserved_tokens_for_generation
              - (0 if prompt_renderer else config.reserved_tokens_for_instructions + query_tokens
                 + config.reserved_tokens_for_metadata))
    if prompt_renderer and overhead > budget:
        raise ValueError("Rendered prompt and generation reserve exceed the context window")
    if budget < 0:
        raise ValueError("Query and reserved tokens exceed the context window")
    contested = {(d, v, c) for conflict in (report.conflicts if report else ()) if conflict.material
                 for d, v, c in ((conflict.left_document_id, conflict.left_version, conflict.left_id),
                                 (conflict.right_document_id, conflict.right_version, conflict.right_id))}
    quotes = {(cell.document_id, cell.document_version, cell.chunk_id): []
              for cell in (coverage.matrix if coverage else ()) if cell.status == "supported"}
    for cell in coverage.matrix if coverage else ():
        if cell.status == "supported":
            quotes[(cell.document_id, cell.document_version, cell.chunk_id)].append(cell.quote)

    def key(entry):
        c = entry.ranked.chunk
        return c.document_id, c.document_version, c.chunk_id

    mandatory = {a.id for a in coverage.requirements if a.mandatory} if coverage else set()
    supported = {}
    for cell in coverage.matrix if coverage else ():
        if cell.status == "supported" and cell.requirement_id in mandatory:
            supported.setdefault((cell.document_id, cell.document_version, cell.chunk_id), set()).add(cell.requirement_id)
    def priority(entry):
        return (key(entry) not in contested, -len(supported.get(key(entry), ())),
                -len(quotes.get(key(entry), ())), entry.recency in ("expired", "superseded", "stale", "not_yet_effective"),
                entry.priority, -entry.ranked.relevance)

    ordered = []
    for _, tier in groupby(sorted(evidence, key=lambda e: (priority(e), key(e))), key=priority):
        documents = {}
        for entry in tier:
            documents.setdefault(key(entry)[:2], []).append(entry)
        active = deque(iter(group) for group in documents.values())
        while active:
            stream = active.popleft()
            entry = next(stream, None)
            if entry is not None:
                ordered.append(entry)
                active.append(stream)
    parts: list[str] = []
    items: list[ContextItem] = []
    warnings: list[str] = []
    exclusions = []
    def exclude(identity, reason):
        exclusions.append({"document_id": identity[0], "document_version": identity[1],
                           "chunk_id": identity[2], "reason": reason})
    seen = set()
    previous = None
    query_terms = terms(query)
    for index, entry in enumerate(ordered):
        chunk = entry.ranked.chunk
        identity = key(entry)
        if index >= config.max_context_candidates:
            exclude(identity, "candidate_limit")
            continue
        if identity in seen:
            warnings.append("context:duplicate_reference")
            exclude(identity, "duplicate_reference")
            continue
        seen.add(identity)
        header = f"[{len(items) + 1}] {chunk.document_id} v{chunk.document_version}"

        def fits(text: str) -> bool:
            context = "\n\n".join([*parts, f"{header}\n{text}"])
            return count(context) <= budget and (not prompt_renderer or prompt_count(context) <= budget)

        text, method, spans = chunk.text, "none", (chunk.text,)
        if not fits(text):
            if identity in contested:
                warnings.append(f"context:conflict_omitted:{chunk.chunk_id}")
                exclude(identity, "conflict_budget")
                continue
            sentences = [s.strip() for s in _SENTENCES.split(text) if s.strip()]
            if len(sentences) > 64:
                exclude(identity, "compression_limit")
                warnings.append(f"context:omitted:{chunk.chunk_id}")
                continue
            relevant_quotes = quotes.get(identity, ())
            order = sorted(range(len(sentences)), key=lambda i: (
                -sum(q in sentences[i] for q in relevant_quotes),
                -len(terms(sentences[i]) & query_terms), i))
            chosen = []
            for i in order:
                trial = " ".join(sentences[j] for j in sorted([*chosen, i]))
                if fits(trial):
                    chosen.append(i)
            text = " ".join(sentences[i] for i in sorted(chosen))
            spans = tuple(sentences[i] for i in sorted(chosen))
            method = "extractive"
            protected = [s for s in sentences if _PROTECTED.search(s)]
            if protected and any(s not in text for s in protected):
                text, spans = "", ()
            if not text and not protected and coverage is None and report is None:
                # Compatibility for standalone callers without requirement analysis.
                lo, hi = 0, len(chunk.text)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if fits(chunk.text[:mid]):
                        lo = mid
                    else:
                        hi = mid - 1
                text = chunk.text[:lo].rstrip()
                spans, method = (text,), "fragment"
            extractive_retains_support = (bool(relevant_quotes) and all(q in text for q in relevant_quotes)
                                          and identity not in contested)
            if (config.enable_abstractive_compression and compressor and compression_validator
                    and not extractive_retains_support):
                available = max(0, budget - count("\n\n".join([*parts, header])))
                try:
                    rewritten = compressor(chunk.text, available)
                    if (isinstance(rewritten, str) and rewritten.strip() and fits(rewritten)
                            and all(s in rewritten for s in protected)
                            and compression_validator(chunk.text, rewritten)):
                        text, method = rewritten, "abstractive"
                        spans = ()
                    else:
                        warnings.append("context:abstractive_rejected")
                except Exception:
                    warnings.append("context:abstractive_failed")
            elif config.enable_abstractive_compression and not extractive_retains_support:
                warnings.append("context:abstractive_validation_unavailable")
        if not text or not fits(text):
            warnings.append(f"context:omitted:{chunk.chunk_id}")
            exclude(identity, "budget")
            continue
        if any(q not in text for q in quotes.get(identity, ())):
            warnings.append(f"context:support_not_rendered:{chunk.chunk_id}")
        rendered = text
        if (previous and method == "none" and previous[1] == "none"
                and previous[0].parent_id == chunk.parent_id
                and previous[0].provenance == chunk.provenance and previous[0].metadata == chunk.metadata
                and (previous[0].document_id, previous[0].document_version, previous[0].page_number,
                     previous[0].section_path) == (chunk.document_id, chunk.document_version,
                                                   chunk.page_number, chunk.section_path)
                and identity not in contested):
            rendered = _merge_overlap(previous[2], text, config.min_chunk_overlap_tokens)
            if not rendered:
                rendered = text
        citation = CitationRef(
            chunk_id=chunk.chunk_id,
            document_id=chunk.document_id,
            document_version=chunk.document_version,
            page_number=chunk.page_number,
            section_path=chunk.section_path,
            authority_level=entry.level,
            generation_id=chunk.generation_id,
            representation_id=chunk.representation_id,
            page_start=chunk.page_start,
            page_end=chunk.page_end,
            location=dict(chunk.location) if chunk.location is not None else None,
            source_block_ids=chunk.source_block_ids,
            exact_digest=chunk.exact_digest,
            char_start=chunk.char_start,
            char_end=chunk.char_end,
            cell=chunk.cell,
        )
        parts.append(f"{header}\n{rendered}")
        merged = rendered != text
        items.append(ContextItem(citation=citation, text=rendered, tokens=count(rendered),
                                 truncated=method != "none", compression="overlap" if merged else method,
                                 source_spans=(rendered,) if merged else spans,
                                 inclusion_reason=("conflict" if identity in contested else
                                     "mandatory_support" if identity in supported else "ranked_evidence"),
                                 source_offsets=tuple((chunk.text.find(s), chunk.text.find(s) + len(s))
                                     for s in ((rendered,) if merged else spans) if s and s in chunk.text)))
        if method != "none":
            warnings.append(f"context:{method}:{chunk.chunk_id}")
        previous = chunk, method, text
    packed = "\n\n".join(parts)
    used = count(packed)
    if used > budget:
        raise ValueError("Packed context exceeds the calculated budget")
    prompt_tokens = prompt_count(packed) if prompt_renderer else 0
    if prompt_renderer and prompt_tokens > budget:
        raise ValueError("Rendered prompt exceeds the calculated budget")
    usage = {"context": used, "budget": budget, "query": query_tokens,
             "metadata": 0 if prompt_renderer else config.reserved_tokens_for_metadata,
             "instructions": 0 if prompt_renderer else config.reserved_tokens_for_instructions,
             "generation": config.reserved_tokens_for_generation}
    if prompt_renderer:
        usage.update(prompt=prompt_tokens, prompt_overhead=overhead,
                     configured_instruction_reserve=config.reserved_tokens_for_instructions)
    return PackedContext(text=packed, items=tuple(items), warnings=tuple(warnings),
                         token_usage=usage,
                         token_count_mode=token_count_mode or ("approximate" if token_counter is count_tokens else
                             "provided_tokenizer" if isinstance(token_counter, TokenizerCounter) else "provided"),
                         prompt_count_mode="rendered" if prompt_renderer else "reserved", exclusions=tuple(exclusions))

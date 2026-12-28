"""Rule-based paragraph / sentence / token-window splitting. All functions return spans
(start, end) of the *original* text, with surrounding whitespace excluded, so a chunk's text is
always exactly `text[start:end]`."""

import re
from bisect import bisect_left

from .config import CHILD_TARGET_TOKENS, WINDOW_OVERLAP_TOKENS
from .tokens import token_offsets

Span = tuple[int, int]

_PARA_BREAK = re.compile(r"\n\s*\n")
# Sentence end: . ! ? then whitespace, and the next character is not a lowercase letter
# (so "e.g. foo" and "approx. five" do not split).
_SENT_BREAK = re.compile(r"(?<=[.!?])\s+(?=[^\sa-z])")
_WS = re.compile(r"\s")


def strip_span(text: str, start: int, end: int) -> Span | None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return (start, end) if end > start else None


def _split(pattern: re.Pattern[str], text: str, start: int, end: int) -> list[Span]:
    spans: list[Span] = []
    pos = start
    for m in pattern.finditer(text, start, end):
        sp = strip_span(text, pos, m.start())
        if sp:
            spans.append(sp)
        pos = m.end()
    sp = strip_span(text, pos, end)
    if sp:
        spans.append(sp)
    return spans


def split_paragraphs(text: str, start: int, end: int) -> list[Span]:
    """Blank-line separated paragraphs. A paragraph ending in ':' is joined with the next one,
    so a list stays with the sentence that introduces it."""
    merged: list[Span] = []
    for sp in _split(_PARA_BREAK, text, start, end):
        if merged and text[merged[-1][1] - 1] == ":":
            merged[-1] = (merged[-1][0], sp[1])
        else:
            merged.append(sp)
    return merged


def split_sentences(text: str, start: int, end: int) -> list[Span]:
    return _split(_SENT_BREAK, text, start, end)


def split_token_windows(text: str, start: int, end: int) -> list[Span]:
    """Last resort for one sentence longer than the max: overlapping windows of about
    CHILD_TARGET_TOKENS tokens, cut at whitespace where possible."""
    sub = text[start:end]
    offs = token_offsets(sub)
    n = len(offs)
    starts = [a for a, _ in offs]
    spans: list[Span] = []
    i = 0
    while i < n:
        j = min(i + CHILD_TARGET_TOKENS, n)
        cs, ce = offs[i][0], offs[j - 1][1]
        if j < n and offs[j][0] == ce:  # cut would fall inside a word: back up to whitespace
            last_ws = max((m.start() for m in _WS.finditer(sub, cs, ce)), default=-1)
            if last_ws > cs:
                ce = last_ws
                j = max(bisect_left(starts, ce), i + 1)
        sp = strip_span(sub, cs, ce)
        if sp:
            spans.append((start + sp[0], start + sp[1]))
        if j >= n:
            break
        nxt = max(j - WINDOW_OVERLAP_TOKENS, i + 1)
        while nxt > i + 1 and offs[nxt][0] == offs[nxt - 1][1]:  # start of a word, not mid-word
            nxt -= 1
        i = nxt
    return spans

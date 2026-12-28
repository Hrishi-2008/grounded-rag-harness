import re
import unicodedata

from .models import QueryProfile

STOP = frozenset("""a an the of for to is are was were do does did how many much what which who when where why
in on at by with from and or my our your their me i we you it this that be can get give per about""".split())

ID_RE = re.compile(r"\b[A-Z]{2,}-\d{2,4}(?:-\d+)?\b")
QUOTE_RE = re.compile(r'"([^"]+)"')
TEMPORAL_RE = re.compile(r"\b(current|currently|latest|now|today)\b|\b(?:19|20)\d{2}\b", re.I)
COMPARE_RE = [
    re.compile(r"^(?:what(?:'s| is| are) the )?differences? between (.+?) and (.+?)\??$", re.I),
    re.compile(r"^compare (.+?) (?:and|with|to) (.+?)\??$", re.I),
    re.compile(r"^(.+?)\s+(?:vs\.?|versus)\s+(.+?)\??$", re.I),
]
LIST_RE = re.compile(r"^(?:what|which) (?:are|is) the (.+?) (for|of) (.+?)\??$", re.I)
INTERROGATIVES = re.compile(r"\b(what|how|when|who|which|where)\b", re.I)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch if unicodedata.category(ch)[0] != "C" else " " for ch in text)
    return re.sub(r"\s+", " ", text).strip()


def classify(query: str) -> QueryProfile:
    exact = tuple(ID_RE.findall(query)) + tuple(QUOTE_RE.findall(query))
    temporal = bool(TEMPORAL_RE.search(query))

    for rx in COMPARE_RE:
        m = rx.match(query)
        if m:
            return QueryProfile("COMPARISON", (m.group(1).strip(), m.group(2).strip()), exact, temporal)

    questions = [p.strip() + "?" for p in query.split("?") if p.strip()]
    if len(questions) >= 2:
        return QueryProfile("MULTI_PART", tuple(questions), exact, temporal)

    m = LIST_RE.match(query)
    if m:
        items = [i.strip() for i in re.split(r",\s*(?:and\s+)?|\s+and\s+", m.group(1)) if i.strip()]
        if len(items) >= 2:
            parts = tuple(f"{item} {m.group(2)} {m.group(3).strip()}" for item in items)
            return QueryProfile("MULTI_PART", parts, exact, temporal)

    if exact:
        return QueryProfile("EXACT_TERM", (), exact, temporal)
    needs_llm = len(INTERROGATIVES.findall(query)) >= 2
    return QueryProfile("DIRECT", (), exact, temporal, needs_llm)


def key_terms(query: str, limit: int = 5) -> list:
    seen, out = set(), []
    for tok in re.findall(r"[A-Za-z0-9]+", query.lower()):
        if tok not in STOP and tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out[:limit]

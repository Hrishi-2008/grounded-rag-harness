"""Document state machine (docs/component_b.md section 9, "Document states").

`ALLOWED` is the single table of legal transitions; anything else raises B_INVALID_TRANSITION.
"""

from component_b.contracts import DocumentState as S
from component_b.contracts import ErrorCode
from component_b.errors import raise_b

ALLOWED: dict[S, frozenset[S]] = {
    # happy path
    S.RECEIVED: frozenset({S.ENRICHED, S.QUARANTINED}),
    S.ENRICHED: frozenset({S.CHUNKED, S.QUARANTINED}),
    S.CHUNKED: frozenset({S.EMBEDDED, S.EMBED_FAILED, S.INDEX_FAILED}),  # INDEX: no source map
    S.EMBEDDED: frozenset({S.STAGING, S.INDEX_FAILED}),
    # STAGING -> SUPERSEDED: stored but older than the current ACTIVE version (never latest)
    S.STAGING: frozenset({S.ACTIVE, S.SUPERSEDED, S.INDEX_FAILED, S.DELETED}),
    # later life
    S.ACTIVE: frozenset({S.SUPERSEDED, S.DELETED}),
    # SUPERSEDED -> ACTIVE: only when the latest version is deleted and this one takes over
    S.SUPERSEDED: frozenset({S.ACTIVE, S.DELETED}),
    S.DELETED: frozenset(),  # terminal; only purge_deleted() removes the rows
    # side exits: retryable failures go back to the step that failed; quarantine needs a human
    S.QUARANTINED: frozenset({S.RECEIVED, S.DELETED}),
    S.EMBED_FAILED: frozenset({S.CHUNKED, S.DELETED}),
    S.INDEX_FAILED: frozenset({S.EMBEDDED, S.DELETED}),
}

assert set(ALLOWED) == set(S), "every state needs a row in ALLOWED"


def can_transition(src: S, dst: S) -> bool:
    return dst in ALLOWED[src]


def check_transition(
    src: S,
    dst: S,
    *,
    document_id: str | None = None,
    document_version: str | None = None,
    stage: str = "M5_lifecycle",
) -> None:
    """Raise B_INVALID_TRANSITION unless src -> dst is in `ALLOWED`."""
    if not can_transition(src, dst):
        raise_b(
            ErrorCode.B_INVALID_TRANSITION,
            f"{src.value} -> {dst.value} is not an allowed transition",
            stage=stage,
            document_id=document_id,
            document_version=document_version,
        )

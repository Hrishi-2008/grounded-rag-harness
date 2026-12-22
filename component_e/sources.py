import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass

from .contracts import HarnessError, Identity
from .rails import Rails


@dataclass(frozen=True)
class Source:
    chunk: str
    document: str
    version: str
    page: int
    text: str
    tenant: str
    subjects: frozenset[str]
    classification: str
    cell: str | None = None

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


@dataclass(frozen=True)
class Citation:
    chunk: str
    document: str
    version: str
    page: int
    digest: str
    start: int
    end: int
    cell: str | None = None


Resolver = Callable[[Identity, str], Source | None]


def resolve(
    identity: Identity, ref: Citation, lookup: Resolver, rails: Rails
) -> Source:
    for field in (
        ref.chunk,
        ref.document,
        ref.version,
        ref.cell if ref.cell is not None else "none",
    ):
        if not re.fullmatch(r"[\w.:-]{1,128}", field):
            raise HarnessError("INVALID_REFERENCE")
        rails.check(field)
    source = lookup(identity, ref.chunk)
    if (
        source is None
        or source.tenant != identity.tenant_id
        or not identity.subjects.intersection(source.subjects)
        or (
            source.chunk,
            source.document,
            source.version,
            source.page,
            source.digest,
            source.cell,
        )
        != (ref.chunk, ref.document, ref.version, ref.page, ref.digest, ref.cell)
        or type(ref.page) is not int
        or ref.page < 1
        or type(ref.start) is not int
        or type(ref.end) is not int
        or not 0 <= ref.start < ref.end <= len(source.text)
    ):
        raise HarnessError("SOURCE_UNAVAILABLE")
    rails.check(source.text)
    return source

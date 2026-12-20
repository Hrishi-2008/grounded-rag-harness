from .models import AccessFilter, Chunk, Identity


def build_filter(identity: Identity) -> AccessFilter:
    """The only place an AccessFilter is created. Source: platform identity."""
    return AccessFilter(identity.tenant_id, frozenset(identity.subjects))


def is_visible(chunk: Chunk, filt: AccessFilter) -> bool:
    """Same tenant AND at least one shared subject. Empty access_control means nobody."""
    return chunk.tenant_id == filt.tenant_id and bool(chunk.access_control & filt.subjects)

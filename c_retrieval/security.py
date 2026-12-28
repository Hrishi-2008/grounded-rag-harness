import hashlib
import json

from .models import AccessFilter, Chunk, Identity


def build_filter(identity: Identity) -> AccessFilter:
    """The only place an AccessFilter is created. Source: platform identity.

    Cross-component vocabulary rule (Component A -> Component B -> Platform/Component C):
    - Component B maps Component A's `access_context.allowed_groups` into `chunk.access_control`.
    - `identity.tenant_id` and `identity.subjects` minted by the platform MUST use the exact
      same tenant ID and group/subject strings as A's `tenant_id` and `allowed_groups`
      (exact string match, no fuzzy aliasing; empty `access_control` is visible to nobody).
    """
    return AccessFilter(identity.tenant_id, frozenset(identity.subjects))


def permission_scope_hash(filt: AccessFilter) -> str:
    """Deterministic SHA-256 hash of tenant + authorized subjects (never exposes raw principals)."""
    canonical = json.dumps(
        {"tenant_id": filt.tenant_id, "subjects": sorted(set(filt.subjects))},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def is_visible(chunk: Chunk, filt: AccessFilter) -> bool:
    """Same tenant AND at least one shared subject. Empty access_control means nobody."""
    return chunk.tenant_id == filt.tenant_id and bool(chunk.access_control & filt.subjects)

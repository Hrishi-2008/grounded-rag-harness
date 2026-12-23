"""Assess source authority and effective dates from an explicit source registry."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType

from ..config import ComponentDConfig
from .evidence_models import AuthorityEvidence, RankedEvidence, SourceRecord

SourceRegistry = Mapping[tuple[str, str], SourceRecord]


@dataclass(frozen=True)
class AuthorityPolicy:
    """Caller-supplied source precedence and age policy.

    A reference records a team's policy identifier without verifying approval.
    Equal ranks are permitted. Lower ranks take precedence in ordering only.
    """
    policy_id: str
    ranking: Mapping[str, int]
    reference: str | None = None
    max_age_days: int | None = None

    def __post_init__(self):
        if not isinstance(self.policy_id, str) or not self.policy_id.strip() or not self.ranking:
            raise ValueError("Policy ID and ranking are required")
        ranks = {}
        for name, rank in self.ranking.items():
            if (not isinstance(name, str) or not name.strip() or name != name.strip().casefold()
                    or name == "unknown" or type(rank) is not int or rank < 0):
                raise ValueError("Policy levels must be normalized names with non-negative integer ranks")
            ranks[name] = rank
        if self.max_age_days is not None and (type(self.max_age_days) is not int or self.max_age_days < 0):
            raise ValueError("max_age_days must be a non-negative integer")
        if self.reference is not None and (not isinstance(self.reference, str) or not self.reference.strip()):
            raise ValueError("Policy reference must not be blank")
        object.__setattr__(self, "ranking", MappingProxyType(ranks))


def assess_authority(
    candidates: Sequence[RankedEvidence],
    config: ComponentDConfig = ComponentDConfig(),
    *,
    registry: SourceRegistry | None = None,
    as_of: date | None = None,
    policy: AuthorityPolicy | None = None,
) -> tuple[AuthorityEvidence, ...]:
    """Use registered version-specific authority; retain declarations separately.

    Recency is evaluated only against an explicitly supplied date. Publication
    date does not change authority priority.
    """
    results = []
    ranking = policy.ranking if policy else config.authority_ranking
    fallback = max(ranking.values(), default=0) + 1
    for candidate in candidates:
        chunk = candidate.chunk
        raw = chunk.provenance.get("authority_level", chunk.metadata.get("authority_level"))
        declared = raw.strip().casefold() if isinstance(raw, str) else None
        warnings = []
        declarations = {v.strip().casefold() for v in (
            chunk.provenance.get("authority_level"), chunk.metadata.get("authority_level"))
            if isinstance(v, str) and v.strip()}
        if len(declarations) > 1:
            warnings.append("conflicting_declarations")
        record = registry.get((chunk.document_id, chunk.document_version)) if registry else None
        level, status, recency = "unknown", "unregistered", "unknown"
        if record is not None:
            if (record.document_id, record.document_version) != (chunk.document_id, chunk.document_version):
                raise ValueError("Source registry record does not match its document version")
            status = "registered"
            registered_level = record.authority_level.strip().casefold()
            if registered_level in ranking and registered_level != "unknown":
                level = registered_level
            else:
                warnings.append("unrecognized_registered_level")
            if declarations and declarations != {level}:
                warnings.append("declaration_registry_mismatch")
            if as_of is not None:
                if record.effective_from and as_of < record.effective_from:
                    recency = "not_yet_effective"
                elif record.expires_on and as_of > record.expires_on:
                    recency = "expired"
                elif record.published_on and record.published_on > as_of:
                    recency = "future_published"
                elif policy and policy.max_age_days is not None:
                    if record.published_on is None:
                        warnings.append("publication_date_missing")
                    elif (as_of - record.published_on).days > policy.max_age_days:
                        recency = "stale"
                    elif record.effective_from or record.expires_on:
                        recency = "current"
                elif record.effective_from or record.expires_on:
                    recency = "current"
            if not (record.published_on or record.effective_from or record.expires_on):
                warnings.append("timestamps_missing")
        results.append(AuthorityEvidence(ranked=candidate, level=level,
                                         priority=ranking.get(level, fallback),
                                         registry_status=status, recency=recency,
                                         declared_level=declared, authority_warnings=tuple(warnings),
                                         policy_id=policy.policy_id if policy else "legacy-provisional",
                                         policy_status="referenced" if policy and policy.reference else "provisional"))
    return tuple(sorted(results, key=lambda x: (x.priority, -x.ranked.relevance)))

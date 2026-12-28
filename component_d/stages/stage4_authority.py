"""Assess source authority and effective dates from an explicit source registry."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Literal

from ..config import ComponentDConfig
from .evidence_models import AuthorityEvidence, RankedEvidence, SourceRecord
from .stage1_validation import raw_content_fingerprint

SourceRegistry = Mapping[tuple[str, str], SourceRecord]
TemporalMode = Literal["unspecified", "current", "historical"]


def registered_level(record: SourceRecord, ranking: Mapping[str, int],
                     categories: Mapping[str, str] | None = None) -> str:
    level = record.authority_level.strip().casefold()
    if level == "unknown" and categories and record.source_category:
        level = categories.get(record.source_category.strip().casefold(), "unknown")
    return level if level in ranking and level != "unknown" else "unknown"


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
    domain: str | None = None
    category_levels: Mapping[str, str] | None = None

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
        if self.domain is not None and (not isinstance(self.domain, str) or not self.domain.strip()):
            raise ValueError("Policy domain must not be blank")
        categories = dict(self.category_levels or {})
        if any(not isinstance(k, str) or not k or k != k.strip().casefold() or
               not isinstance(v, str) or v not in ranks for k, v in categories.items()):
            raise ValueError("Category mappings must use normalized names and configured authority levels")
        object.__setattr__(self, "ranking", MappingProxyType(ranks))
        object.__setattr__(self, "category_levels", MappingProxyType(categories))


def _recency(record: SourceRecord, as_of: date | None, mode: TemporalMode,
             policy: AuthorityPolicy | None, warnings: list[str]) -> str:
    if record.superseded_by and not record.superseded_on:
        warnings.append("supersession_date_missing")
    if as_of is None:
        return "unknown"
    if record.superseded_on and as_of >= record.superseded_on:
        return "superseded"
    if record.effective_from and as_of < record.effective_from:
        return "not_yet_effective"
    if record.expires_on and as_of > record.expires_on:
        return "expired"
    if record.published_on and record.published_on > as_of:
        if mode != "historical":
            return "future_published"
        warnings.append("published_after_historical_date")
    if record.modified_on and record.modified_on > as_of and mode == "historical":
        warnings.append("modified_after_historical_date")
    if record.superseded_by and not record.superseded_on:
        return "unknown"
    if policy and policy.max_age_days is not None and mode != "historical":
        if record.published_on is None:
            warnings.append("publication_date_missing")
            return "unknown"
        if (as_of - record.published_on).days > policy.max_age_days:
            return "stale"
    if mode in ("current", "historical"):
        return "current" if record.effective_from else "unknown"
    return "current" if record.effective_from or record.expires_on else "unknown"


def assess_authority(
    candidates: Sequence[RankedEvidence],
    config: ComponentDConfig = ComponentDConfig(),
    *,
    registry: SourceRegistry | None = None,
    as_of: date | None = None,
    policy: AuthorityPolicy | None = None,
    temporal_mode: TemporalMode = "unspecified",
) -> tuple[AuthorityEvidence, ...]:
    """Use registered version-specific authority; retain declarations separately.

    Recency is evaluated only against an explicitly supplied date. Publication
    date does not change authority priority.
    """
    if temporal_mode not in ("unspecified", "current", "historical") or (as_of is not None and type(as_of) is not date):
        raise ValueError("Invalid temporal mode or evaluation date")
    results = []
    ranking = policy.ranking if policy else config.authority_ranking
    fallback = max(ranking.values(), default=0) + 1
    for candidate in candidates:
        chunk = candidate.chunk
        raw = chunk.provenance.get("authority_level", chunk.metadata.get("authority_level"))
        declared = raw.strip().casefold() if isinstance(raw, str) else None
        warnings = []
        if any(v is not None and not isinstance(v, str) for v in (
                chunk.provenance.get("authority_level"), chunk.metadata.get("authority_level"))):
            warnings.append("invalid_authority_declaration")
        identity_mismatch = any(mapping.get(field) is not None and mapping[field] != expected
            for mapping in (chunk.provenance, chunk.metadata)
            for field, expected in (("document_id", chunk.document_id), ("document_version", chunk.document_version),
                                    ("chunk_id", chunk.chunk_id), ("parent_id", chunk.parent_id)))
        if identity_mismatch:
            warnings.append("provenance_identity_mismatch")
        declarations = {v.strip().casefold() for v in (
            chunk.provenance.get("authority_level"), chunk.metadata.get("authority_level"))
            if isinstance(v, str) and v.strip()}
        if len(declarations) > 1:
            warnings.append("conflicting_declarations")
        record = registry.get((chunk.document_id, chunk.document_version)) if registry else None
        level, status, recency = "unknown", "unregistered", "unknown"
        verification, details = "not_provided", {}
        for field in ("published_on", "modified_on", "effective_from", "expires_on", "retrieved_at"):
            declared_value = chunk.provenance.get(field)
            if declared_value is None:
                continue
            try:
                parsed = (SourceRecord.aware_timestamp(declared_value) if field == "retrieved_at"
                          else SourceRecord.date_only(declared_value))
            except ValueError:
                warnings.append(f"invalid_declared_timestamp:{field}")
            else:
                registered_value = getattr(record, field) if record else None
                if registered_value is not None and parsed != registered_value:
                    warnings.append(f"timestamp_registry_mismatch:{field}")
        if record is not None:
            if (record.document_id, record.document_version) != (chunk.document_id, chunk.document_version):
                raise ValueError("Source registry record does not match its document version")
            status = "registered"
            resolved = registered_level(record, ranking, policy.category_levels if policy else None)
            if resolved != "unknown":
                level = resolved
            else:
                warnings.append("unrecognized_registered_level")
            if declarations and declarations != {level}:
                warnings.append("declaration_registry_mismatch")
            recency = _recency(record, as_of, temporal_mode, policy, warnings)
            if record.retrieved_at and record.published_on and record.retrieved_at.date() < record.published_on:
                warnings.append("retrieved_before_publication")
            details = {"source_reference": record.source_reference, "source_category": record.source_category,
                       "origin": record.origin, "published_on": record.published_on, "modified_on": record.modified_on,
                       "retrieved_at": record.retrieved_at, "effective_from": record.effective_from,
                       "expires_on": record.expires_on, "superseded_by": record.superseded_by,
                       "superseded_on": record.superseded_on, "document_fingerprint": record.document_fingerprint,
                       "temporal_mode": temporal_mode,
                       "as_of": as_of, "policy_domain": policy.domain if policy else None}
            details = {k: v.isoformat() if isinstance(v, date) else v for k, v in details.items()}
            if not (record.published_on or record.modified_on or record.retrieved_at or
                    record.effective_from or record.expires_on or record.superseded_on):
                warnings.append("timestamps_missing")
        expected = record.chunk_fingerprints.get(chunk.chunk_id) if record else None
        declared_hash = chunk.provenance.get("raw_content_fingerprint")
        if expected is not None or declared_hash is not None:
            observed = raw_content_fingerprint(chunk.text)
            verification = "matched" if expected == observed else "unverified" if expected is None else "mismatch"
            if declared_hash is not None and declared_hash != observed:
                verification = "mismatch"
            if verification == "mismatch":
                warnings.append("content_fingerprint_mismatch")
            details.update(expected_raw_content_fingerprint=expected, observed_raw_content_fingerprint=observed)
        invalid_declaration = any(w.startswith("invalid_") for w in warnings)
        results.append(AuthorityEvidence(ranked=candidate, level=level,
                                         priority=ranking.get(level, fallback),
                                         registry_status=status, recency=recency,
                                         declared_level=declared, authority_warnings=tuple(warnings),
                                         content_verification=verification, identity_mismatch=identity_mismatch,
                                         provenance_state=("invalid" if identity_mismatch or verification == "mismatch" or invalid_declaration
                                             else "registered" if record else "declared" if chunk.provenance else "missing"),
                                         source_details=details,
                                         policy_id=policy.policy_id if policy else "legacy-provisional",
                                         policy_status="referenced" if policy and policy.reference else "provisional"))
    return tuple(sorted(results, key=lambda x: (x.priority, -x.ranked.relevance,
        x.ranked.chunk.document_id, x.ranked.chunk.document_version, x.ranked.chunk.chunk_id)))

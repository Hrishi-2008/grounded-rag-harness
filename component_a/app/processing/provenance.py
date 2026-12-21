"""Where a record came from and how it was made: source, time, versions of every tool and policy."""
from datetime import datetime, timezone

from app.config import Settings
from app.schemas.output import Provenance


def build_provenance(source_id: str, source_ref: str, extractors: dict[str, str], settings: Settings) -> Provenance:
    return Provenance(
        source_id=source_id, source_ref=source_ref, ingested_at=datetime.now(timezone.utc),
        pipeline_version=settings.pipeline_version, extractors=dict(extractors),
        security_policy_version=settings.security_policy_version,
        redaction_policy_version=settings.redaction_policy_version,
    )
